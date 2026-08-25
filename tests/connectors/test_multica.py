from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from dashboard.api.connectors.multica import MulticaConnector
from dashboard.api.config_store import ConfigStore
from tests.helpers import json_server


ISSUE = {
    "id": "issue-1", "identifier": "MUL-1", "title": "Fix task", "description": "Details",
    "status": "todo", "priority": "high", "due_date": "2026-08-30",
    "updated_at": "2026-08-22T00:00:00Z", "created_at": "2026-08-20T00:00:00Z",
    "project_id": "project-1", "creator_id": "agent-1", "creator_type": "agent",
    "assignee_id": "user-1", "assignee_type": "member", "url": "https://multica.example/issues/issue-1",
}


class MulticaTests(unittest.TestCase):
    def connector(self, endpoint, directory):
        path = Path(directory) / "config.json"
        path.write_text(json.dumps({"server_url": endpoint, "workspace_id": "workspace-1", "token": "test-token"}))
        return MulticaConnector(path)

    def handler(self, call):
        path = urlparse(call["path"]).path
        if path == "/api/me": return 200, {"id": "user-1", "name": "Alex"}
        if path == "/api/projects": return 200, {"projects": [{"id": "project-1", "title": "Project"}]}
        if path.endswith("/members"): return 200, [{"user_id": "user-1", "name": "Alex", "avatar_url": "/uploads/avatar.png"}]
        if path == "/api/agents": return 200, [{"id": "agent-1", "name": "Builder", "avatar_url": "/uploads/agent.png"}]
        if path == "/api/squads": return 200, []
        if path == "/api/issues" and call["method"] == "GET": return 200, {"issues": [ISSUE]}
        if path == "/api/issues/issue-1" and call["method"] == "GET": return 200, ISSUE
        if path == "/api/issues/issue-1/comments": return 200, [{"id": "c", "author_id": "user-1", "content": "Comment", "created_at": "2026-08-22T01:00:00Z"}]
        if path == "/api/issues/issue-1/timeline": return 200, [{"id": "t", "actor_id": "user-1", "type": "status_changed", "details": {"to": "todo"}, "created_at": "2026-08-22T02:00:00Z"}]
        if path == "/api/issues/issue-1" and call["method"] == "PUT": return 200, {**ISSUE, "status": call["body"]["status"]}
        return 404, {}

    def test_list_is_assigned_open_normalized_and_authenticated(self):
        with tempfile.TemporaryDirectory() as tmp, json_server(self.handler) as (endpoint, calls):
            tasks = asyncio.run(self.connector(endpoint, tmp).list_tasks())
            self.assertEqual(tasks[0].source, "multica")
            self.assertEqual(tasks[0].status.id, "todo")
            self.assertIsNotNone(tasks[0].creator)
            self.assertIsNotNone(tasks[0].assignee)
            self.assertEqual(tasks[0].creator.name, "Builder")
            self.assertEqual(str(tasks[0].creator.avatar_url), f"{endpoint}/uploads/agent.png")
            self.assertEqual(tasks[0].assignee.name, "Alex")
            issue_call = next(call for call in calls if urlparse(call["path"]).path == "/api/issues")
            query = parse_qs(urlparse(issue_call["path"]).query)
            self.assertEqual(query["assignee_id"], ["user-1"])
            self.assertEqual(query["open_only"], ["true"])
            self.assertEqual(issue_call["headers"]["Authorization"], "Bearer test-token")

    def test_context_and_native_status_update(self):
        with tempfile.TemporaryDirectory() as tmp, json_server(self.handler) as (endpoint, calls):
            connector = self.connector(endpoint, tmp)
            context = asyncio.run(connector.get_task_context("issue-1"))
            self.assertEqual(context.sections[0].entries[0].text, "Comment")
            task = asyncio.run(connector.update_status("issue-1", "in_progress"))
            self.assertEqual(task.status.id, "in_progress")
            update = next(call for call in calls if call["method"] == "PUT")
            self.assertEqual(update["body"], {"status": "in_progress"})

    def test_plugin_config_overrides_cli_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cli.json"
            path.write_text(json.dumps({"server_url": "https://cli.example", "workspace_id": "cli", "token": "cli-token"}))
            store = ConfigStore(Path(tmp) / "plugin.json")
            connector = MulticaConnector(path, store=store)
            self.assertEqual(connector.config_source(), "cli")
            store.save_connector("multica", {"server_url": "https://plugin.example", "workspace_id": "plugin", "token": "plugin-token"})
            self.assertEqual(connector.config_source(), "plugin")
            self.assertEqual(connector._config()["workspace_id"], "plugin")


if __name__ == "__main__": unittest.main()
