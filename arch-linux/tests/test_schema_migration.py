"""Testy migracji schematu: starej bazy nie ruszamy poza brakującymi kolumnami.

Scenariusz użytkownika: ma już bazę Appwrite z wierszami dzieci sprzed
wprowadzenia modelu „dziecko z wieloma urządzeniami”. Po aktualizacji panel
ma dodać TYLKO kolumny `child_id` i `devices` - bez kasowania czy nadpisywania
czegokolwiek.
"""

import unittest

import appwrite_local_oauth as oauth
import appwrite_schema as S


class _FakeProject:
    """Minimalne Appwrite: istniejąca baza, tabele i stare kolumny."""

    def __init__(self, columns_by_table=None):
        self.columns = {t: set(columns_by_table.get(t, ()))
                        for t in S.ALL_TABLES} if columns_by_table else {
            t: set() for t in S.ALL_TABLES}
        self.posted = []
        self.row_writes = []

    def __call__(self, method, project, path, token, body=None):
        if method == "GET" and path.startswith("/tablesdb/") and path.count("/") == 2:
            return 200, {"$id": S.DATABASE_ID}
        if method == "GET" and path.endswith("/tables"):
            return 200, {"tables": [{"$id": t} for t in S.ALL_TABLES]}
        if path.endswith("/columns") and method == "GET":
            table = path.split("/")[4]
            return 200, {"columns": [
                {"key": k, "status": "available"} for k in self.columns[table]
            ]}
        if "/columns/" in path and method == "POST":
            table = path.split("/")[4]
            key = body["key"]
            self.posted.append((table, key))
            self.columns[table].add(key)
            return 202, {"key": key, "status": "processing"}
        if method == "POST" and path.endswith("/rows"):
            self.row_writes.append((path, body))
            return 201, {"$id": body.get("rowId")}
        if method == "GET" and "/rows/" in path:
            # Wiersze startowe już są - nic nie dopisujemy.
            return 200, {"$id": path.rsplit("/", 1)[-1]}
        return 200, {}


class SchemaMigrationTest(unittest.TestCase):

    def test_adds_only_missing_child_columns(self):
        old_columns = {t: {k for _kind, k, _p in S.SCHEMA[t]} for t in S.ALL_TABLES}
        # Stara baza: tabela `children` bez kolumn z nowego modelu.
        # (`new_facts.child_id` istniało już wcześniej i ma zostać nietknięte.)
        old_columns[S.T_CHILDREN].discard("child_id")
        old_columns[S.T_CHILDREN].discard("devices")
        fake = _FakeProject(old_columns)
        st = {}

        original = oauth._proj
        oauth._proj = fake
        try:
            oauth._setup_schema({"$id": "proj"}, "token", st)
        finally:
            oauth._proj = original

        self.assertEqual(fake.posted, [("children", "child_id"),
                                      ("children", "devices")])
        self.assertEqual(fake.row_writes, [])
        self.assertTrue(st.get("columns_ready"))

    def test_is_idempotent_when_columns_exist(self):
        full = {t: {k for _kind, k, _p in S.SCHEMA[t]} for t in S.ALL_TABLES}
        fake = _FakeProject(full)
        st = {}

        original = oauth._proj
        oauth._proj = fake
        try:
            oauth._setup_schema({"$id": "proj"}, "token", st)
        finally:
            oauth._proj = original

        self.assertEqual(fake.posted, [])
        self.assertEqual(fake.row_writes, [])

    def test_new_columns_defined_in_schema(self):
        columns = {k for _kind, k, _p in S.SCHEMA[S.T_CHILDREN]}
        self.assertIn("child_id", columns)
        self.assertIn("devices", columns)


if __name__ == "__main__":
    unittest.main()
