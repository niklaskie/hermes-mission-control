from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path

from dashboard.api.config_store import ConfigStore
from dashboard.api.connectors.linear_inbox import LinearInboxConnector
from tests.helpers import json_server


def notification(notification_id: str, *, created_at: str, event_type: str = "issueAssignedToYou", actor=None, issue=True):
    row = {
        "__typename": "IssueNotification",
        "id": notification_id,
        "type": event_type,
        "title": "Assigned issue",
        "subtitle": "Project · Team",
        "createdAt": created_at,
        "readAt": None,
        "archivedAt": None,
        "snoozedUntilAt": None,
        "url": "https://linear.app/acme/issue/LIN-1",
        "inboxUrl": "https://linear.app/acme/inbox/notification/" + notification_id,
        "actor": actor,
    }
    if issue:
        row["issue"] = {"id": "issue-1", "identifier": "LIN-1", "title": "Issue", "url": row["url"]}
    return row


class LinearInboxTests(unittest.TestCase):
    def connector(self, endpoint, tmp):
        store = ConfigStore(Path(tmp) / "config.json")
        store.save_connector("linear", {"token": "linear-test-token"})
        return LinearInboxConnector(store, endpoint=f"{endpoint}/graphql")

    def test_bounded_pagination_normalization_actor_absence_and_dedupe(self):
        first = notification("notification-1", created_at="2026-08-24T03:00:00Z")
        second = notification("notification-2", created_at="2026-08-24T02:00:00Z", event_type="issueDueDateChanged", actor={"id": "user-1", "name": "Teammate", "avatarUrl": None})

        def handler(call):
            variables = call["body"]["variables"]
            if variables.get("after") is None:
                return 200, {"data": {"notifications": {"nodes": [second, first], "pageInfo": {"hasNextPage": True, "endCursor": "cursor-1"}}}}
            self.assertEqual(variables["after"], "cursor-1")
            duplicate = {**first, "title": "Duplicate must be ignored"}
            return 200, {"data": {"notifications": {"nodes": [duplicate], "pageInfo": {"hasNextPage": False, "endCursor": None}}}}

        with tempfile.TemporaryDirectory() as tmp, json_server(handler) as (endpoint, calls):
            items = asyncio.run(self.connector(endpoint, tmp).list_inbox(limit=3))

        self.assertEqual([item.id for item in items], ["notification-1", "notification-2"])
        self.assertEqual(items[0].kind, "update")
        self.assertIsNone(items[0].actor)
        self.assertEqual(items[1].actor.name, "Teammate")
        self.assertTrue(items[0].unread)
        self.assertEqual(items[0].container.id, "issue-1")
        self.assertEqual(len(calls), 2)

    def test_native_read_archive_and_issue_context_use_exact_notification_and_entity_ids(self):
        row = notification("notification-1", created_at="2026-08-24T03:00:00Z")

        def handler(call):
            query = call["body"]["query"]
            variables = call["body"]["variables"]
            if "MissionControlLinearNotifications" in query:
                return 200, {"data": {"notifications": {"nodes": [row], "pageInfo": {"hasNextPage": False, "endCursor": None}}}}
            if "MissionControlNotificationRead" in query:
                self.assertEqual(variables["id"], "notification-1")
                self.assertIn("readAt", variables)
                return 200, {"data": {"notificationUpdate": {"success": True, "notification": {"id": "notification-1", "readAt": variables["readAt"]}}}}
            if "MissionControlNotificationArchive" in query:
                self.assertEqual(variables, {"id": "notification-1"})
                return 200, {"data": {"notificationArchive": {"success": True}}}
            if "MissionControlIssueContext" in query:
                issue = {
                    "id": "issue-1", "identifier": "LIN-1", "title": "Issue", "description": "Context",
                    "url": "https://linear.app/acme/issue/LIN-1", "priority": 0, "createdAt": "2026-08-20T00:00:00Z", "updatedAt": "2026-08-24T00:00:00Z",
                    "state": {"id": "todo", "name": "Todo", "type": "unstarted"},
                    "team": {"id": "team-1", "name": "Team", "states": {"nodes": []}}, "project": None,
                    "creator": None, "assignee": None, "comments": {"nodes": []},
                }
                self.assertEqual(variables, {"id": "issue-1"})
                return 200, {"data": {"issue": issue}}
            return 500, {}

        with tempfile.TemporaryDirectory() as tmp, json_server(handler) as (endpoint, _calls):
            connector = self.connector(endpoint, tmp)
            asyncio.run(connector.list_inbox())
            read = asyncio.run(connector.mark_read("notification-1", unread=False))
            archived = asyncio.run(connector.archive("notification-1"))
            context = asyncio.run(self.connector(endpoint, tmp).get_inbox_context("notification-1"))

        self.assertEqual(read["scope"], "linear-native")
        self.assertEqual(archived["scope"], "linear-native")
        self.assertEqual(context.task.id, "issue-1")


if __name__ == "__main__":
    unittest.main()