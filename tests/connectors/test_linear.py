from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path

from dashboard.api.config_store import ConfigStore
from dashboard.api.connectors.linear import LinearConnector
from dashboard.api.errors import ProviderError
from tests.helpers import json_server


ISSUE = {
    "id": "issue-1", "identifier": "LIN-1", "title": "Linear task", "description": "Body",
    "url": "https://linear.app/team/issue/LIN-1", "priority": 2, "dueDate": "2026-08-30",
    "createdAt": "2026-08-20T00:00:00Z", "updatedAt": "2026-08-22T00:00:00Z",
    "state": {"id": "state-todo", "name": "Todo", "type": "unstarted"},
    "team": {"id": "team-1", "name": "Team", "states": {"nodes": [{"id": "state-todo", "name": "Todo", "type": "unstarted"}, {"id": "state-done", "name": "Done", "type": "completed"}]}},
    "project": {"id": "project-1", "name": "Project"},
    "creator": {"id": "user-1", "name": "Creator", "avatarUrl": None},
    "assignee": {"id": "me", "name": "Me", "avatarUrl": None},
}


class LinearTests(unittest.TestCase):
    def connector(self, endpoint, tmp):
        store = ConfigStore(Path(tmp) / "config.json")
        store.save_connector("linear", {"token": "linear-test-token"})
        return LinearConnector(store, endpoint=f"{endpoint}/graphql")

    def test_list_header_filter_normalization_and_partial_errors(self):
        def handler(call):
            self.assertEqual(call["headers"]["Authorization"], "linear-test-token")
            query = call["body"]["query"]
            if "assignedIssues" in query:
                done = {**ISSUE, "id": "issue-2", "state": {"id": "state-done", "name": "Done", "type": "completed"}}
                return 200, {"data": {"viewer": {"id": "me", "name": "Me", "assignedIssues": {"nodes": [ISSUE, done]}}}}
            return 200, {"errors": [{"message": "partial"}], "data": {"viewer": {}}}
        with tempfile.TemporaryDirectory() as tmp, json_server(handler) as (endpoint, _calls):
            connector = self.connector(endpoint, tmp)
            tasks = asyncio.run(connector.list_tasks())
            self.assertEqual([task.id for task in tasks], ["issue-1"])
            self.assertEqual(tasks[0].priority.rank, 3)
            self.assertEqual(tasks[0].status_options[-1].id, "state-done")
            self.assertIsNotNone(tasks[0].assignee)
            self.assertEqual(tasks[0].assignee.name, "Me")
            with self.assertRaises(ProviderError):
                asyncio.run(connector.health())

    def test_health_returns_user_and_workspace_identity(self):
        def handler(call):
            self.assertIn("organization", call["body"]["query"])
            return 200, {"data": {"viewer": {"id": "me", "name": "Alex", "organization": {"id": "org-1", "name": "Workspace"}}}}

        with tempfile.TemporaryDirectory() as tmp, json_server(handler) as (endpoint, _calls):
            result = asyncio.run(self.connector(endpoint, tmp).health())
            self.assertEqual(result["identity"], {"id": "me", "name": "Alex"})
            self.assertEqual(result["workspace"], {"id": "org-1", "name": "Workspace"})

    def test_context_and_status_mutation_use_native_ids(self):
        def handler(call):
            query = call["body"]["query"]
            if "IssueContext" in query:
                issue = {**ISSUE, "comments": {"nodes": [{"id": "c", "body": "Comment", "createdAt": "2026-08-22T01:00:00Z", "user": {"id": "u", "name": "Author"}}]}}
                return 200, {"data": {"issue": issue}}
            if "IssueUpdate" in query:
                self.assertEqual(call["body"]["variables"], {"id": "issue-1", "stateId": "state-done"})
                return 200, {"data": {"issueUpdate": {"success": True, "issue": {**ISSUE, "state": {"id": "state-done", "name": "Done", "type": "completed"}}}}}
            return 500, {}
        with tempfile.TemporaryDirectory() as tmp, json_server(handler) as (endpoint, _calls):
            connector = self.connector(endpoint, tmp)
            context = asyncio.run(connector.get_task_context("issue-1"))
            self.assertEqual(context.sections[0].entries[0].text, "Comment")
            updated = asyncio.run(connector.update_status("issue-1", "state-done"))
            self.assertEqual(updated.status.id, "state-done")

    def test_rate_limit_and_server_errors_are_safe(self):
        for status in (429, 503):
            with self.subTest(status=status), tempfile.TemporaryDirectory() as tmp, json_server(lambda _call: (status, {"secret": "must-not-leak"})) as (endpoint, _calls):
                with self.assertRaises(ProviderError) as raised:
                    asyncio.run(self.connector(endpoint, tmp).list_tasks())
                self.assertNotIn("must-not-leak", str(raised.exception))


if __name__ == "__main__": unittest.main()
