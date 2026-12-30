import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import appwrite_local_oauth as oauth


class ProjectSelectionTests(unittest.TestCase):
    def test_project_listing_collects_all_pages(self):
        first_page = [{"$id": f"project-{i}", "name": f"Project {i}"}
                      for i in range(100)]
        second_page = [{"$id": "project-100", "name": "Last project"}]

        def get_page(path, _token):
            offset = int(parse_qs(urlsplit(path).query)["offset"][0])
            if offset == 0:
                return 200, {"projects": first_page, "total": 101}
            return 200, {"projects": second_page, "total": 101}

        with patch.object(oauth, "_oauth_get", side_effect=get_page):
            projects = oauth._list_projects("token")

        self.assertEqual(len(projects), 101)
        self.assertEqual(projects[-1]["$id"], "project-100")

    def test_project_listing_failure_is_not_treated_as_empty(self):
        with patch.object(oauth, "_oauth_get", return_value=(403, {"message": "forbidden"})):
            with self.assertRaisesRegex(RuntimeError, "HTTP 403"):
                oauth._list_projects("token")

    def test_project_listing_rejects_non_advancing_pages(self):
        page = [{"$id": f"project-{i}"} for i in range(100)]
        with patch.object(
                oauth, "_oauth_get",
                return_value=(200, {"projects": page, "total": 250})):
            with self.assertRaisesRegex(RuntimeError, "did not advance"):
                oauth._list_projects("token")

    def test_configured_project_id_takes_precedence(self):
        projects = [
            {"$id": "other", "name": oauth.PROJECT_NAME},
            {"$id": "configured", "name": "Custom project"},
        ]

        self.assertEqual(
            oauth._find_existing_project(projects, {"project_id": "configured"}),
            projects[1],
        )

    def test_unique_default_name_is_matched_case_insensitively(self):
        unrelated = {"$id": "unrelated", "name": "Other project"}
        existing = {"$id": "existing", "name": oauth.PROJECT_NAME.lower()}
        projects = [unrelated, existing]

        self.assertEqual(oauth._find_existing_project(projects), existing)

    def test_unrelated_project_does_not_prevent_creating_jellyfish_project(self):
        projects = [{"$id": "unrelated", "name": "Other project"}]

        self.assertIsNone(oauth._find_existing_project(projects))
        self.assertEqual(oauth._find_named_projects(projects), [])

    def test_existing_granted_project_is_candidate_when_no_default_name_exists(self):
        project = {"$id": "selected", "name": "User-selected project"}

        self.assertEqual(oauth._project_candidates([project]), [project])

    def test_default_named_projects_take_precedence_over_other_granted_projects(self):
        unrelated = {"$id": "unrelated", "name": "Other project"}
        named = {"$id": "named", "name": oauth.PROJECT_NAME}

        self.assertEqual(oauth._project_candidates([unrelated, named]), [named])

    def test_stale_configured_id_falls_back_to_matching_project_search(self):
        unrelated = {"$id": "unrelated", "name": "Other project"}
        existing = {"$id": "existing", "name": oauth.PROJECT_NAME}
        projects = [unrelated, existing]

        self.assertEqual(
            oauth._find_existing_project(
                projects, {"project_id": "deleted-project"}),
            existing,
        )

    def test_ambiguous_default_names_require_explicit_selection(self):
        projects = [
            {"$id": "first", "name": oauth.PROJECT_NAME},
            {"$id": "second", "name": oauth.PROJECT_NAME},
        ]

        self.assertIsNone(oauth._find_existing_project(projects))

    def test_create_reuses_project_that_appears_before_post(self):
        project = {"$id": "existing", "name": oauth.PROJECT_NAME}
        with patch.object(oauth, "_list_projects", return_value=[project]), \
                patch.object(oauth, "_request") as request:
            result = oauth._create_project("token", "org")

        self.assertEqual(result, project)
        request.assert_not_called()

    def test_create_rechecks_after_ambiguous_response_and_never_retries(self):
        project = {"$id": "created", "name": oauth.PROJECT_NAME}
        with patch.object(oauth, "_list_projects",
                          side_effect=[[], [project]]) as list_projects, \
                patch.object(oauth, "_request", return_value=(0, "timeout")) as request:
            result = oauth._create_project("token", "org")

        self.assertEqual(result, project)
        self.assertEqual(request.call_count, 1)
        self.assertEqual(list_projects.call_count, 2)

    def test_create_does_not_retry_server_errors(self):
        with patch.object(oauth, "_list_projects", return_value=[]), \
                patch.object(oauth, "_request",
                             return_value=(500, {"message": "server error"})) as request:
            result = oauth._create_project("token", "org")

        self.assertIsNone(result)
        self.assertEqual(request.call_count, 1)

    def test_create_retries_validation_rejection_with_alternate_org_field(self):
        created = {"$id": "created", "name": oauth.PROJECT_NAME}
        with patch.object(oauth, "_list_projects",
                          side_effect=[[], [], []]), \
                patch.object(
                    oauth, "_request",
                    side_effect=[
                        (400, {"type": "organization_invalid"}),
                        (201, created),
                    ]) as request:
            result = oauth._create_project("token", "org")

        self.assertEqual(result, created)
        self.assertEqual(request.call_count, 2)

    def test_create_retries_missing_projects_write_scope_with_alternate_org_field(self):
        created = {"$id": "created", "name": oauth.PROJECT_NAME}
        with patch.object(oauth, "_list_projects", side_effect=[[], [], []]), \
                patch.object(
                    oauth, "_request",
                    side_effect=[
                        (401, {
                            "type": "general_unauthorized_scope",
                            "message": "missing scopes ([\"projects.write\"])",
                        }),
                        (201, created),
                    ]) as request:
            result = oauth._create_project("token", "org")

        self.assertEqual(result, created)
        self.assertEqual(request.call_count, 2)

    def test_create_does_not_retry_other_unauthorized_responses(self):
        with patch.object(oauth, "_list_projects", return_value=[]), \
                patch.object(
                    oauth, "_request",
                    return_value=(401, {"type": "user_unauthorized"})) as request:
            result = oauth._create_project("token", "org")

        self.assertIsNone(result)
        self.assertEqual(request.call_count, 1)

    def test_plan_quota_error_is_permanent_not_retryable(self):
        with self.assertRaises(oauth._Permanent) as raised:
            oauth._step(
                403,
                {
                    "type": "additional_resource_not_allowed",
                    "message": "The maximum number of databases allowed has been reached.",
                },
                "create database",
            )

        self.assertEqual(raised.exception.lang_key, "sbw_err_plan_limit")


if __name__ == "__main__":
    unittest.main()
