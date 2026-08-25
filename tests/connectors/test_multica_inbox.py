from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path
from urllib.parse import urlparse

from dashboard.api.config_store import ConfigStore
from dashboard.api.connectors.multica_inbox import MulticaInboxConnector
from tests.connectors.test_multica import ISSUE
from tests.helpers import json_server


def event(event_id, *, kind, created_at, actor_type="member", actor_id="user-1", read=False, issue_id="issue-1"):
    return {
        "id": event_id,
        "issue_id": issue_id,
        "title": f"{kind} event",
        "body": f"Body {event_id}",
        "type": kind,
        "read": read,
        "archived": False,
        "created_at": created_at,
        "issue_status": "todo",
        "actor_type": actor_type,
        "actor_id": actor_id,
    }


class MulticaInboxTests(unittest.TestCase):
    def connector(self, endpoint, tmp):
        store = ConfigStore(Path(tmp) / "config.json")
        store.save_connector("multica", {"server_url": endpoint, "workspace_id": "workspace-1", "token": "test-token"})
        return MulticaInboxConnector(store)

    def test_normalization_actor_resolution_and_safe_consecutive_dedupe(self):
        rows = [
            event("mention-1", kind="mention", created_at="2026-08-24T06:00:00Z"),
            event("mention-2", kind="mention", created_at="2026-08-24T05:00:00Z"),
            event("status-1", kind="status_changed", created_at="2026-08-24T04:00:00Z", actor_type="agent", actor_id="agent-1"),
            event("status-2", kind="status_changed", created_at="2026-08-24T03:00:00Z", actor_type="agent", actor_id="agent-1"),
            event("comment-1", kind="comment_created", created_at="2026-08-24T02:00:00Z", actor_type="squad", actor_id="squad-1"),
            event("status-3", kind="status_changed", created_at="2026-08-24T01:00:00Z", actor_type="agent", actor_id="agent-1"),
        ]

        def handler(call):
            path = urlparse(call["path"]).path
            self.assertEqual(call["headers"]["Authorization"], "Bearer test-token")
            if path == "/api/inbox": return 200, rows
            if path == "/api/projects": return 200, {"projects": []}
            if path.endswith("/members"): return 200, [{"user_id": "user-1", "name": "Alex", "avatar_url": "/members/alex.png"}]
            if path == "/api/agents": return 200, [{"id": "agent-1", "name": "Builder", "avatar_url": "/agents/builder.png"}]
            if path == "/api/squads": return 200, [{"id": "squad-1", "name": "Ops", "avatar_url": None}]
            return 404, {}

        with tempfile.TemporaryDirectory() as tmp, json_server(handler) as (endpoint, _calls):
            items = asyncio.run(self.connector(endpoint, tmp).list_inbox())

        self.assertEqual([item.id for item in items], ["mention-1", "mention-2", "status-1", "comment-1", "status-3"])
        self.assertEqual([item.kind for item in items], ["mention", "mention", "update", "comment", "update"])
        self.assertEqual(items[2].actor.name, "Builder")
        self.assertEqual(items[3].actor.name, "Ops")
        self.assertTrue(all(item.container.id == "issue-1" for item in items))
        self.assertTrue(all(item.context_capability == "attach" for item in items))

    def test_native_read_archive_and_context_use_exact_connection_paths(self):
        calls = []

        def handler(call):
            calls.append((call["method"], urlparse(call["path"]).path))
            path = urlparse(call["path"]).path
            if path == "/api/inbox": return 200, [event("notification-1", kind="comment_created", created_at="2026-08-24T02:00:00Z")]
            if path == "/api/projects": return 200, {"projects": []}
            if path.endswith("/members"): return 200, [{"user_id": "user-1", "name": "Alex"}]
            if path in {"/api/agents", "/api/squads"}: return 200, []
            if path in {"/api/inbox/notification-1/read", "/api/inbox/notification-1/archive"}: return 200, {"ok": True}
            if path == "/api/issues/issue-1": return 200, ISSUE
            if path == "/api/issues/issue-1/comments": return 200, []
            if path == "/api/issues/issue-1/timeline": return 200, []
            return 404, {}

        with tempfile.TemporaryDirectory() as tmp, json_server(handler) as (endpoint, _recorded):
            connector = self.connector(endpoint, tmp)
            asyncio.run(connector.list_inbox())
            read = asyncio.run(connector.mark_read("notification-1", unread=False))
            archived = asyncio.run(connector.archive("notification-1"))
            context = asyncio.run(self.connector(endpoint, tmp).get_inbox_context("notification-1"))

        self.assertEqual(read["scope"], "multica-native")
        self.assertEqual(archived["scope"], "multica-native")
        self.assertEqual(context.task.id, "issue-1")
        self.assertIn(("POST", "/api/inbox/notification-1/read"), calls)
        self.assertIn(("POST", "/api/inbox/notification-1/archive"), calls)


if __name__ == "__main__":
    unittest.main()