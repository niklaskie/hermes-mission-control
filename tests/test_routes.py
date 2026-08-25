from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

import dashboard.api as api
from dashboard.api.models import EntityRef, NormalizedTask, TaskContext, TaskStatus


def task(source="linear"):
    return NormalizedTask(source=source, id="task-1", key="KEY-1", url="https://example.test/task-1", workspace=EntityRef(id="w", name="W"), container=EntityRef(id="c", name="C"), title="Task", status=TaskStatus(id="todo", label="Todo", category="unstarted"), status_options=[TaskStatus(id="todo", label="Todo", category="unstarted")], updated_at="2026-08-22T00:00:00Z")


class FakeConnector:
    id = "linear"
    name = "Linear"
    supports_status_update = True
    def is_configured(self): return True
    fail_health = False
    source = "plugin"
    def config_source(self): return self.source
    async def health(self, override=None):
        if self.fail_health: raise ValueError("Invalid credentials")
        return {"ok": True, "identity": {"id": "me", "name": "Alex"}, "workspace": {"id": "w", "name": "Workspace"}}
    async def discover_data_sources(self, token): return {"identity": {"id": "me"}, "data_sources": [{"id": "ds-1", "name": "Tasks", "url": None}], "truncated": False}
    async def discover(self): return {"identity": {"id": "me", "name": "Alex"}, "workspace": {"id": "https://buzz.example", "name": "buzz.example"}, "channels": [{"id": "channel-1", "name": "Product"}]}
    async def get_task_context(self, task_id): return TaskContext(task=task(), description="Context", source_url="https://example.test/task-1")
    async def update_status(self, task_id, status_id): return task()


class FakeService:
    def __init__(self): self.item = FakeConnector(); self.calls = []
    async def connector_statuses(self): return [{"id": "linear", "display_name": "Linear", "configured": True, "healthy": True, "error": None, "supports_status_update": True}]
    async def connection_statuses(self): return [{"id": "linear", "connection_id": "linear-default", "display_name": "Linear", "configured": True, "healthy": True, "error": None, "supports_status_update": True}]
    async def all_connection_statuses(self): return await self.connection_statuses()
    def provider_statuses(self, statuses): return [{**statuses[0], "connection_count": len(statuses)}]
    def all_provider_statuses(self, statuses): return self.provider_statuses(statuses)
    async def list_tasks(self, limit=100): return {"tasks": [task().model_dump(mode="json")], "sources": ["linear"], "errors": {}, "refreshed_at": "2026-08-22T00:00:00Z"}
    async def list_inbox(self, limit=100): return {"items": [], "sources": [], "errors": {}, "refreshed_at": "2026-08-23T00:00:00Z"}
    async def archive_inbox(self, source, connection_id, item_id):
        self.calls.append(("archive-inbox", source, connection_id, item_id))
        return {"ok": True, "state": "archived", "id": item_id}
    def snooze_inbox_local(self, source, connection_id, item_id, minutes):
        self.calls.append(("snooze-inbox", source, connection_id, item_id, minutes))
        return {"ok": True, "state": "snoozed", "id": item_id}
    async def mark_inbox_read(self, source, connection_id, item_id):
        self.calls.append(("read-inbox", source, connection_id, item_id))
        return {"ok": True, "state": "read", "scope": "buzz-native", "id": item_id}
    async def get_inbox_context(self, source, connection_id, item_id):
        self.calls.append(("inbox-context", source, connection_id, item_id))
        return await self.item.get_task_context(item_id)
    def connector(self, source, connection_id=None):
        if source not in {"multica", "linear", "notion"}:
            from dashboard.api.errors import UnknownConnectorError
            raise UnknownConnectorError("Unknown connector")
        self.calls.append(("connector", source, connection_id))
        return self.item
    def connector_for_config(self, source): return self.connector(source)
    def inbox_connector_for_config(self, source):
        if source != "buzz":
            from dashboard.api.errors import UnknownConnectorError
            raise UnknownConnectorError("Unknown connector")
        self.item.id = "buzz"
        return self.item
    def connection_connector(self, source, connection_id=None): return self.connector(source, connection_id)
    async def get_task_context(self, source, connection_id, task_id):
        self.calls.append(("context", source, connection_id, task_id))
        return await self.item.get_task_context(task_id)
    async def update_status(self, source, connection_id, task_id, status_id):
        self.calls.append(("status", source, connection_id, task_id, status_id))
        return await self.item.update_status(task_id, status_id)


class FakeStore:
    def __init__(self): self.saved = {}; self.deleted = []; self.disconnected = []; self.enabled = {}; self.summaries = {}; self.connections = {}; self.updated = []
    def save_connector(self, source, config): self.saved[source] = config
    def save_connection(self, source, config, summary):
        self.saved[source] = config
        self.enabled[source] = True
        self.summaries[source] = summary
    def delete_connector(self, source): self.deleted.append(source)
    def disconnect_external_connector(self, source): self.disconnected.append(source)
    def set_enabled(self, source, enabled): self.enabled[source] = enabled
    def save_account_summary(self, source, summary): self.summaries[source] = summary
    def create_connection(self, source, config, summary):
        connection_id = f"{source}-{len(self.connections.get(source, [])) + 1}"
        self.connections.setdefault(source, []).append({"id": connection_id, "config": config, "summary": summary, "enabled": True})
        return connection_id
    def update_connection(self, source, connection_id, config, summary):
        self.updated.append((source, connection_id, config, summary))
        return True
    def set_connection_enabled(self, source, connection_id, enabled): self.enabled[(source, connection_id)] = enabled
    def delete_connection(self, source, connection_id): self.deleted.append((source, connection_id))
    def connection_records(self, source): return list(self.connections.get(source, []))


class RouteTests(unittest.TestCase):
    def setUp(self):
        self.original_service, self.original_store = api.mission_control, api.store
        self.fake_service, self.fake_store = FakeService(), FakeStore()
        api.mission_control, api.store = self.fake_service, self.fake_store
        app = FastAPI()
        app.include_router(api.router)
        self.client = TestClient(app)

    def tearDown(self):
        api.mission_control, api.store = self.original_service, self.original_store

    def test_health_connectors_tasks_context_and_status(self):
        self.assertEqual(self.client.get("/health").status_code, 200)
        self.assertEqual(self.client.get("/connectors").json()["connectors"][0]["id"], "linear")
        self.assertEqual(self.client.get("/connections").json()["connections"][0]["connection_id"], "linear-default")
        self.assertEqual(self.client.get("/tasks").json()["tasks"][0]["source"], "linear")
        self.assertEqual(self.client.get("/inbox").json(), {"items": [], "sources": [], "errors": {}, "refreshed_at": "2026-08-23T00:00:00Z"})
        self.assertEqual(self.client.get("/tasks/linear/task-1/context").json()["description"], "Context")
        self.assertEqual(self.client.post("/tasks/linear/task-1/status", json={"status_id": "todo"}).status_code, 200)

    def test_unknown_source_and_invalid_request(self):
        self.assertEqual(self.client.get("/tasks/missing/task-1/context").status_code, 404)
        self.assertEqual(self.client.post("/tasks/linear/task-1/status", json={"status_id": "../bad"}).status_code, 400)
        self.assertEqual(self.client.get("/tasks/linear/../bad/context").status_code, 404)
        self.assertEqual(self.client.post("/tasks/linear/task-1/status", json={}).status_code, 422)

    def test_responses_do_not_echo_config_token(self):
        response = self.client.put("/connectors/linear/config", json={"token": "route-test-token"})
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("route-test-token", response.text)
        self.assertEqual(self.fake_store.saved["linear"]["token"], "route-test-token")

    def test_failed_replacement_does_not_overwrite_existing_credentials(self):
        self.fake_store.saved["linear"] = {"token": "existing-token"}
        self.fake_service.item.fail_health = True
        response = self.client.put("/connectors/linear/config", json={"token": "bad-replacement"})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.fake_store.saved["linear"], {"token": "existing-token"})
        self.assertNotIn("bad-replacement", response.text)

    def test_enable_disable_route_preserves_configuration(self):
        self.fake_store.saved["linear"] = {"token": "existing-token"}
        response = self.client.put("/connectors/linear/enabled", json={"enabled": False})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"ok": True, "configured": True, "enabled": False})
        self.assertEqual(self.fake_store.enabled["linear"], False)
        self.assertEqual(self.fake_store.saved["linear"], {"token": "existing-token"})

    def test_unknown_connector_cannot_be_toggled(self):
        response = self.client.put("/connectors/missing/enabled", json={"enabled": False})
        self.assertEqual(response.status_code, 404)

    def test_multiple_connections_can_be_created_and_managed_independently(self):
        first = self.client.post("/connectors/linear/connections", json={"token": "first-token"})
        second = self.client.post("/connectors/linear/connections", json={"token": "second-token"})
        self.assertEqual(first.json()["connection_id"], "linear-1")
        self.assertEqual(second.json()["connection_id"], "linear-2")
        self.assertNotIn("first-token", first.text)
        self.assertNotIn("second-token", second.text)
        self.assertEqual(len(self.fake_store.connections["linear"]), 2)

        updated = self.client.put("/connectors/linear/connections/linear-2", json={"token": "replacement-token"})
        toggled = self.client.put("/connectors/linear/connections/linear-2/enabled", json={"enabled": False})
        removed = self.client.delete("/connectors/linear/connections/linear-1")
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(toggled.json()["enabled"], False)
        self.assertEqual(removed.status_code, 200)
        self.assertEqual(self.fake_store.enabled[("linear", "linear-2")], False)
        self.assertEqual(self.fake_store.deleted, [("linear", "linear-1")])

    def test_failed_multi_account_replacement_does_not_write_target_connection(self):
        self.fake_service.item.fail_health = True
        response = self.client.put("/connectors/linear/connections/linear-2", json={"token": "bad-replacement"})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.fake_store.updated, [])
        self.assertNotIn("bad-replacement", response.text)

    def test_legacy_delete_requires_connection_id_when_provider_has_multiple_accounts(self):
        self.fake_store.connections["linear"] = [{"id": "linear-1"}, {"id": "linear-2"}]
        response = self.client.delete("/connectors/linear/config")
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.fake_store.deleted, [])

    def test_connection_specific_task_routes_dispatch_to_exact_account(self):
        context = self.client.get("/tasks/linear/linear-work/task-1/context")
        status = self.client.post("/tasks/linear/linear-work/task-1/status", json={"status_id": "todo"})
        self.assertEqual(context.status_code, 200)
        self.assertEqual(status.status_code, 200)
        self.assertIn(("context", "linear", "linear-work", "task-1"), self.fake_service.calls)
        self.assertIn(("status", "linear", "linear-work", "task-1", "todo"), self.fake_service.calls)

    def test_multica_plugin_config_is_tested_saved_and_redacted(self):
        self.fake_service.item.id = "multica"
        body = {"server_url": "https://multica.example", "workspace_id": "workspace-1", "token": "multica-route-token"}
        response = self.client.put("/connectors/multica/config", json=body)
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("multica-route-token", response.text)
        self.assertEqual(self.fake_store.saved["multica"], body)

    def test_multica_cli_connection_can_be_removed_without_deleting_external_credentials(self):
        self.fake_service.item.id = "multica"
        self.fake_service.item.source = "cli"

        response = self.client.delete("/connectors/multica/config")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"ok": True, "configured": False})
        self.assertEqual(self.fake_store.disconnected, ["multica"])
        self.assertEqual(self.fake_store.deleted, [])

    def test_notion_discovery_does_not_echo_token(self):
        self.fake_service.item.id = "notion"
        response = self.client.post("/connectors/notion/discover", json={"token": "route-notion-token"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["data_sources"][0]["id"], "ds-1")
        self.assertNotIn("route-notion-token", response.text)

    def test_buzz_discovery_and_connection_store_only_explicit_selection(self):
        discovered = self.client.get("/connectors/buzz/discover")
        self.assertEqual(discovered.status_code, 200)
        self.assertEqual(discovered.json()["channels"], [{"id": "channel-1", "name": "Product"}])

        response = self.client.post("/connectors/buzz/connections", json={
            "channel_ids": ["channel-1"],
            "event_types": ["mention", "reply"],
        })
        self.assertEqual(response.status_code, 201)
        saved = self.fake_store.connections["buzz"][0]["config"]
        self.assertEqual(saved, {"channel_ids": ["channel-1"], "event_types": ["mention", "reply"]})
        self.assertNotIn("private_key", response.text)

    def test_buzz_connection_rejects_implicit_or_unsupported_ingestion(self):
        for body in (
            {"channel_ids": [], "event_types": ["mention"]},
            {"channel_ids": ["channel-1"], "event_types": []},
            {"channel_ids": ["channel-1"], "event_types": ["activity"]},
        ):
            with self.subTest(body=body):
                self.assertEqual(self.client.post("/connectors/buzz/connections", json=body).status_code, 422)

    def test_buzz_local_archive_and_snooze_routes_are_connection_scoped(self):
        item_id = "a" * 64
        archived = self.client.post(f"/inbox/buzz/buzz-work/{item_id}/archive")
        snoozed = self.client.post(f"/inbox/buzz/buzz-work/{item_id}/snooze", json={"minutes": 60})
        self.assertEqual(archived.json()["state"], "archived")
        self.assertEqual(snoozed.json()["state"], "snoozed")
        self.assertIn(("archive-inbox", "buzz", "buzz-work", item_id), self.fake_service.calls)
        self.assertIn(("snooze-inbox", "buzz", "buzz-work", item_id, 60), self.fake_service.calls)

        invalid = self.client.post("/inbox/buzz/buzz-work/../bad/archive")
        excessive = self.client.post(f"/inbox/buzz/buzz-work/{item_id}/snooze", json={"minutes": 10081})
        self.assertEqual(invalid.status_code, 404)
        self.assertEqual(excessive.status_code, 422)

    def test_buzz_native_read_route_is_connection_scoped(self):
        item_id = "a" * 64
        response = self.client.post(f"/inbox/buzz/buzz-work/{item_id}/read")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["scope"], "buzz-native")
        self.assertIn(("read-inbox", "buzz", "buzz-work", item_id), self.fake_service.calls)

    def test_inbox_context_route_is_connection_scoped(self):
        response = self.client.get("/inbox/linear/linear-work/notification-1/context")
        self.assertEqual(response.status_code, 200)
        self.assertIn(("inbox-context", "linear", "linear-work", "notification-1"), self.fake_service.calls)

    def test_real_hermes_file_loader_shape_imports_package(self):
        module_name = "hermes_dashboard_plugin_mission-control-test"
        path = Path(api.__file__)
        spec = importlib.util.spec_from_file_location(module_name, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = module
        try:
            spec.loader.exec_module(module)
            self.assertIsNotNone(module.router)
            self.assertTrue(module.__spec__.submodule_search_locations)
        finally:
            for name in list(sys.modules):
                if name == module_name or name.startswith(module_name + "."):
                    sys.modules.pop(name, None)


if __name__ == "__main__": unittest.main()
