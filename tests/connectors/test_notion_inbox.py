from __future__ import annotations

import asyncio
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from dashboard.api.config_store import ConfigStore
from dashboard.api.connectors.notion_inbox import NotionInboxConnector
from tests.helpers import json_server


SCHEMA = {
    "id": "data-source-1",
    "title": [{"plain_text": "Tasks"}],
    "properties": {
        "Name": {"id": "title-id", "type": "title", "title": {}},
        "Status": {"id": "status-id", "type": "status", "status": {"options": [{"id": "todo", "name": "Todo"}, {"id": "done", "name": "Done"}], "groups": [{"name": "Complete", "option_ids": ["done"]}]}},
        "Owner": {"id": "owner-id", "type": "people", "people": {}},
    },
}
MAPPING = {"title": "title-id", "status": "status-id", "assignee": "owner-id", "priority": "", "due_at": "", "closed_values": ["Done"]}


def page(page_id="page-1", *, edited="2026-08-24T00:00:00Z", status="Todo"):
    return {
        "id": page_id,
        "url": f"https://www.notion.so/{page_id}",
        "created_time": "2026-08-20T00:00:00Z",
        "last_edited_time": edited,
        "created_by": {"id": "creator-1"},
        "properties": {
            "Name": {"id": "title-id", "type": "title", "title": [{"plain_text": f"Task {page_id}"}]},
            "Status": {"id": "status-id", "type": "status", "status": {"name": status}},
            "Owner": {"id": "owner-id", "type": "people", "people": [{"id": "owner-1", "name": "Alex"}]},
        },
    }


class NotionInboxTests(unittest.TestCase):
    def connector(self, endpoint, tmp, *, clock=None):
        store = ConfigStore(Path(tmp) / "config.json")
        store.save_connector("notion", {"token": "notion-test-token", "data_source_id": "data-source-1", "mapping": MAPPING})
        return NotionInboxConnector(store, endpoint=endpoint, state_path=Path(tmp) / "notion-state.json", clock=clock, min_poll_seconds=0)

    def test_first_run_seeds_silently_then_emits_stable_comment_property_and_content_activity(self):
        old_comment = {"id": "comment-old", "created_time": "2026-08-23T01:05:00Z", "created_by": {"id": "user-1"}, "rich_text": [{"plain_text": "Existing"}], "resolved": False}
        state = {"edited": "2026-08-24T00:00:00Z", "status": "Todo", "content": "Initial", "comments": [old_comment]}

        def handler(call):
            parsed = urlparse(call["path"]); path = parsed.path
            self.assertNotEqual(path, "/v1/search")
            if path == "/v1/users/me": return 200, {"id": "bot", "type": "bot", "name": "Mission", "bot": {"owner": {"type": "user", "user": {"id": "owner-1", "name": "Alex"}}}}
            if path == "/v1/data_sources/data-source-1": return 200, SCHEMA
            if path == "/v1/data_sources/data-source-1/query": return 200, {"results": [page(edited=state["edited"], status=state["status"])], "has_more": False}
            if path == "/v1/comments": return 200, {"results": list(state["comments"]), "has_more": False}
            if path == "/v1/blocks/page-1/children": return 200, {"results": [{"type": "paragraph", "paragraph": {"rich_text": [{"plain_text": state["content"]}]}}], "has_more": False}
            if path == "/v1/users": return 403, {}
            if path == "/v1/users/user-1": return 200, {"id": "user-1", "name": "Commenter", "avatar_url": None}
            return 404, {}

        with tempfile.TemporaryDirectory() as tmp, json_server(handler) as (endpoint, _calls):
            connector = self.connector(endpoint, tmp)
            self.assertEqual(asyncio.run(connector.list_inbox()), [])
            state.update({
                "edited": "2026-08-24T01:00:00Z",
                "status": "Doing",
                "content": "Changed",
                "comments": [old_comment, {"id": "comment-1", "created_time": "2026-08-24T01:05:00Z", "created_by": {"id": "user-1"}, "rich_text": [{"plain_text": "Please review"}], "resolved": False}],
            })
            items = asyncio.run(connector.list_inbox())
            restarted = self.connector(endpoint, tmp)
            repeated = asyncio.run(restarted.list_inbox())

        self.assertEqual({item.kind for item in items}, {"comment", "update"})
        comment = next(item for item in items if item.kind == "comment")
        self.assertEqual(comment.id, "comment-1")
        self.assertNotIn("comment-old", {item.id for item in items})
        self.assertEqual(comment.actor.name, "Commenter")
        activity_ids = {item.id for item in items if item.kind == "update"}
        self.assertTrue(activity_ids)
        self.assertEqual({item.id for item in repeated}, {item.id for item in items})

    def test_round_robin_is_bounded_restart_safe_and_local_actions_are_pruned(self):
        pages = [page(f"page-{index:02d}") for index in range(30)]
        calls = []

        def handler(call):
            parsed = urlparse(call["path"]); path = parsed.path; calls.append(path)
            if path == "/v1/users/me": return 200, {"id": "owner-1", "type": "person", "name": "Alex"}
            if path == "/v1/data_sources/data-source-1": return 200, SCHEMA
            if path == "/v1/data_sources/data-source-1/query": return 200, {"results": pages, "has_more": False}
            if path == "/v1/comments": return 200, {"results": [], "has_more": False}
            if path.startswith("/v1/blocks/"): return 200, {"results": [], "has_more": False}
            return 404, {}

        with tempfile.TemporaryDirectory() as tmp, json_server(handler) as (endpoint, _recorded):
            connector = self.connector(endpoint, tmp)
            asyncio.run(connector.list_inbox())
            first_comment_calls = calls.count("/v1/comments")
            restarted = self.connector(endpoint, tmp)
            asyncio.run(restarted.list_inbox())
            second_comment_calls = calls.count("/v1/comments") - first_comment_calls
            restarted.mark_read_local("synthetic-1")
            restarted.archive_local("synthetic-2")
            stored = restarted._load_state()

        self.assertEqual(first_comment_calls, 25)
        self.assertEqual(second_comment_calls, 5)
        self.assertEqual(stored["version"], 1)
        self.assertEqual(stored["round_robin"], 0)
        self.assertIn("synthetic-1", stored["local_read"])
        self.assertIn("synthetic-2", stored["local_archived"])

    def test_five_minute_poll_floor_and_departed_page_and_old_local_state_pruning(self):
        now = [1_800_000_000.0]
        pages = [page("page-1")]
        query_calls = []

        def handler(call):
            path = urlparse(call["path"]).path
            if path == "/v1/users/me": return 200, {"id": "owner-1", "type": "person", "name": "Alex"}
            if path == "/v1/data_sources/data-source-1": return 200, SCHEMA
            if path == "/v1/data_sources/data-source-1/query":
                query_calls.append(path)
                return 200, {"results": list(pages), "has_more": False}
            if path == "/v1/comments": return 200, {"results": [], "has_more": False}
            if path.startswith("/v1/blocks/"): return 200, {"results": [], "has_more": False}
            return 404, {}

        with tempfile.TemporaryDirectory() as tmp, json_server(handler) as (endpoint, _calls):
            store = ConfigStore(Path(tmp) / "config.json")
            store.save_connector("notion", {"token": "notion-test-token", "data_source_id": "data-source-1", "mapping": MAPPING})
            connector = NotionInboxConnector(store, endpoint=endpoint, state_path=Path(tmp) / "state.json", clock=lambda: now[0])
            asyncio.run(connector.list_inbox())
            connector.mark_read_local("old-read")
            state = connector._load_state()
            state["local_read"]["old-read"] = "2020-01-01T00:00:00+00:00"
            connector._save_state(state)
            now[0] += 299
            asyncio.run(connector.list_inbox())
            pages.clear()
            now[0] += 1
            asyncio.run(connector.list_inbox())
            pruned = connector._load_state()

        self.assertEqual(len(query_calls), 2)
        self.assertEqual(pruned["snapshots"], {})
        self.assertNotIn("old-read", pruned["local_read"])


if __name__ == "__main__":
    unittest.main()