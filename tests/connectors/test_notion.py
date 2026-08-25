from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path

from dashboard.api.config_store import ConfigStore
from dashboard.api.connectors.notion import NotionConnector
from dashboard.api.errors import ConfigError, ProviderError
from tests.helpers import json_server


SCHEMA = {
    "id": "ds-1", "title": [{"plain_text": "Tasks"}],
    "properties": {
        "Name": {"id": "title", "type": "title", "title": {}},
        "Status": {"id": "status", "type": "status", "status": {"options": [{"id": "todo", "name": "Todo"}, {"id": "doing", "name": "In Bearbeitung"}, {"id": "done", "name": "Done"}], "groups": [{"name": "In progress", "option_ids": ["doing"]}, {"name": "Complete", "option_ids": ["done"]}]}},
        "Owner": {"id": "owner", "type": "people", "people": {}},
        "Priority": {"id": "priority", "type": "select", "select": {"options": [{"name": "High"}, {"name": "Low"}]}},
        "Due": {"id": "due", "type": "date", "date": {}},
    },
}
PAGE = {
    "id": "page-1", "url": "https://www.notion.so/page-1", "created_time": "2026-08-20T00:00:00Z", "last_edited_time": "2026-08-22T00:00:00Z",
    "created_by": {"id": "creator", "name": "Creator"},
    "properties": {
        "Name": {"title": [{"plain_text": "Notion task"}]},
        "Status": {"status": {"name": "Todo"}},
        "Owner": {"people": [{"id": "me", "name": "Me"}]},
        "Priority": {"select": {"name": "High"}},
        "Due": {"date": {"start": "2026-08-30"}},
    },
}
MAPPING = {"title": "title", "status": "status", "assignee": "owner", "priority": "priority", "due_at": "due", "closed_values": ["Done"]}


class NotionTests(unittest.TestCase):
    def connector(self, endpoint, tmp):
        store = ConfigStore(Path(tmp) / "config.json")
        store.save_connector("notion", {"token": "notion-test-token", "data_source_id": "ds-1", "mapping": MAPPING})
        return NotionConnector(store, endpoint=endpoint)

    def handler(self, call):
        self.assertEqual(call["headers"]["Authorization"], "Bearer notion-test-token")
        self.assertEqual(call["headers"]["Notion-Version"], "2026-03-11")
        if call["path"] == "/v1/users/me": return 200, {"id": "me", "name": "Me", "type": "person"}
        if call["path"] == "/v1/data_sources/ds-1": return 200, SCHEMA
        if call["path"] == "/v1/search":
            self.assertEqual(call["body"]["filter"], {"property": "object", "value": "data_source"})
            people = {"id": "people", "title": [{"plain_text": "People"}], "properties": {"Name": {"type": "title", "title": {}}, "Membership Type": {"type": "select", "select": {"options": []}}, "Person": {"type": "people", "people": {}}}}
            return 200, {"results": [{"id": "ds-1", "title": [{"plain_text": "Tasks"}], "url": "https://www.notion.so/ds-1", "properties": SCHEMA["properties"]}, people], "has_more": False}
        if call["path"] == "/v1/data_sources/ds-1/query":
            self.assertEqual(call["body"]["filter"], {"property": "owner", "people": {"contains": "me"}})
            done = {**PAGE, "id": "page-2", "properties": {**PAGE["properties"], "Status": {"status": {"name": "Done"}}}}
            return 200, {"results": [PAGE, done], "has_more": False}
        if call["path"] == "/v1/pages/page-1" and call["method"] == "GET": return 200, PAGE
        if call["path"] == "/v1/blocks/page-1/children?page_size=100": return 200, {"results": [{"type": "paragraph", "paragraph": {"rich_text": [{"plain_text": "Page body"}]}, "has_children": True}], "has_more": False}
        if call["path"] == "/v1/pages/page-1" and call["method"] == "PATCH": return 200, {**PAGE, "properties": {**PAGE["properties"], "Status": {"status": {"name": call["body"]["properties"]["status"]["status"]["name"]}}}}
        return 404, {}

    def test_inspect_validates_types_and_redacts_token(self):
        with tempfile.TemporaryDirectory() as tmp, json_server(self.handler) as (endpoint, _calls):
            result = asyncio.run(self.connector(endpoint, tmp).inspect_data_source("notion-test-token", "ds-1"))
            self.assertNotIn("token", str(result).lower())
            self.assertEqual(result["suggested_mapping"]["title"], "title")
            self.assertEqual(result["suggested_mapping"]["priority"], "priority")
            self.assertEqual(result["suggested_mapping"]["closed_values"], ["Done"])
            with self.assertRaises(ConfigError):
                NotionConnector.validate_mapping(result["properties"], {**MAPPING, "title": "Priority"})

    def test_inspect_does_not_guess_task_fields_from_people_directory(self):
        people_schema = {
            "id": "people-ds",
            "title": [{"plain_text": "People"}],
            "properties": {
                "Name": {"id": "name", "type": "title", "title": {}},
                "Membership Type": {"id": "membership", "type": "select", "select": {"options": [{"name": "Employee"}]}},
                "Person": {"id": "person", "type": "people", "people": {}},
            },
        }
        def handler(call):
            if call["path"] == "/v1/users/me": return 200, {"id": "me", "name": "Me", "type": "person"}
            if call["path"] == "/v1/data_sources/people-ds": return 200, people_schema
            return 404, {}
        with tempfile.TemporaryDirectory() as tmp, json_server(handler) as (endpoint, _calls):
            result = asyncio.run(self.connector(endpoint, tmp).inspect_data_source("notion-test-token", "people-ds"))
            self.assertFalse(result["task_like"])
            self.assertEqual(result["suggested_mapping"], {"title": "name", "assignee": "person", "closed_values": []})

    def test_discover_lists_visible_data_sources_without_echoing_token(self):
        with tempfile.TemporaryDirectory() as tmp, json_server(self.handler) as (endpoint, _calls):
            result = asyncio.run(self.connector(endpoint, tmp).discover_data_sources("notion-test-token"))
            self.assertEqual(result["data_sources"], [{"id": "ds-1", "name": "Tasks", "url": "https://www.notion.so/ds-1", "suggested_mapping": MAPPING}])
            self.assertEqual(result["ignored_non_task_sources"], 1)
            self.assertNotIn("notion-test-token", str(result))

    def test_discovery_retrieves_schema_for_abridged_search_results(self):
        def handler(call):
            if call["path"] == "/v1/users/me": return 200, {"id": "me", "name": "Me"}
            if call["path"] == "/v1/search": return 200, {"results": [{"id": "ds-1", "title": [{"plain_text": "Tasks"}]}], "has_more": False}
            if call["path"] == "/v1/data_sources/ds-1": return 200, SCHEMA
            return 404, {}
        with tempfile.TemporaryDirectory() as tmp, json_server(handler) as (endpoint, calls):
            result = asyncio.run(self.connector(endpoint, tmp).discover_data_sources("notion-test-token"))
            self.assertEqual([item["id"] for item in result["data_sources"]], ["ds-1"])
            self.assertTrue(any(call["path"] == "/v1/data_sources/ds-1" for call in calls))

    def test_list_filters_closed_and_handles_optional_properties(self):
        with tempfile.TemporaryDirectory() as tmp, json_server(self.handler) as (endpoint, _calls):
            tasks = asyncio.run(self.connector(endpoint, tmp).list_tasks())
            self.assertEqual([task.id for task in tasks], ["page-1"])
            self.assertEqual(tasks[0].title, "Notion task")
            self.assertEqual(tasks[0].priority.label, "High")
            self.assertIsNotNone(tasks[0].creator)
            self.assertIsNotNone(tasks[0].assignee)
            self.assertEqual(tasks[0].creator.name, "Creator")
            self.assertEqual(tasks[0].assignee.name, "Me")

    def test_context_marks_children_truncated_and_status_payload(self):
        with tempfile.TemporaryDirectory() as tmp, json_server(self.handler) as (endpoint, calls):
            connector = self.connector(endpoint, tmp)
            context = asyncio.run(connector.get_task_context("page-1"))
            self.assertTrue(context.truncated)
            self.assertIn("Page body", context.description)
            updated = asyncio.run(connector.update_status("page-1", "Done"))
            self.assertEqual(updated.status.id, "Done")
            patch = next(call for call in calls if call["method"] == "PATCH")
            self.assertEqual(patch["body"], {"properties": {"status": {"status": {"name": "Done"}}}})

    def test_select_status_uses_select_payload(self):
        schema = {**SCHEMA, "properties": {**SCHEMA["properties"], "Status": {"id": "status", "type": "select", "select": {"options": [{"name": "Todo"}, {"name": "Done"}]}}}}
        page = {**PAGE, "properties": {**PAGE["properties"], "Status": {"select": {"name": "Todo"}}}}
        captured = {}
        def handler(call):
            if call["path"] == "/v1/data_sources/ds-1": return 200, schema
            if call["method"] == "PATCH": captured.update(call["body"]); return 200, {**page, "properties": {**page["properties"], "Status": {"select": {"name": "Done"}}}}
            return 200, {}
        with tempfile.TemporaryDirectory() as tmp, json_server(handler) as (endpoint, _calls):
            asyncio.run(self.connector(endpoint, tmp).update_status("page-1", "Done"))
            self.assertEqual(captured, {"properties": {"status": {"select": {"name": "Done"}}}})

    def test_legacy_name_mapping_remains_supported(self):
        legacy = {"title": "Name", "status": "Status", "assignee": "Owner", "priority": "Priority", "due_at": "Due", "closed_values": ["Done"]}
        NotionConnector.validate_mapping(NotionConnector._properties(SCHEMA), legacy)
        with tempfile.TemporaryDirectory() as tmp:
            connector = self.connector("https://notion.example", tmp)
            task = connector._normalize(PAGE, {"token": "x", "data_source_id": "ds-1", "mapping": legacy}, SCHEMA)
            self.assertEqual(task.title, "Notion task")

    def test_task_source_does_not_require_due_date(self):
        schema = {**SCHEMA, "properties": {key: value for key, value in SCHEMA["properties"].items() if key != "Due"}}
        properties = NotionConnector._properties(schema)
        suggested, _matches = NotionConnector._suggest_mapping(properties)
        self.assertTrue(NotionConnector._looks_like_task_data_source(properties))
        self.assertNotIn("due_at", suggested)

    def test_status_groups_normalize_in_progress_category(self):
        page = {**PAGE, "properties": {**PAGE["properties"], "Status": {"status": {"name": "In Bearbeitung"}}}}
        with tempfile.TemporaryDirectory() as tmp:
            task = self.connector("https://notion.example", tmp)._normalize(page, {"token": "x", "data_source_id": "ds-1", "mapping": MAPPING}, SCHEMA)
            self.assertEqual(task.status.category, "started")
            self.assertEqual(next(item for item in task.status_options if item.id == "In Bearbeitung").category, "started")

    def test_user_catalog_resolves_partial_created_by(self):
        def handler(call):
            if call["path"] == "/v1/users?page_size=100":
                return 200, {"results": [{"id": "creator", "name": "Resolved creator", "type": "person"}]}
            return 404, {}
        with tempfile.TemporaryDirectory() as tmp, json_server(handler) as (endpoint, _calls):
            connector = self.connector(endpoint, tmp)
            users = asyncio.run(connector._users(connector._client(connector._config())))
            page = {**PAGE, "created_by": {"id": "creator", "object": "user"}}
            task = connector._normalize(page, connector._config(), SCHEMA, users)
            self.assertIsNotNone(task.creator)
            self.assertEqual(task.creator.name, "Resolved creator")

    def test_internal_integration_filters_by_owner_user(self):
        captured = {}
        def handler(call):
            if call["path"] == "/v1/users/me":
                return 200, {"id": "bot-1", "type": "bot", "bot": {"owner": {"type": "user", "user": {"id": "owner-1", "name": "Owner", "type": "person"}}}}
            if call["path"] == "/v1/data_sources/ds-1": return 200, SCHEMA
            if call["path"] == "/v1/data_sources/ds-1/query":
                captured.update(call["body"])
                return 200, {"results": [], "has_more": False}
            return 404, {}
        with tempfile.TemporaryDirectory() as tmp, json_server(handler) as (endpoint, _calls):
            asyncio.run(self.connector(endpoint, tmp).list_tasks())
            self.assertEqual(captured["filter"], {"property": "owner", "people": {"contains": "owner-1"}})

    def test_missing_data_source_mentions_sharing(self):
        def handler(call):
            if call["path"] == "/v1/users/me":
                return 200, {"id": "me", "name": "Me", "type": "person"}
            return 404, {}
        with tempfile.TemporaryDirectory() as tmp, json_server(handler) as (endpoint, _calls):
            with self.assertRaises(ProviderError) as raised:
                asyncio.run(self.connector(endpoint, tmp).inspect_data_source("notion-test-token", "ds-1"))
            self.assertIn("shared", str(raised.exception))


if __name__ == "__main__": unittest.main()
