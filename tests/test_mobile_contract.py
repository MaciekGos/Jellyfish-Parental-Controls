"""
test_mobile_contract.py - zgodność desktopu z aplikacją „Jellyfish Rodzic”
(Android, APK 1.0.15).

Telefon rozmawia z tą samą bazą Appwrite co desktop, ale NIE przez brokera -
łączy się bezpośrednio swoją sesją (patrz README, sekcja o aplikacji mobilnej).
Nie ma więc wspólnego kodu, który wymusiłby zgodność: kontrakt to wyłącznie
nazwy tabel/kolumn, sposób liczenia $id wiersza i format JSON w `commands`.
Ten test zapisuje ten kontrakt w jednym miejscu.

Wartości „APK_*” poniżej zostały odczytane z podpisanego pliku
JellyfishRodzic-1.0.15-*-signed.apk (klasy com.jellyfish.parent.Schema
i com.jellyfish.parent.Appwrite). Jeśli telefon dostanie nową wersję,
fixture trzeba odświeżyć - desktop NIE może zmienić tych wartości sam.
"""

import hashlib
import json
import unittest
from unittest.mock import patch

import appwrite_client as ac
import appwrite_schema as S

# --- fixture: to, czego oczekuje telefon ---------------------------------

APK_TABLES = ["children", "fun_facts_sync", "fun_facts_request",
              "new_facts", "time_requests"]

APK_PERMISSIONS = ['read("users")', 'create("users")',
                   'update("users")', 'delete("users")']

APK_SINGLETON_ID = "1"

# (typ, klucz, rozmiar [tylko string], required, default)
APK_SCHEMA = {
    "children": [
        ("string", "device_id", 128, True, None),
        ("string", "child_id", 128, False, ""),
        ("string", "devices", 2000, False, "[]"),
        ("string", "display_name", 128, False, ""),
        ("string", "role", 16, False, "child"),
        ("integer", "daily_limit_minutes", None, False, 0),
        ("string", "weekly_limits", 2000, False, "{}"),
        ("float", "today_used_minutes", None, False, 0.0),
        ("float", "remaining_minutes", None, False, 0.0),
        ("integer", "last_updated", None, False, 0),
        ("string", "commands", 4000, False, None),
    ],
    "fun_facts_sync": [
        ("boolean", "enabled", None, False, True),
        ("boolean", "default_enabled", None, False, True),
        ("string", "facts", 60000, False, "[]"),
        ("integer", "updated_at", None, False, 0),
    ],
    "fun_facts_request": [
        ("boolean", "pending", None, False, False),
        ("integer", "answered_at", None, False, 0),
    ],
    "new_facts": [
        ("string", "text", 2000, True, None),
        ("string", "action", 16, False, "add"),
        ("string", "child_id", 128, False, ""),
        ("integer", "created_at", None, False, 0),
    ],
    "time_requests": [
        ("string", "device_id", 128, True, None),
        ("string", "status", 32, False, "pending"),
        ("integer", "timestamp", None, False, 0),
    ],
}

APK_DEFAULT_COMMANDS = {
    "add_minutes": 0,
    "remove_minutes": 0,
    "set_daily_limit": -1,
    "weekly_limits": {},
    "device_locked": False,
}

APK_DAY_KEYS = ["monday", "tuesday", "wednesday", "thursday", "friday",
                "saturday", "sunday"]


def apk_row_id_for_device(device_id: str) -> str:
    """Dokładnie to, co robi Schema.rowIdForDevice w APK: 'd' + SHA-1,
    obcięte do 36 znaków ($id w Appwrite)."""
    digest = hashlib.sha1((device_id or "").encode("utf-8")).hexdigest()
    return ("d" + digest)[:36]


def _row(device_id: str, commands: dict, **extra) -> dict:
    """Wiersz `children` w takim kształcie, w jakim leży w Appwrite (JSON
    jako tekst) - telefon zapisuje dokładnie tak samo."""
    row = {
        "device_id": device_id,
        "display_name": device_id,
        "role": "child",
        "daily_limit_minutes": 120,
        "weekly_limits": json.dumps({d: 120 for d in APK_DAY_KEYS}),
        "today_used_minutes": 12.3,
        "remaining_minutes": 107.7,
        "last_updated": 1700000000,
        "commands": json.dumps(commands),
    }
    row.update(extra)
    return row


class _Config:
    """Minimalny ConfigManager: tylko to, czego dotyka appwrite_client."""

    def __init__(self):
        self.added = []
        self.removed = []
        self.limit = None
        self.weekly = None

    def add_extra_minutes(self, minutes):
        self.added.append(int(minutes))

    def remove_minutes(self, minutes):
        self.removed.append(int(minutes))

    def set_daily_limit(self, minutes):
        self.limit = int(minutes)

    def set_weekly_limits(self, limits):
        self.weekly = dict(limits)


class _Timer:
    def __init__(self):
        self.locked = 0
        self.unlocked = 0
        self.warnings = 0

    def reset_warnings(self):
        self.warnings += 1

    def remote_lock(self):
        self.locked += 1

    def remote_unlock(self):
        self.unlocked += 1


class SchemaParityTest(unittest.TestCase):
    """Desktop musi definiować w bazie to samo, czego szuka telefon."""

    def test_tables_match_apk(self):
        self.assertEqual(list(S.ALL_TABLES), APK_TABLES)

    def test_permissions_match_apk(self):
        self.assertEqual(list(S.PERMISSIONS), APK_PERMISSIONS)

    def test_singleton_row_id_matches_apk(self):
        self.assertEqual(S.SINGLETON_ID, APK_SINGLETON_ID)

    def test_columns_match_apk(self):
        for table in APK_TABLES:
            with self.subTest(table=table):
                desktop = [
                    (kind, key, params.get("size"), bool(params.get("required", False)),
                     params.get("default"))
                    for kind, key, params in S.SCHEMA[table]
                ]
                self.assertEqual(desktop, APK_SCHEMA[table])

    def test_row_id_matches_apk(self):
        # Telefon liczy $id sam; inny wynik = telefon i desktop patrzą na
        # różne wiersze i żadna komenda by nie dochodziła.
        for device_id in ("Kasia", "Zosia Żółć", "PC-DZIECKA 01", "", "Łukasz"):
            with self.subTest(device=device_id):
                self.assertEqual(S.row_id_for_device(device_id),
                                 apk_row_id_for_device(device_id))

    def test_default_commands_match_apk(self):
        self.assertEqual(S.DEFAULT_COMMANDS, APK_DEFAULT_COMMANDS)

    def test_weekday_keys_match_apk(self):
        # Telefon wysyła limity tygodniowe pod tymi kluczami; desktop ignoruje
        # nieznane dni, więc rozjazd = po cichu zignorowane limity.
        import config_manager
        self.assertEqual(list(config_manager.WEEKDAY_KEYS), APK_DAY_KEYS)


class PhoneWritesTest(unittest.TestCase):
    """Reakcja desktopu na to, co telefon faktycznie zapisuje w bazie."""

    def setUp(self):
        self.config = _Config()
        self.timer = _Timer()
        self.patches = [
            patch.object(ac, "is_configured", lambda: True),
            patch.object(ac, "_current_identity",
                         lambda: ("Kasia", "child", "Kasia")),
        ]
        for p in self.patches:
            p.start()
        self.addCleanup(lambda: [p.stop() for p in self.patches])

    def _apply(self, row, patched=None):
        with patch.object(ac, "_get_row", lambda *a, **k: (True, row)), \
                patch.object(ac, "_patch_row",
                             lambda table, rid, data, cfg=None: (patched.append(data) if patched is not None else True) or True):
            return ac._apply_commands(self.config, self.timer)

    def test_add_time_from_phone(self):
        # Przycisk „+” w telefonie: dopisuje do istniejącej komendy i podnosi
        # remaining_minutes w wierszu.
        cmds = dict(APK_DEFAULT_COMMANDS, add_minutes=15)
        row = _row("Kasia", cmds, remaining_minutes=122.7)
        sent = []
        self.assertTrue(self._apply(row, sent))
        self.assertEqual(self.config.added, [15])
        self.assertEqual(self.timer.warnings, 1)
        # Desktop zeruje wykonaną komendę, żeby nie dodała się drugi raz.
        written = json.loads(sent[0]["commands"])
        self.assertEqual(written["add_minutes"], 0)
        self.assertEqual(written["device_locked"], False)

    def test_remove_time_from_phone(self):
        cmds = dict(APK_DEFAULT_COMMANDS, remove_minutes=10)
        self.assertTrue(self._apply(_row("Kasia", cmds)))
        self.assertEqual(self.config.removed, [10])

    def test_phone_weekly_limits(self):
        # Telefon wysyła wszystkie 7 dni naraz, w minutach.
        weekly = {d: 90 for d in APK_DAY_KEYS}
        cmds = dict(APK_DEFAULT_COMMANDS, weekly_limits=weekly)
        self.assertTrue(self._apply(_row("Kasia", cmds, weekly_limits=json.dumps(weekly))))
        self.assertEqual(self.config.weekly, weekly)

    def test_phone_lock(self):
        cmds = dict(APK_DEFAULT_COMMANDS, device_locked=True)
        sent = []
        self._apply(_row("Kasia", cmds, remaining_minutes=0.0), sent)
        self.assertEqual(self.timer.locked, 1)
        # Blokada jest STANEM, nie komendą do wyzerowania - musi zostać w wierszu.
        written = json.loads(sent[0]["commands"]) if sent else cmds
        self.assertEqual(written["device_locked"], True)

    def test_phone_unlock_adds_120_minutes_and_unlocks(self):
        # setLock(false) w telefonie: device_locked=False ORAZ add_minutes+=120.
        cmds = dict(APK_DEFAULT_COMMANDS, device_locked=False, add_minutes=120)
        self.assertTrue(self._apply(_row("Kasia", cmds)))
        self.assertEqual(self.timer.unlocked, 1)
        self.assertEqual(self.config.added, [120])

    def test_no_commands_means_no_write(self):
        self.assertFalse(self._apply(_row("Kasia", dict(APK_DEFAULT_COMMANDS))))

    def test_phone_fact_is_added_and_row_removed(self):
        # Telefon dodaje ciekawostkę jako wiersz `new_facts` (action=add).
        rows = [{"$id": "abc", "text": "Ośmiornica ma trzy serca",
                 "action": "add", "child_id": "", "created_at": 1700000000}]
        deleted = []
        with patch.object(ac, "_current_identity", lambda: ("Tata", "parent", "Tata")), \
                patch.object(ac, "_list_rows", lambda *a, **k: (True, rows)), \
                patch.object(ac, "_delete_row",
                             lambda table, rid, cfg=None: deleted.append((table, rid)) or True), \
                patch("fun_facts.add_parent_fact") as add_fact:
            self.assertTrue(ac._process_new_facts())
        add_fact.assert_called_once_with("Ośmiornica ma trzy serca", "")
        self.assertEqual(deleted, [("new_facts", "abc")])

    def test_phone_delete_fact_is_applied(self):
        rows = [{"$id": "x", "text": "Stara ciekawostka", "action": "delete", "child_id": ""}]
        with patch.object(ac, "_current_identity", lambda: ("Tata", "parent", "Tata")), \
                patch.object(ac, "_list_rows", lambda *a, **k: (True, rows)), \
                patch.object(ac, "_delete_row", lambda *a, **k: True), \
                patch("fun_facts.remove_parent_fact") as rm_fact:
            self.assertTrue(ac._process_new_facts())
        rm_fact.assert_called_once_with("Stara ciekawostka", "")

    def test_phone_time_request_is_written_as_pending(self):
        # „Poproś o więcej czasu” musi wylądować w wierszu pod $id liczonym
        # z device_id - po tym $id telefon (gdy dostanie taki ekran) szuka
        # prośby. Dziś telefon 1.0.15 tego nie czyta (funkcje są w APK, ale
        # nieużywane), więc desktop nie może na to liczyć przy dodawaniu czasu.
        sent = {}

        def fake_call(cfg, method, path, data=None, params=None):
            sent["method"], sent["path"], sent["data"] = method, path, data
            return 200, {}

        with patch.object(ac, "_call3", fake_call), \
                patch.object(ac, "_load_config", lambda: {
                    "project_url": "https://fra.cloud.appwrite.io/v1",
                    "database_id": "jellyfish_pc",
                }):
            ok, _ = ac.send_time_request()
        self.assertTrue(ok)
        self.assertEqual(sent["data"]["data"]["status"], "pending")
        self.assertTrue(sent["path"].endswith(
            "/tablesdb/jellyfish_pc/tables/time_requests/rows/"
            + apk_row_id_for_device("Kasia")))


if __name__ == "__main__":
    unittest.main()
