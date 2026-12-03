"""Verify the new selector survives schema-based save and runtime updates."""

import unittest
from types import SimpleNamespace

from astrbot_plugin_private_companion.page_api import PrivateCompanionPageApi
from astrbot_plugin_private_companion.token_budget import TokenBudgetMixin

KEY = "CONVERSATION_SIMPLE_CHAT_PROVIDER_ID"


class SimpleChatConfigTests(unittest.TestCase):
    def test_schema_save_read_and_reload_preserve_selection_and_blank(self):
        plugin = SimpleNamespace(config={"model_assignment_config": {}})
        api = PrivateCompanionPageApi.__new__(PrivateCompanionPageApi)
        api.plugin = plugin
        api._schema_key_index_cache = None
        self.assertIn(KEY, api._allowed_provider_keys())
        self.assertEqual("", api._schema_item_for_key(KEY)["default"])
        for value in ("provider/light", ""):
            api._set_config_value(KEY, value)
            api._apply_config_value(KEY, value)
            self.assertEqual(value, plugin.conversation_simple_chat_provider_id)
            self.assertEqual(value, api._provider_settings()[KEY])
            self.assertEqual(value, plugin.config["model_assignment_config"][KEY])
            api._schema_key_index_cache = None
            self.assertEqual(value, api._provider_settings()[KEY])
            for mode in ("centralized", "precision", "quick"):
                self.assertEqual(
                    value, api._expand_provider_overwrite_bundle(mode, {})[KEY]
                )

    def test_centralized_mode_keeps_independent_budget_key(self):
        plugin = SimpleNamespace(provider_config_mode="centralized")
        self.assertEqual(
            KEY,
            TokenBudgetMixin._model_provider_key_for_call(
                plugin, "chat", "provider/light", KEY
            ),
        )


if __name__ == "__main__":
    unittest.main()
