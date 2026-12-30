import importlib
import sys
import types
import unittest
from unittest.mock import patch

import lang

shared_settings_stub = types.ModuleType("shared_settings")
shared_settings_stub.get_fun_facts_settings = lambda: {}
with patch.dict(sys.modules, {"shared_settings": shared_settings_stub}):
    fun_facts = importlib.import_module("fun_facts")


class DefaultActivityTests(unittest.TestCase):
    def setUp(self):
        self.previous_language = lang.get_lang()
        self.settings = {
            "enabled": True,
            "default_enabled": True,
            "parent_facts": [],
            "updated_at": 0,
        }
        self.settings_patch = patch.object(
            fun_facts, "get_settings", return_value=self.settings)
        self.settings_patch.start()
        self.addCleanup(self.settings_patch.stop)
        self.addCleanup(lang.set_lang, self.previous_language)

    def test_default_activities_are_localized_for_every_supported_language(self):
        translated = {}
        for language in lang.LANGUAGES:
            lang.set_lang(language)
            facts = fun_facts.get_all_active_facts()
            self.assertEqual(len(facts), len(fun_facts.DEFAULT_FACTS))
            self.assertTrue(all(isinstance(fact, str) and fact for fact in facts))
            translated[language] = tuple(facts)

        self.assertEqual(
            len({facts[0] for facts in translated.values()}),
            len(lang.LANGUAGES))

    def test_parent_added_facts_remain_available(self):
        self.settings["parent_facts"] = [
            {"text": "Parent activity", "child_id": ""}
        ]
        lang.set_lang("en")

        facts = fun_facts.get_all_active_facts()

        self.assertEqual(facts[-1], "Parent activity")


if __name__ == "__main__":
    unittest.main()
