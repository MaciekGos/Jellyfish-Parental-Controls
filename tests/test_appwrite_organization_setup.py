import unittest
from unittest.mock import patch

import appwrite_local_oauth as oauth
import appwrite_wizard
import lang


class OrganizationSetupTests(unittest.TestCase):
    def test_organizations_are_normalized_and_invalid_items_ignored(self):
        organizations = oauth._organizations_from_response({
            "organizations": [
                {"$id": "org-one", "name": "Family"},
                {"$id": "org-two"},
                {"name": "Missing ID"},
                None,
            ]
        })

        self.assertEqual(organizations, [
            {"id": "org-one", "name": "Family"},
            {"id": "org-two", "name": "org-two"},
        ])

    def test_wait_resumes_when_organization_appears(self):
        org = {"id": "new-org", "name": "Family"}
        with patch.object(oauth, "_fetch_organizations",
                          side_effect=[(200, []), (200, [org])]), \
                patch.object(oauth, "_sleep") as sleep:
            found = oauth._wait_for_organization(
                "oauth-token", {"stop": False}, timeout=10, poll_interval=1)

        self.assertEqual(found, [org])
        sleep.assert_called_once_with(1, {"stop": False})

    def test_wait_stops_promptly_when_cancelled(self):
        stop = {"stop": False}

        def cancel(_duration, flag):
            flag["stop"] = True

        with patch.object(oauth, "_fetch_organizations", return_value=(200, [])), \
                patch.object(oauth, "_sleep", side_effect=cancel):
            self.assertEqual(
                oauth._wait_for_organization(
                    "oauth-token", stop, timeout=30, poll_interval=1),
                [])

    def test_creation_page_redirects_and_explains_automatic_resume(self):
        page = oauth._page_organization_setup().decode("utf-8")

        self.assertEqual(
            oauth.ORGANIZATION_CREATE_URL,
            "https://appwrite.io/?createOrg=true",
        )
        self.assertIn(oauth.ORGANIZATION_CREATE_URL, page)
        self.assertIn(lang.t("sbw_page_create_org_return"), page)
        self.assertIn("window.location.href", page)

    def test_browser_success_page_prominently_reminds_to_sign_out(self):
        page = oauth._page_ok().decode("utf-8")

        self.assertIn('class="notice"', page)
        self.assertIn(lang.t("appwrite_logout_note_title"), page)
        self.assertIn(lang.t("appwrite_child_logout_note"), page)

    def test_organization_setup_messages_cover_supported_languages(self):
        for key in (
            "sbw_page_create_org_title",
            "sbw_page_create_org_body",
            "sbw_page_create_org_button",
            "sbw_page_create_org_return",
            "sbw_status_create_org",
            "sbw_page_choose_project_title",
            "sbw_page_choose_project_body",
            "sbw_status_choose_project",
            "sbw_err_no_orgs",
        ):
            with self.subTest(key=key):
                self.assertEqual(set(lang.STRINGS[key]), set(lang.LANGUAGES))
                self.assertTrue(all(lang.STRINGS[key][code]
                                    for code in lang.LANGUAGES))

    def test_both_wizard_windows_share_the_organization_status(self):
        self.assertEqual(
            appwrite_wizard._oauth_status_key("awaiting_organization"),
            "sbw_status_create_org",
        )
        self.assertEqual(
            appwrite_wizard._oauth_status_key("awaiting_project"),
            "sbw_status_choose_org",
        )
        self.assertEqual(
            appwrite_wizard._oauth_status_key("awaiting_existing_project"),
            "sbw_status_choose_project",
        )


if __name__ == "__main__":
    unittest.main()
