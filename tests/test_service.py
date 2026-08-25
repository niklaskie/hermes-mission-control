from __future__ import annotations

import asyncio
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from dashboard.api.config_store import ConfigStore
from dashboard.api.connectors.base import InboxConnector, TaskConnector
from dashboard.api.models import EntityRef, NormalizedInboxItem, NormalizedTask, TaskContext, TaskStatus
from dashboard.api.service import MissionControlService


class Fake(TaskConnector):
    name = "Fake"
    supports_status_update = True

    def __init__(self, source, *, configured=True, error=None, timestamp="2026-01-01T00:00:00Z"):
        self.id = source
        self.configured = configured
        self.error = error
        self.timestamp = timestamp

    def is_configured(self): return self.configured
    async def health(self, config_override=None): return {"ok": True}
    async def list_tasks(self, limit=100):
        if self.error: raise RuntimeError(self.error)
        return [NormalizedTask(source=self.id, id=f"{self.id}-1", url="https://example.test/1", workspace=EntityRef(id="w", name="W"), container=EntityRef(id="c", name="C"), title=self.id, status=TaskStatus(id="s", label="Todo", category="unstarted"), status_options=[TaskStatus(id="s", label="Todo", category="unstarted")], updated_at=self.timestamp)]
    async def get_task_context(self, task_id): raise NotImplementedError
    async def update_status(self, task_id, status_id): raise NotImplementedError


class ServiceTests(unittest.TestCase):
    def test_partial_failure_is_isolated_and_sorted(self):
        service = MissionControlService([Fake("linear", timestamp="2026-01-02T00:00:00Z"), Fake("notion", error="notion down"), Fake("multica", timestamp="2026-01-03T00:00:00Z")])
        result = asyncio.run(service.list_tasks())
        self.assertEqual([item["source"] for item in result["tasks"]], ["multica", "linear"])
        self.assertEqual(result["errors"], {"notion": "notion down"})

    def test_unconfigured_connector_is_not_called(self):
        connector = Fake("linear", configured=False, error="must not run")
        service = MissionControlService([connector])
        self.assertEqual(asyncio.run(service.list_tasks())["sources"], [])
        self.assertFalse(asyncio.run(service.connector_statuses())[0]["enabled"])

    def test_disabled_connector_is_not_polled_and_can_be_reenabled_without_credentials(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = ConfigStore(Path(tmp) / "config.json")
            store.save_connector("linear", {"token": "kept-secret"})
            store.set_enabled("linear", False)
            connector = Fake("linear", error="must not run")
            service = MissionControlService([connector], store=store)

            disabled = asyncio.run(service.list_tasks())
            self.assertEqual(disabled["sources"], [])
            self.assertEqual(disabled["errors"], {})
            self.assertEqual(store.connector("linear")["token"], "kept-secret")

            store.set_enabled("linear", True)
            connector.error = None
            self.assertEqual(asyncio.run(service.list_tasks())["sources"], ["linear"])

    def test_disconnected_external_fallback_is_reported_unconfigured_and_not_polled(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = ConfigStore(Path(tmp) / "config.json")
            store.disconnect_external_connector("multica")
            connector = Fake("multica", configured=True, error="must not run")
            service = MissionControlService([connector], store=store)

            status = asyncio.run(service.connector_statuses())[0]
            self.assertFalse(status["configured"])
            self.assertFalse(status["enabled"])
            self.assertIsNone(status["config_source"])
            self.assertEqual(asyncio.run(service.list_tasks())["sources"], [])

    def test_connector_status_is_sanitized_and_disabled_status_uses_cached_identity(self):
        class IdentityFake(Fake):
            async def health(self, config_override=None):
                return {
                    "ok": True,
                    "identity": {"id": "user-1", "name": "Alex"},
                    "workspace": {"id": "workspace-1", "name": "Workspace"},
                    "token": "must-not-leak",
                }

        with tempfile.TemporaryDirectory() as tmp:
            store = ConfigStore(Path(tmp) / "config.json")
            store.save_connector("linear", {"token": "kept-secret"})
            service = MissionControlService([IdentityFake("linear")], store=store)

            status = asyncio.run(service.connector_statuses())[0]
            self.assertTrue(status["enabled"])
            self.assertEqual(status["account_summary"]["user"]["name"], "Alex")
            self.assertEqual(status["account_summary"]["workspace"]["name"], "Workspace")
            self.assertNotIn("must-not-leak", str(status))
            self.assertNotIn("kept-secret", str(status))

            store.set_enabled("linear", False)
            cached = asyncio.run(service.connector_statuses())[0]
            self.assertFalse(cached["enabled"])
            self.assertFalse(cached["healthy"])
            self.assertEqual(cached["account_summary"], status["account_summary"])

    def test_unknown_source_is_rejected(self):
        with self.assertRaises(Exception):
            MissionControlService([]).connector("missing")

    def test_multi_account_fanout_keeps_same_provider_tasks_attributable(self):
        class AccountFake(Fake):
            def __init__(self, scoped_store):
                super().__init__("linear")
                self.store = scoped_store

            def is_configured(self): return bool(self.store.connector("linear"))
            async def health(self, config_override=None):
                config = config_override or self.store.connector("linear")
                return {"ok": True, "identity": {"id": config["token"], "name": config["token"]}}
            async def list_tasks(self, limit=100):
                config = self.store.connector("linear")
                task = (await super().list_tasks(limit))[0]
                return [task.model_copy(update={"title": config["token"]})]
            async def get_task_context(self, task_id):
                task = (await self.list_tasks())[0]
                return TaskContext(task=task, description=self.store.connector("linear")["token"], source_url=task.url)
            async def update_status(self, task_id, status_id):
                return (await self.list_tasks())[0]

        with tempfile.TemporaryDirectory() as tmp:
            store = ConfigStore(Path(tmp) / "config.json")
            store.migrate_legacy()
            store.create_connection("linear", {"token": "Account A"}, {"provider": "linear", "user": {"name": "Account A"}}, connection_id="linear-a")
            store.create_connection("linear", {"token": "Account B"}, {"provider": "linear", "user": {"name": "Account B"}}, connection_id="linear-b")
            service = MissionControlService({"linear": AccountFake}, store=store)

            with self.assertRaises(Exception) as ambiguous:
                service.connector("linear")
            self.assertEqual(getattr(ambiguous.exception, "status_code", None), 409)

            result = asyncio.run(service.list_tasks())
            self.assertEqual({item["connection_id"] for item in result["tasks"]}, {"linear-a", "linear-b"})
            self.assertEqual({item["connection_name"] for item in result["tasks"]}, {"Account A", "Account B"})
            self.assertEqual(len({f'{item["connection_id"]}:{item["id"]}' for item in result["tasks"]}), 2)

            store.set_connection_enabled("linear", "linear-b", False)
            disabled = asyncio.run(service.list_tasks())
            self.assertEqual([item["connection_id"] for item in disabled["tasks"]], ["linear-a"])
            context = asyncio.run(service.get_task_context("linear", "linear-a", "linear-1"))
            self.assertEqual(context.task.connection_id, "linear-a")
            self.assertEqual(context.description, "Account A")
            updated = asyncio.run(service.update_status("linear", "linear-a", "linear-1", "s"))
            self.assertEqual(updated.connection_id, "linear-a")
            self.assertEqual(updated.connection_name, "Account A")

    def test_multi_account_statuses_are_isolated_and_unconfigured_provider_has_placeholder(self):
        class AccountFake(Fake):
            def __init__(self, scoped_store):
                super().__init__("linear")
                self.store = scoped_store
            def is_configured(self): return bool(self.store.connector("linear"))
            async def health(self, config_override=None):
                token = (config_override or self.store.connector("linear"))["token"]
                if token == "broken": raise RuntimeError("account down")
                return {"ok": True, "identity": {"id": token, "name": token}}

        with tempfile.TemporaryDirectory() as tmp:
            store = ConfigStore(Path(tmp) / "config.json")
            store.migrate_legacy()
            store.create_connection("linear", {"token": "healthy"}, {}, connection_id="linear-healthy")
            store.create_connection("linear", {"token": "broken"}, {}, connection_id="linear-broken")
            service = MissionControlService({"linear": AccountFake, "notion": AccountFake}, store=store)

            statuses = asyncio.run(service.connection_statuses())
            by_id = {item["connection_id"]: item for item in statuses}
            self.assertTrue(by_id["linear-healthy"]["healthy"])
            self.assertEqual(by_id["linear-broken"]["error"], "account down")
            self.assertFalse(by_id[None]["configured"])
            self.assertEqual(by_id[None]["id"], "notion")
            legacy = asyncio.run(service.connector_statuses())
            self.assertEqual(len(legacy), 2)
            self.assertEqual({item["id"] for item in legacy}, {"linear", "notion"})

    def test_disconnected_multica_cli_remains_visible_and_can_be_reenabled(self):
        class CliFake(Fake):
            def __init__(self, _scoped_store): super().__init__("multica")

        with tempfile.TemporaryDirectory() as tmp:
            store = ConfigStore(Path(tmp) / "config.json")
            store.migrate_legacy()
            store.save_external_connection_state("multica", "multica-cli", {"enabled": False, "disconnected": True})
            service = MissionControlService({"multica": CliFake}, store=store)

            disconnected = asyncio.run(service.connection_statuses())[0]
            self.assertEqual(disconnected["connection_id"], "multica-cli")
            self.assertTrue(disconnected["configured"])
            self.assertTrue(disconnected["disconnected"])
            self.assertFalse(disconnected["enabled"])

            store.set_external_connection_enabled("multica", "multica-cli", True)
            reconnected = asyncio.run(service.connection_statuses())[0]
            self.assertFalse(reconnected["disconnected"])
            self.assertTrue(reconnected["enabled"])

    def test_buzz_inbox_fanout_is_connection_scoped_sorted_and_failure_isolated(self):
        class InboxFake(InboxConnector):
            id = "buzz"
            name = "Buzz"
            supports_context = True

            def __init__(self, scoped_store): self.store = scoped_store
            def is_configured(self): return bool(self.store.connector("buzz"))
            async def health(self, config_override=None): return {"ok": True}
            async def list_inbox(self, limit=100):
                config = self.store.connector("buzz")
                if config.get("error"): raise RuntimeError(config["error"])
                return [NormalizedInboxItem(
                    source="buzz",
                    id="a" * 64,
                    kind="mention",
                    title=config["title"],
                    created_at=config["created_at"],
                    unread=bool(config.get("unread", True)),
                    source_url="https://buzz.example/channels/channel-1",
                    context_capability="attach",
                )]

        with tempfile.TemporaryDirectory() as tmp:
            store = ConfigStore(Path(tmp) / "config.json")
            store.create_connection("buzz", {"title": "Older", "created_at": "2026-08-23T00:00:00Z"}, {"provider": "buzz", "user": {"name": "One"}}, connection_id="buzz-one")
            store.create_connection("buzz", {"title": "Newer", "created_at": "2026-08-23T01:00:00Z"}, {"provider": "buzz", "user": {"name": "Two"}}, connection_id="buzz-two")
            store.create_connection("buzz", {"error": "buzz down"}, {}, connection_id="buzz-broken")
            service = MissionControlService({}, inbox_connectors={"buzz": InboxFake}, store=store)

            result = asyncio.run(service.list_inbox())
            self.assertEqual([item["title"] for item in result["items"]], ["Newer", "Older"])
            self.assertEqual([item["connection_id"] for item in result["items"]], ["buzz-two", "buzz-one"])
            self.assertEqual(result["errors"], {"buzz:buzz-broken": "buzz down"})
            self.assertEqual(result["sources"], ["buzz"])

            statuses = asyncio.run(service.inbox_connection_statuses())
            self.assertTrue(all(item["supports_context"] for item in statuses))
            self.assertTrue(all(not item["supports_mark_read"] for item in statuses))
            self.assertTrue(all(not item["supports_archive"] for item in statuses))
            self.assertTrue(all(not item["supports_snooze"] for item in statuses))

    def test_inbox_fanout_returns_only_unread_items(self):
        class InboxFake(InboxConnector):
            id = "linear"
            name = "Linear"
            def __init__(self, scoped_store): self.store = scoped_store
            def is_configured(self): return bool(self.store.connector("linear"))
            async def health(self, config_override=None): return {"ok": True}
            async def list_inbox(self, limit=100):
                return [
                    NormalizedInboxItem(source="linear", id="unread-1", kind="notification", title="Unread", created_at="2026-08-24T02:00:00Z", unread=True, source_url="https://example.test/unread"),
                    NormalizedInboxItem(source="linear", id="read-1", kind="notification", title="Read", created_at="2026-08-24T01:00:00Z", unread=False, source_url="https://example.test/read"),
                ]

        with tempfile.TemporaryDirectory() as tmp:
            store = ConfigStore(Path(tmp) / "config.json")
            store.create_connection("linear", {"token": "x"}, {}, connection_id="linear-one")
            result = asyncio.run(MissionControlService({}, inbox_connectors={"linear": InboxFake}, store=store).list_inbox())

        self.assertEqual([item["id"] for item in result["items"]], ["unread-1"])

    def test_shared_provider_inbox_reuses_task_connections_enabled_state_and_caps_global_results(self):
        class SharedInboxFake(InboxConnector):
            name = "Shared inbox"
            supports_context = True
            supports_mark_read = True
            supports_archive = True
            read_scope = "native"
            archive_scope = "native"

            def __init__(self, scoped_store):
                self.store = scoped_store
                self.id = scoped_store.source

            def is_configured(self): return bool(self.store.connector(self.id))
            async def health(self, config_override=None): return {"ok": True}
            async def list_inbox(self, limit=100):
                config = self.store.connector(self.id)
                return [
                    NormalizedInboxItem(
                        source=self.id,
                        id=f"event-{index}",
                        kind="notification",
                        title=f"{self.id}-{index}",
                        created_at=f"2026-08-24T00:{index // 60:02d}:{index % 60:02d}Z",
                        unread=True,
                        source_url=f"https://example.test/{self.id}/{index}",
                        context_capability="attach",
                    )
                    for index in range(config["count"])
                ]

        class SharedTaskFake(Fake):
            def __init__(self, scoped_store):
                super().__init__(scoped_store.source)
                self.store = scoped_store
            def is_configured(self): return bool(self.store.connector(self.id))

        with tempfile.TemporaryDirectory() as tmp:
            store = ConfigStore(Path(tmp) / "config.json")
            store.create_connection("linear", {"count": 100}, {}, connection_id="linear-work")
            store.create_connection("notion", {"count": 100}, {}, connection_id="notion-work")
            store.create_connection("multica", {"count": 100}, {}, connection_id="multica-disabled")
            store.set_connection_enabled("multica", "multica-disabled", False)
            factories = {source: SharedTaskFake for source in ("linear", "notion", "multica")}
            inbox_factories = {source: SharedInboxFake for source in ("linear", "notion", "multica")}
            service = MissionControlService(factories, inbox_connectors=inbox_factories, store=store)

            result = asyncio.run(service.list_inbox(limit=100))

            self.assertEqual(len(result["items"]), 200)
            self.assertEqual(result["sources"], ["linear", "notion"])
            self.assertNotIn("multica", {item["source"] for item in result["items"]})
            self.assertEqual(result["items"], sorted(result["items"], key=lambda item: item["created_at"], reverse=True))
            self.assertEqual(result["capabilities"]["linear:linear-work"], {
                "supports_context": True,
                "supports_mark_read": True,
                "supports_archive": True,
                "supports_snooze": False,
                "read_scope": "native",
                "archive_scope": "native",
                "snooze_scope": "none",
            })

            statuses = asyncio.run(service.all_connection_statuses())
            shared = [item for item in statuses if item["id"] == "linear" and item["connection_id"] == "linear-work"]
            self.assertEqual(len(shared), 1)
            self.assertTrue(shared[0]["supports_mark_read"])
            self.assertTrue(shared[0]["supports_archive"])

    def test_native_inbox_archive_dispatches_to_exact_connection(self):
        calls = []

        class NativeInboxFake(InboxConnector):
            id = "linear"
            name = "Linear"
            supports_archive = True
            archive_scope = "native"
            def __init__(self, scoped_store): self.store = scoped_store
            def is_configured(self): return bool(self.store.connector("linear"))
            async def health(self, config_override=None): return {"ok": True}
            async def list_inbox(self, limit=100): return []
            async def archive(self, item_id):
                calls.append((self.store.connection_id, item_id))
                return {"ok": True, "scope": "linear-native", "id": item_id}

        with tempfile.TemporaryDirectory() as tmp:
            store = ConfigStore(Path(tmp) / "config.json")
            store.create_connection("linear", {"token": "one"}, {}, connection_id="linear-one")
            store.create_connection("linear", {"token": "two"}, {}, connection_id="linear-two")
            service = MissionControlService({}, inbox_connectors={"linear": NativeInboxFake}, store=store)

            result = asyncio.run(service.archive_inbox("linear", "linear-two", "notification-1"))

        self.assertEqual(result["scope"], "linear-native")
        self.assertEqual(calls, [("linear-two", "notification-1")])

    def test_multica_cli_external_connection_is_reused_by_inbox_without_copying_credentials(self):
        class CliInboxFake(InboxConnector):
            id = "multica"
            name = "Multica"
            def __init__(self, scoped_store): self.store = scoped_store
            def is_configured(self): return self.store.external
            async def health(self, config_override=None): return {"ok": True}
            async def list_inbox(self, limit=100): return []

        with tempfile.TemporaryDirectory() as tmp:
            store = ConfigStore(Path(tmp) / "config.json")
            service = MissionControlService({}, inbox_connectors={"multica": CliInboxFake}, store=store)

            bindings = service._inbox_bindings()

        self.assertEqual(len(bindings), 1)
        self.assertEqual(bindings[0]["connection_id"], "multica-cli")
        self.assertTrue(bindings[0]["external"])
        self.assertEqual(store.connection_records("multica"), [])

    def test_local_inbox_read_dispatches_without_claiming_native_support(self):
        class LocalInboxFake(InboxConnector):
            id = "notion"
            name = "Notion"
            read_scope = "local"
            def __init__(self, scoped_store): self.store = scoped_store
            def is_configured(self): return bool(self.store.connector("notion"))
            async def health(self, config_override=None): return {"ok": True}
            async def list_inbox(self, limit=100): return []
            def mark_read_local(self, item_id): return {"ok": True, "scope": "mission-control-local", "id": item_id}

        with tempfile.TemporaryDirectory() as tmp:
            store = ConfigStore(Path(tmp) / "config.json")
            store.create_connection("notion", {"token": "x"}, {}, connection_id="notion-one")
            service = MissionControlService({}, inbox_connectors={"notion": LocalInboxFake}, store=store)
            result = asyncio.run(service.mark_inbox_read("notion", "notion-one", "activity-1"))

        self.assertEqual(result["scope"], "mission-control-local")

    def test_inbox_context_routes_through_exact_connection_and_preserves_attribution(self):
        class ContextInboxFake(InboxConnector):
            id = "linear"
            name = "Linear"
            supports_context = True
            def __init__(self, scoped_store): self.store = scoped_store
            def is_configured(self): return bool(self.store.connector("linear"))
            async def health(self, config_override=None): return {"ok": True}
            async def list_inbox(self, limit=100): return []
            async def get_inbox_context(self, item_id):
                task = NormalizedTask(source="linear", id="issue-1", url="https://example.test/issue-1", workspace=EntityRef(id="w", name="W"), container=EntityRef(id="c", name="C"), title=item_id, status=TaskStatus(id="s", label="Todo", category="unstarted"), status_options=[], updated_at="2026-08-24T00:00:00Z")
                return TaskContext(task=task, source_url=task.url)

        with tempfile.TemporaryDirectory() as tmp:
            store = ConfigStore(Path(tmp) / "config.json")
            store.create_connection("linear", {"token": "one"}, {"user": {"name": "Work"}}, connection_id="linear-work")
            service = MissionControlService({}, inbox_connectors={"linear": ContextInboxFake}, store=store)
            context = asyncio.run(service.get_inbox_context("linear", "linear-work", "notification-1"))

        self.assertEqual(context.task.connection_id, "linear-work")
        self.assertEqual(context.task.connection_name, "Work")


if __name__ == "__main__":
    unittest.main()
