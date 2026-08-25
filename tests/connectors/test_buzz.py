from __future__ import annotations

import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dashboard.api.connectors.buzz import BuzzConnector


SELF = "1" * 64
ACTOR = "2" * 64
OTHER = "3" * 64
ROOT = "a" * 64
MENTION = "b" * 64
REPLY = "c" * 64
IGNORED = "d" * 64
CHANNEL = "11111111-1111-4111-8111-111111111111"
OTHER_CHANNEL = "22222222-2222-4222-8222-222222222222"


class Store:
    def __init__(self, config):
        self.config = config

    def connector(self, source):
        assert source == "buzz"
        return dict(self.config)


class Runner:
    def __init__(self, *, read_contexts=None):
        self.calls = []
        self.read_contexts = read_contexts or {}

    async def __call__(self, args):
        self.calls.append(tuple(args))
        if args[:2] == ["users", "get"] and "--pubkey" not in args:
            return [{"pubkey": SELF, "display_name": "Alex"}]
        if args[:2] == ["channels", "list"]:
            return [
                {"channel_id": CHANNEL, "name": "Product"},
                {"channel_id": OTHER_CHANNEL, "name": "General"},
            ]
        if args[:2] == ["feed", "get"]:
            return [
                {"id": MENTION, "kind": 9, "pubkey": ACTOR, "content": "@Alex please review", "created_at": 1_787_486_400, "tags": [["h", CHANNEL], ["p", SELF]]},
                {"id": REPLY, "kind": 9, "pubkey": ACTOR, "content": "Direct answer", "created_at": 1_787_486_460, "tags": [["h", CHANNEL], ["p", SELF], ["e", ROOT, "", "reply"]]},
                {"id": IGNORED, "kind": 9, "pubkey": OTHER, "content": "Wrong channel", "created_at": 1_787_486_500, "tags": [["h", OTHER_CHANNEL], ["p", SELF]]},
                {"id": "e" * 64, "kind": 9, "pubkey": SELF, "content": "Own message", "created_at": 1_787_486_520, "tags": [["h", CHANNEL], ["p", SELF]]},
            ]
        if args[:2] == ["users", "get"] and "--pubkey" in args:
            return [{"pubkey": ACTOR, "display_name": "Alice", "picture": "https://example.test/alice.png"}]
        if args[:2] == ["messages", "thread"]:
            return []
        if args[:2] == ["messages", "mark-read"]:
            return {"accepted": True, "id": args[3], "state": "read", "scope": "buzz-native"}
        if args[:2] == ["messages", "read-state"]:
            return {"contexts": self.read_contexts}
        raise AssertionError(args)


class BuzzConnectorTests(unittest.TestCase):
    def connector(self, *, event_types=("mention", "reply"), runner=None):
        return BuzzConnector(
            Store({"channel_ids": [CHANNEL], "event_types": list(event_types)}),
            binary=Path("/Applications/Buzz.app/Contents/MacOS/buzz"),
            runner=runner or Runner(),
        )

    def test_buzz_cli_paths_are_portable_and_explicitly_configurable(self):
        with patch.dict(os.environ, {
            "MISSION_CONTROL_BUZZ_CLI": "~/tools/buzz",
            "MISSION_CONTROL_BUZZ_ENV_FILE": "~/secrets/buzz-auth",
        }, clear=False):
            connector = BuzzConnector(Store({"channel_ids": [CHANNEL], "event_types": ["mention"]}))
        self.assertEqual(connector.binary, Path.home() / "tools" / "buzz")
        self.assertEqual(connector.env_path, Path.home() / "secrets" / "buzz-auth")

    def test_buzz_has_no_user_specific_env_file_or_relay_default(self):
        with patch.dict(os.environ, {}, clear=True), patch("shutil.which", return_value=None):
            connector = BuzzConnector(Store({"channel_ids": [CHANNEL], "event_types": ["mention"]}))
        self.assertEqual(connector.binary, Path.home() / ".local" / "bin" / "buzz")
        self.assertIsNone(connector.env_path)

    def test_buzz_requires_relay_and_private_key_from_environment_or_external_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "buzz"
            binary.touch()
            connector = BuzzConnector(Store({}), binary=binary)
            with patch.dict(os.environ, {"BUZZ_PRIVATE_KEY": "fixture-key"}, clear=True):
                with self.assertRaisesRegex(RuntimeError, "authentication is incomplete"):
                    connector._load_env()

    def test_buzz_external_auth_file_cannot_override_process_execution_settings(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "buzz"
            binary.touch()
            auth = Path(tmp) / "buzz-auth"
            auth.write_text(
                "BUZZ_PRIVATE_KEY=fixture-key\n"
                "BUZZ_RELAY_URL=https://buzz.example\n"
                "PATH=/untrusted/bin\n"
                "DYLD_INSERT_LIBRARIES=/untrusted/library\n",
                encoding="utf-8",
            )
            connector = BuzzConnector(Store({}), binary=binary, env_path=auth)
            with patch.dict(os.environ, {"PATH": "/trusted/bin"}, clear=True):
                loaded = connector._load_env()
        self.assertEqual(loaded["PATH"], "/trusted/bin")
        self.assertNotIn("DYLD_INSERT_LIBRARIES", loaded)
        self.assertEqual(loaded["BUZZ_RELAY_URL"], "https://buzz.example")

    def test_discovers_identity_and_channels_before_selection_is_saved(self):
        connector = self.connector()
        result = asyncio.run(connector.discover())
        self.assertEqual(result["identity"], {"id": SELF, "name": "Alex"})
        self.assertEqual(result["channels"], [{"id": CHANNEL, "name": "Product"}, {"id": OTHER_CHANNEL, "name": "General"}])
        self.assertNotIn("private", str(result).lower())

    def test_lists_only_selected_channel_mentions_and_direct_replies(self):
        connector = self.connector()
        items = asyncio.run(connector.list_inbox())

        self.assertEqual([item.kind for item in items], ["reply", "mention"])
        self.assertEqual([item.id for item in items], [REPLY, MENTION])
        self.assertEqual({item.container.name for item in items}, {"Product"})
        self.assertEqual({item.actor.name for item in items}, {"Alice"})
        self.assertTrue(all(item.connection_id is None for item in items))
        self.assertTrue(all(item.context_capability == "attach" for item in items))
        self.assertTrue(all(item.unread is True for item in items))
        self.assertEqual(
            str(items[0].source_url),
            f"buzz://message?channel={CHANNEL}&id={REPLY}&thread={ROOT}",
        )

    def test_local_archive_and_snooze_persist_without_claiming_native_support(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "buzz-state.json"
            connector = BuzzConnector(
                Store({"channel_ids": [CHANNEL], "event_types": ["mention", "reply"]}),
                runner=Runner(),
                state_path=state_path,
            )
            self.assertEqual(len(asyncio.run(connector.list_inbox())), 2)

            archived = connector.archive_local(REPLY)
            self.assertEqual(archived["state"], "archived")
            self.assertEqual([item.id for item in asyncio.run(connector.list_inbox())], [MENTION])

            reloaded = BuzzConnector(
                Store({"channel_ids": [CHANNEL], "event_types": ["mention", "reply"]}),
                runner=Runner(),
                state_path=state_path,
            )
            snoozed = reloaded.snooze_local(MENTION, minutes=60)
            self.assertEqual(snoozed["state"], "snoozed")
            self.assertEqual(asyncio.run(reloaded.list_inbox()), [])
            self.assertFalse(reloaded.supports_archive)
            self.assertFalse(reloaded.supports_snooze)

    def test_corrupt_local_state_values_are_ignored_without_breaking_inbox(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "buzz-state.json"
            state_path.write_text(json.dumps({
                "archived": {MENTION: "not-a-timestamp", "invalid-id": 1},
                "native_read": {REPLY: None},
                "snoozed_until": {MENTION: {"unexpected": True}},
            }), encoding="utf-8")
            connector = BuzzConnector(
                Store({"channel_ids": [CHANNEL], "event_types": ["mention", "reply"]}),
                runner=Runner(),
                state_path=state_path,
            )
            self.assertEqual([item.id for item in asyncio.run(connector.list_inbox())], [REPLY, MENTION])

    def test_event_selection_can_limit_results_to_replies(self):
        items = asyncio.run(self.connector(event_types=("reply",)).list_inbox())
        self.assertEqual([item.id for item in items], [REPLY])

    def test_filters_items_already_read_in_buzz_by_message_or_channel_marker(self):
        message_read = self.connector(runner=Runner(read_contexts={f"msg:{REPLY}": 1_787_486_460}))
        self.assertEqual([item.id for item in asyncio.run(message_read.list_inbox())], [MENTION])

        channel_read = self.connector(runner=Runner(read_contexts={CHANNEL: 1_787_486_460}))
        self.assertEqual(asyncio.run(channel_read.list_inbox()), [])

    def test_health_rejects_empty_unknown_or_inaccessible_selection(self):
        connector = self.connector()
        for config in (
            {"channel_ids": [], "event_types": ["mention"]},
            {"channel_ids": [CHANNEL], "event_types": ["archive"]},
            {"channel_ids": ["33333333-3333-4333-8333-333333333333"], "event_types": ["mention"]},
        ):
            with self.subTest(config=config), self.assertRaises(ValueError):
                asyncio.run(connector.health(config))

    def test_buzz_exposes_native_read_but_keeps_archive_and_snooze_local(self):
        runner = Runner()
        connector = self.connector(runner=runner)
        self.assertTrue(connector.supports_context)
        self.assertTrue(connector.supports_mark_read)
        self.assertFalse(connector.supports_archive)
        self.assertFalse(connector.supports_snooze)
        result = asyncio.run(connector.mark_read(MENTION, unread=False))
        self.assertEqual(result["scope"], "buzz-native")
        self.assertIn(("messages", "mark-read", "--event", MENTION), runner.calls)
        with self.assertRaises(ValueError):
            asyncio.run(connector.mark_read(MENTION, unread=True))
        with self.assertRaises(NotImplementedError):
            asyncio.run(connector.archive(MENTION))
        with self.assertRaises(NotImplementedError):
            asyncio.run(connector.snooze(MENTION, until="tomorrow"))

    def test_native_read_is_cached_locally_after_provider_confirmation(self):
        with tempfile.TemporaryDirectory() as tmp:
            connector = BuzzConnector(
                Store({"channel_ids": [CHANNEL], "event_types": ["mention", "reply"]}),
                runner=Runner(),
                state_path=Path(tmp) / "buzz-state.json",
            )

            asyncio.run(connector.mark_read(REPLY, unread=False))

            self.assertEqual([item.id for item in asyncio.run(connector.list_inbox())], [MENTION])


if __name__ == "__main__":
    unittest.main()
