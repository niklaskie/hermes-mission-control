from __future__ import annotations

import unittest
from datetime import datetime, timezone

from pydantic import ValidationError

from dashboard.api.models import EntityRef, NormalizedInboxItem, NormalizedTask, PersonRef, TaskStatus


class ModelTests(unittest.TestCase):
    def valid(self, **changes):
        data = {
            "source": "linear",
            "id": "task-1",
            "url": "https://example.test/task/1",
            "workspace": EntityRef(id="w", name="Workspace"),
            "container": EntityRef(id="c", name="Team"),
            "title": "Task",
            "status": TaskStatus(id="state-1", label="Todo", category="unstarted"),
            "status_options": [TaskStatus(id="state-1", label="Todo", category="unstarted")],
            "updated_at": datetime.now(timezone.utc),
        }
        data.update(changes)
        return NormalizedTask(**data)

    def test_rejects_invalid_ids_urls_titles_and_sources(self):
        for changes in ({"id": "../bad"}, {"url": "http://example.test"}, {"title": "  "}, {"source": "other"}):
            with self.subTest(changes=changes), self.assertRaises(ValidationError):
                self.valid(**changes)

    def test_status_options_preserve_provider_native_ids(self):
        task = self.valid(status_options=[TaskStatus(id="native:state", label="Doing", category="started")])
        self.assertEqual(task.model_dump()["status_options"][0]["id"], "native:state")

    def test_connection_identity_is_validated_and_serialized(self):
        task = self.valid(connection_id="linear-work", connection_name="Work account")
        self.assertEqual(task.model_dump()["connection_id"], "linear-work")
        self.assertEqual(task.model_dump()["connection_name"], "Work account")
        with self.assertRaises(ValidationError):
            self.valid(connection_id="../bad")

    def test_loopback_http_is_allowed_for_local_connectors(self):
        task = self.valid(url="http://localhost:8080/issues/task-1")
        self.assertEqual(str(task.url), "http://localhost:8080/issues/task-1")

    def test_unknown_provider_payload_is_forbidden(self):
        with self.assertRaises(ValidationError):
            self.valid(raw_provider_payload={"secret": "no"})

    def test_normalized_inbox_item_is_separate_from_task_contract(self):
        item = NormalizedInboxItem(
            source="buzz",
            connection_id="buzz-work",
            id="notification-1",
            kind="mention",
            title="Alex was mentioned",
            preview="Can you review this?",
            actor=PersonRef(id="user-1", name="Teammate"),
            container=EntityRef(id="channel-1", name="Product"),
            created_at="2026-08-23T00:00:00Z",
            unread=True,
            source_url="https://example.test/inbox/notification-1",
            context_capability="attach",
        )

        payload = item.model_dump(mode="json")
        self.assertEqual(payload["kind"], "mention")
        self.assertEqual(payload["actor"]["name"], "Teammate")
        self.assertNotIn("status", payload)
        self.assertNotIn("assignee", payload)

    def test_buzz_message_deep_links_are_allowed_but_other_custom_schemes_are_rejected(self):
        base = {
            "source": "buzz",
            "id": "a" * 64,
            "kind": "mention",
            "title": "Mention",
            "created_at": "2026-08-23T00:00:00Z",
            "unread": False,
            "context_capability": "none",
        }
        item = NormalizedInboxItem(**{
            **base,
            "source_url": "buzz://message?channel=channel-1&id=" + "a" * 64,
        })
        self.assertTrue(str(item.source_url).startswith("buzz://message?"))
        with self.assertRaises(ValidationError):
            NormalizedInboxItem(**{**base, "source_url": "file:///tmp/private"})

    def test_inbox_item_rejects_unsafe_ids_urls_and_unknown_fields(self):
        base = {
            "source": "buzz",
            "id": "notification-1",
            "kind": "notification",
            "title": "Update",
            "created_at": "2026-08-23T00:00:00Z",
            "unread": False,
            "source_url": "https://example.test/inbox/notification-1",
            "context_capability": "none",
        }
        for changes in (
            {"id": "../bad"},
            {"connection_id": "../bad"},
            {"source_url": "http://example.test/inbox/1"},
            {"title": "  "},
            {"token": "must-not-be-accepted"},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValidationError):
                NormalizedInboxItem(**{**base, **changes})


if __name__ == "__main__":
    unittest.main()
