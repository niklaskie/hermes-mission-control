"""Linear notification connector.

Provider behavior is implemented in the D1 stop-gate.  The D0 registration
keeps Inbox bindings on the same scoped connection record as Linear Issues.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from .base import InboxConnector
from .linear import LinearConnector
from ..errors import ProviderError
from ..models import EntityRef, NormalizedInboxItem, PersonRef

LIST_NOTIFICATIONS = """
query MissionControlLinearNotifications($first: Int!, $after: String) {
  notifications(first: $first, after: $after) {
    nodes {
      __typename id type title subtitle createdAt readAt archivedAt snoozedUntilAt url inboxUrl
      actor { id name avatarUrl }
      ... on IssueNotification { issue { id identifier title url } }
    }
    pageInfo { hasNextPage endCursor }
  }
}
"""
READ_NOTIFICATION = """
mutation MissionControlNotificationRead($id: String!, $readAt: DateTime!) {
  notificationUpdate(id: $id, input: { readAt: $readAt }) {
    success notification { id readAt }
  }
}
"""
ARCHIVE_NOTIFICATION = """
mutation MissionControlNotificationArchive($id: String!) {
  notificationArchive(id: $id) { success }
}
"""


class LinearInboxConnector(InboxConnector):
    id = "linear"
    name = "Linear"
    supports_context = True
    supports_mark_read = True
    supports_archive = True
    read_scope = "native"
    archive_scope = "native"

    def __init__(self, store, *, endpoint: str | None = None):
        self.store = store
        self.tasks = LinearConnector(store, **({"endpoint": endpoint} if endpoint else {}))
        self._notifications: dict[str, dict[str, Any]] = {}

    def is_configured(self) -> bool:
        return self.tasks.is_configured()

    async def health(self, config_override: dict[str, Any] | None = None) -> dict[str, Any]:
        return await self.tasks.health(config_override)

    async def list_inbox(self, limit: int = 100) -> list[NormalizedInboxItem]:
        target = min(max(limit, 1), 100)
        after = None
        rows: dict[str, dict[str, Any]] = {}
        while len(rows) < target:
            data = await self.tasks._graphql(LIST_NOTIFICATIONS, {"first": min(50, target - len(rows)), "after": after})
            connection = data.get("notifications") or {}
            for row in connection.get("nodes") or []:
                if isinstance(row, dict) and row.get("id") and not row.get("archivedAt"):
                    rows.setdefault(str(row["id"]), row)
            page_info = connection.get("pageInfo") or {}
            next_cursor = page_info.get("endCursor")
            if not page_info.get("hasNextPage") or not next_cursor or next_cursor == after:
                break
            after = str(next_cursor)
        self._notifications.update(rows)
        items = [self._normalize(row) for row in rows.values()]
        return sorted(items, key=lambda item: item.created_at, reverse=True)[:target]

    @staticmethod
    def _kind(event_type: Any) -> str:
        value = str(event_type or "").lower()
        if "mention" in value:
            return "mention"
        if "comment" in value:
            return "comment"
        if any(token in value for token in ("assign", "duedate", "status", "priority", "updated")):
            return "update"
        return "notification"

    def _normalize(self, row: dict[str, Any]) -> NormalizedInboxItem:
        actor = row.get("actor") if isinstance(row.get("actor"), dict) else None
        issue = row.get("issue") if isinstance(row.get("issue"), dict) else None
        source_url = row.get("inboxUrl") or row.get("url") or (issue or {}).get("url")
        return NormalizedInboxItem(
            source="linear",
            id=str(row.get("id") or ""),
            kind=self._kind(row.get("type")),
            title=str(row.get("title") or "Linear notification"),
            preview=str(row.get("subtitle") or "")[:2000] or None,
            actor=PersonRef(id=str(actor.get("id")), name=str(actor.get("name") or "Linear user"), avatar_url=actor.get("avatarUrl")) if actor and actor.get("id") else None,
            container=EntityRef(id=str(issue.get("id")), name=str(issue.get("identifier") or issue.get("title") or "Linear issue")) if issue and issue.get("id") else None,
            created_at=str(row.get("createdAt") or ""),
            unread=not bool(row.get("readAt")),
            source_url=str(source_url or ""),
            context_capability="attach",
        )

    async def mark_read(self, item_id: str, *, unread: bool) -> dict[str, Any]:
        if unread:
            raise ValueError("Linear unread restoration is not exposed by Mission Control")
        read_at = datetime.now(timezone.utc).isoformat()
        data = await self.tasks._graphql(READ_NOTIFICATION, {"id": item_id, "readAt": read_at})
        result = data.get("notificationUpdate") or {}
        if not result.get("success"):
            raise ProviderError("Linear notification read update failed")
        return {"ok": True, "scope": "linear-native", "state": "read", "id": item_id}

    async def archive(self, item_id: str) -> dict[str, Any]:
        data = await self.tasks._graphql(ARCHIVE_NOTIFICATION, {"id": item_id})
        result = data.get("notificationArchive") or {}
        if not result.get("success"):
            raise ProviderError("Linear notification archive failed")
        return {"ok": True, "scope": "linear-native", "state": "archived", "id": item_id}

    async def get_inbox_context(self, item_id: str) -> Any:
        row = self._notifications.get(item_id)
        if row is None:
            await self.list_inbox(limit=100)
            row = self._notifications.get(item_id)
        issue = row.get("issue") if isinstance(row, dict) and isinstance(row.get("issue"), dict) else None
        if issue and issue.get("id"):
            return await self.tasks.get_task_context(str(issue["id"]))
        if not row:
            raise ProviderError("Linear notification was not found", status_code=404)
        return {
            "source": "linear",
            "id": item_id,
            "title": str(row.get("title") or "Linear notification")[:1000],
            "preview": str(row.get("subtitle") or "")[:2000] or None,
            "source_url": str(row.get("inboxUrl") or row.get("url") or ""),
        }