from __future__ import annotations

import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dashboard.api.config_store import ConfigStore
from dashboard.api.errors import ConfigError


class ConfigStoreTests(unittest.TestCase):
    def test_default_path_follows_hermes_home(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"HERMES_HOME": tmp}):
            self.assertEqual(ConfigStore().path, Path(tmp) / "mission-control" / "config.json")

    def test_merge_redaction_modes_and_delete(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "mission-control" / "config.json"
            store = ConfigStore(path)
            store.save_connector("linear", {"token": "test-value"})
            store.save_connector("notion", {"token": "other", "data_source_id": "ds"})
            self.assertEqual(store.connector("linear")["token"], "test-value")
            self.assertEqual(store.redacted(), {"linear": {"configured": True}, "notion": {"configured": True}})
            if os.name == "posix":
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
                self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
            store.delete_connector("linear")
            self.assertEqual(store.connector("linear"), {})
            self.assertEqual(store.connector("notion")["data_source_id"], "ds")

    def test_enabled_state_is_separate_from_credentials_and_defaults_true(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "mission-control" / "config.json"
            store = ConfigStore(path)
            store.save_connector("linear", {"token": "existing-token"})

            self.assertTrue(store.is_enabled("linear"))
            store.set_enabled("linear", False)

            self.assertFalse(store.is_enabled("linear"))
            self.assertEqual(store.connector("linear"), {"token": "existing-token"})
            self.assertNotIn("existing-token", json.dumps(store.connector_state("linear")))

            reloaded = ConfigStore(path)
            self.assertFalse(reloaded.is_enabled("linear"))
            reloaded.set_enabled("linear", True)
            self.assertEqual(reloaded.connector("linear"), {"token": "existing-token"})

    def test_account_summary_is_non_secret_and_removed_with_connection(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = ConfigStore(Path(tmp) / "config.json")
            store.save_connector("linear", {"token": "existing-token"})
            summary = {
                "provider": "linear",
                "user": {"id": "user-1", "name": "Alex"},
                "workspace": {"id": "workspace-1", "name": "Workspace"},
            }
            store.save_account_summary("linear", summary)

            self.assertEqual(store.connector_state("linear")["account_summary"], summary)
            self.assertNotIn("existing-token", json.dumps(store.connector_state("linear")))
            store.delete_connector("linear")
            self.assertEqual(store.connector_state("linear"), {})

    def test_save_connection_persists_credentials_state_and_summary_in_one_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = ConfigStore(Path(tmp) / "config.json")
            summary = {"provider": "linear", "user": {"id": "me", "name": "Alex"}}

            with patch.object(store, "_write", wraps=store._write) as write:
                store.save_connection("linear", {"token": "new-token"}, summary)

            self.assertEqual(write.call_count, 1)
            self.assertEqual(store.connector("linear"), {"token": "new-token"})
            self.assertTrue(store.is_enabled("linear"))
            self.assertEqual(store.connector_state("linear")["account_summary"], summary)

    def test_disconnect_external_connector_hides_fallback_without_storing_or_deleting_credentials(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = ConfigStore(Path(tmp) / "config.json")
            store.save_account_summary("multica", {"provider": "multica", "user": {"name": "Alex"}})

            store.disconnect_external_connector("multica")

            self.assertTrue(store.is_disconnected("multica"))
            self.assertFalse(store.is_enabled("multica"))
            self.assertEqual(store.connector("multica"), {})
            self.assertNotIn("account_summary", store.connector_state("multica"))

            reloaded = ConfigStore(store.path)
            self.assertTrue(reloaded.is_disconnected("multica"))

    def test_corrupt_file_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text("{broken")
            store = ConfigStore(path)
            with self.assertRaises(ConfigError):
                store.save_connector("linear", {"token": "new"})
            self.assertEqual(path.read_text(), "{broken")

    def test_legacy_connections_migrate_atomically_with_stable_default_ids(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text(json.dumps({
                "linear": {"token": "linear-legacy"},
                "notion": {"token": "notion-legacy", "data_source_id": "ds", "mapping": {}},
                "_connector_state": {
                    "linear": {"enabled": True, "account_summary": {"provider": "linear", "user": {"name": "Alex"}}},
                    "notion": {"enabled": False, "account_summary": {"provider": "notion", "data_source": {"name": "Tasks"}}},
                    "multica": {"enabled": True, "account_summary": {"provider": "multica", "user": {"name": "Alex"}}},
                },
            }))
            store = ConfigStore(path)

            with patch.object(store, "_write", wraps=store._write) as write:
                store.migrate_legacy()

            self.assertEqual(write.call_count, 1)
            self.assertEqual([item["id"] for item in store.connection_records("linear")], ["linear-default"])
            self.assertEqual(store.connection("linear", "linear-default")["token"], "linear-legacy")
            self.assertFalse(store.connection_records("notion")[0]["enabled"])
            self.assertEqual(store.external_connection_state("multica", "multica-cli")["account_summary"]["user"]["name"], "Alex")
            serialized = path.read_text()
            self.assertIn("linear-legacy", serialized)
            self.assertNotIn('"linear": {"token"', serialized)

            with patch.object(store, "_write", wraps=store._write) as second_write:
                store.migrate_legacy()
            self.assertEqual(second_write.call_count, 0)

    def test_multiple_connections_are_isolated_and_have_stable_ids(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = ConfigStore(Path(tmp) / "config.json")
            store.migrate_legacy()
            first = store.create_connection("linear", {"token": "first"}, {"provider": "linear", "user": {"name": "First"}}, connection_id="linear-first")
            second = store.create_connection("linear", {"token": "second"}, {"provider": "linear", "user": {"name": "Second"}}, connection_id="linear-second")

            self.assertEqual((first, second), ("linear-first", "linear-second"))
            self.assertEqual([item["id"] for item in store.connection_records("linear")], ["linear-first", "linear-second"])
            store.set_connection_enabled("linear", "linear-second", False)
            enabled_after_update = store.update_connection("linear", "linear-second", {"token": "second-updated"}, {"provider": "linear"})
            self.assertFalse(enabled_after_update)
            store.delete_connection("linear", "linear-first")

            self.assertEqual(store.connection("linear", "linear-second")["token"], "second-updated")
            self.assertFalse(store.connection_records("linear")[0]["enabled"])
            self.assertEqual(store.connection("linear", "linear-first"), {})

    def test_duplicate_or_invalid_connection_ids_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = ConfigStore(Path(tmp) / "config.json")
            store.migrate_legacy()
            store.create_connection("linear", {"token": "first"}, {}, connection_id="linear-first")
            with self.assertRaises(ValueError):
                store.create_connection("linear", {"token": "duplicate"}, {}, connection_id="linear-first")
            with self.assertRaises(ValueError):
                store.create_connection("linear", {"token": "bad"}, {}, connection_id="../bad")
            with self.assertRaises(ValueError):
                store.create_connection("multica", {"token": "reserved"}, {}, connection_id="multica-cli")
            with self.assertRaises(ValueError):
                store.create_connection("linear", {"token": "colon"}, {}, connection_id="linear:custom")

    def test_external_multica_cli_state_is_independent_from_plugin_accounts(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = ConfigStore(Path(tmp) / "config.json")
            store.migrate_legacy()
            store.create_connection("multica", {"server_url": "https://example.test", "workspace_id": "w", "token": "plugin-token"}, {}, connection_id="multica-plugin")
            store.save_external_connection_state("multica", "multica-cli", {"enabled": True})

            store.disconnect_external_connection("multica", "multica-cli")

            self.assertEqual(store.connection("multica", "multica-plugin")["token"], "plugin-token")
            self.assertTrue(store.external_connection_state("multica", "multica-cli")["disconnected"])

    def test_corrupt_v2_connection_records_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text(json.dumps({
                "schema_version": 2,
                "connections": {"linear": [
                    {"id": "linear-duplicate", "enabled": True, "config_source": "plugin", "config": {"token": "one"}},
                    {"id": "linear-duplicate", "enabled": True, "config_source": "plugin", "config": {"token": "two"}},
                ]},
                "external_connections": {},
            }))
            with self.assertRaises(ConfigError):
                ConfigStore(path).connection_records("linear")

    def test_buzz_selection_is_profile_scoped_without_copying_external_credentials(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = ConfigStore(Path(tmp) / "config.json")
            store.create_connection(
                "buzz",
                {"channel_ids": ["channel-1"], "event_types": ["mention", "reply"]},
                {"provider": "buzz", "user": {"id": "me", "name": "Alex"}},
                connection_id="buzz-default",
            )

            self.assertEqual(
                store.connection("buzz", "buzz-default"),
                {"channel_ids": ["channel-1"], "event_types": ["mention", "reply"]},
            )
            serialized = store.path.read_text()
            self.assertNotIn("private_key", serialized)
            self.assertNotIn("auth_tag", serialized)


if __name__ == "__main__":
    unittest.main()
