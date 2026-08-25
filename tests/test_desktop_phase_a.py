from __future__ import annotations

import unittest
from pathlib import Path


class DesktopPhaseATests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = (Path(__file__).resolve().parents[1] / "desktop" / "plugin.js").read_text()

    def test_connector_management_uses_phase_a_actions(self):
        self.assertIn("'Connect'", self.source)
        self.assertIn("'Update access'", self.source)
        self.assertIn("'Remove connection'", self.source)
        self.assertIn("/enabled", self.source)
        self.assertNotIn("/test", self.source)

    def test_removal_explicitly_confirms_credentials_are_deleted(self):
        self.assertIn("window.confirm", self.source)
        self.assertIn("credentials", self.source.lower())

    def test_connected_card_uses_a_visible_switch_and_always_offers_removal(self):
        self.assertIn("Connection active", self.source)
        self.assertIn("translateX(16px)", self.source)
        self.assertIn("var(--ui-accent)", self.source)
        self.assertIn("connector.enabled ? 'ON' : 'OFF'", self.source)
        self.assertNotIn("connector.config_source === 'plugin' && jsx('button'", self.source)

    def test_unconnected_card_explains_api_key_connection(self):
        self.assertIn("Add an API key to connect", self.source)

    def test_multi_account_ui_groups_connections_and_uses_scoped_routes(self):
        self.assertIn("Add account", self.source)
        self.assertIn("function ConnectorGroup", self.source)
        self.assertIn("ctx.rest('/connections')", self.source)
        self.assertIn("connector.connection_id", self.source)
        self.assertIn("/connections/", self.source)
        self.assertIn("task.connection_id", self.source)
        self.assertIn("Connection disconnected", self.source)
        self.assertIn("Switch ON to reconnect", self.source)

    def test_provider_groups_are_accessible_collapsible_summaries(self):
        self.assertIn("const [expanded, setExpanded]", self.source)
        self.assertIn("'aria-expanded': expanded", self.source)
        self.assertIn("'aria-controls': panelId", self.source)
        self.assertIn("id: panelId", self.source)
        self.assertIn("expanded && jsx('div'", self.source)
        self.assertIn("setExpanded(true)", self.source)
        self.assertIn("connector.error", self.source)
        self.assertIn("chevron-down", self.source)


if __name__ == "__main__":
    unittest.main()