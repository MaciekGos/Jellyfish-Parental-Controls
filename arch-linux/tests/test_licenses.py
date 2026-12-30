import unittest

import lang
from licenses_data import LICENSE_DEPENDENCIES, MIXKIT_SOUND


class LicensePageTests(unittest.TestCase):
    def test_runtime_dependencies_have_license_and_source_links(self):
        expected = {"pystray", "Pillow", "psutil", "pygame", "mss", "pywin32"}
        self.assertEqual({name for name, _, _ in LICENSE_DEPENDENCIES}, expected)
        self.assertTrue(all(license_name and url.startswith("https://")
                            for _, license_name, url in LICENSE_DEPENDENCIES))

    def test_mixkit_sound_credit_has_source_and_license_links(self):
        self.assertEqual(MIXKIT_SOUND["title"], "Bell tick tock timer")
        self.assertTrue(MIXKIT_SOUND["source_url"].startswith("https://"))
        self.assertTrue(MIXKIT_SOUND["license_url"].startswith("https://"))

    def test_license_page_strings_cover_every_supported_language(self):
        keys = (
            "nav_licenses",
            "licenses_title",
            "licenses_subtitle",
            "licenses_phosphor_details",
            "licenses_dependencies_title",
            "licenses_dependencies_details",
            "licenses_sound_details",
            "licenses_view_license",
            "licenses_view_bundled_license",
            "licenses_view_project",
            "licenses_view_source",
            "licenses_open_failed",
        )
        for key in keys:
            with self.subTest(key=key):
                self.assertEqual(set(lang.STRINGS[key]), set(lang.LANGUAGES))
                self.assertTrue(all(lang.STRINGS[key][code] for code in lang.LANGUAGES))


if __name__ == "__main__":
    unittest.main()
