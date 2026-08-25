"""Multica notification connector registered against Issues connections."""

from __future__ import annotations

import asyncio
import urllib.parse
from typing import Any

from .base import InboxConnector
from .multica import MulticaConnector
from ..errors import ProviderError
from ..models import EntityRef, NormalizedInboxItem, PersonRef


class MulticaInboxConnector(InboxConnector):
    id = "multica"
    name = "Multica"
    supports_context = True
    supports_mark_read = True
    supports_archive = True
    read_scope = "native"
    archive_scope = "native"

    def __init__(self, store):
        self.store = store
        self.tasks = MulticaConnector(store=store)
        self._issue_by_notification: dict[str, str] = {}

    def is_configured(self) -> bool:
        return self.tasks.is_configured()

    async def health(self, config_override: dict[str, Any] | None = None) -> dict[str, Any]:
        return await self.tasks.health(config_override)

    async def list_inbox(self, limit: int = 100) -> list[NormalizedInboxItem]:
        client, config = self.tasks._client()
        payload, catalogues = await asyncio.gather(
            asyncio.to_thread(client.request, "GET", "/api/inbox"),
            self.tasks._catalogues(client, config["workspace_id"]),
        )
        _projects, actors = catalogues
        raw_rows = payload.get("notifications", []) if isinstance(payload, dict) else payload if isinstance(payload, list) else []
        rows = [row for row in raw_rows if isinstance(row, dict) and row.get("id") and not row.get("archived")]
        rows.sort(key=lambda row: str(row.get("created_at") or ""), reverse=True)
        collapsed: list[dict[str, Any]] = []
        for row in rows:
            kind = str(row.get("type") or "notification")
            issue_id = str(row.get("issue_id") or "")
            previous = collapsed[-1] if collapsed else None
            same_consecutive = bool(
                previous
                and issue_id
                and kind != "mention"
                and str(previous.get("type") or "notification") == kind
                and str(previous.get("issue_id") or "") == issue_id
            )
            if not same_consecutive:
                collapsed.append(row)
        target = min(max(limit, 1), 100)
        items = [self._normalize(row, config, actors) for row in collapsed[:target]]
        self._issue_by_notification.update({item.id: item.container.id for item in items if item.container})
        return items

    @staticmethod
    def _kind(value: Any) -> str:
        event_type = str(value or "").lower()
        if "mention" in event_type:
            return "mention"
        if "comment" in event_type:
            return "comment"
        return "update" if any(token in event_type for token in ("status", "due", "assignee", "autopilot", "priority")) else "notification"

    def _normalize(self, row: dict[str, Any], config: dict[str, str], actors: dict[str, Any]) -> NormalizedInboxItem:
        notification_id = str(row.get("id") or "")
        issue_id = str(row.get("issue_id") or "")
        actor = self.tasks._person(actors, str(row.get("actor_type") or "member"), row.get("actor_id"), config["server_url"])
        return NormalizedInboxItem(
            source="multica",
            id=notification_id,
            kind=self._kind(row.get("type")),
            title=str(row.get("title") or "Multica notification"),
            preview=str(row.get("body") or "")[:2000] or None,
            actor=actor,
            container=EntityRef(id=issue_id, name=str(row.get("issue_identifier") or issue_id)) if issue_id else None,
            created_at=str(row.get("created_at") or ""),
            unread=not bool(row.get("read")),
            source_url=f"{config['server_url']}/issues/{urllib.parse.quote(issue_id, safe='')}",
            context_capability="attach" if issue_id else "none",
        )

    async def mark_read(self, item_id: str, *, unread: bool) -> dict[str, Any]:
        if unread:
            raise ValueError("Multica unread restoration is not exposed by Mission Control")
        client, _config = self.tasks._client()
        result = await asyncio.to_thread(client.request, "POST", f"/api/inbox/{urllib.parse.quote(item_id, safe='')}/read")
        if isinstance(result, dict) and result.get("ok") is False:
            raise ProviderError("Multica notification read update failed")
        return {"ok": True, "scope": "multica-native", "state": "read", "id": item_id}

    async def archive(self, item_id: str) -> dict[str, Any]:
        client, _config = self.tasks._client()
        result = await asyncio.to_thread(client.request, "POST", f"/api/inbox/{urllib.parse.quote(item_id, safe='')}/archive")
        if isinstance(result, dict) and result.get("ok") is False:
            raise ProviderError("Multica notification archive failed")
        return {"ok": True, "scope": "multica-native", "state": "archived", "id": item_id}

    async def get_inbox_context(self, item_id: str) -> Any:
        issue_id = self._issue_by_notification.get(item_id)
        if not issue_id:
            await self.list_inbox(limit=100)
            issue_id = self._issue_by_notification.get(item_id)
        if not issue_id:
            raise ProviderError("Multica notification was not found", status_code=404)
        return await self.tasks.get_task_context(issue_id)