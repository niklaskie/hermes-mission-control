"""Bounded, local Notion activity connector for one configured task source."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import tempfile
import time
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from hermes_constants import get_hermes_home

from .base import InboxConnector
from .notion import NotionConnector, _plain
from ..errors import ConfigError, ProviderError
from ..models import EntityRef, NormalizedInboxItem, PersonRef

STATE_VERSION = 1
DETAIL_BATCH = 25
MAX_TASKS = 100
RETENTION_DAYS = 30


class NotionInboxConnector(InboxConnector):
    id = "notion"
    name = "Notion"
    supports_context = True
    read_scope = "local"
    archive_scope = "local"

    def __init__(
        self,
        store,
        *,
        endpoint: str | None = None,
        state_path: Path | None = None,
        clock: Callable[[], float] | None = None,
        min_poll_seconds: int = 300,
    ):
        self.store = store
        self.tasks = NotionConnector(store, **({"endpoint": endpoint} if endpoint else {}))
        connection_id = str(getattr(store, "connection_id", None) or "notion-default")
        self.state_path = state_path or get_hermes_home() / "mission-control" / "inbox-state" / f"notion-{connection_id}.json"
        self.clock = clock or time.time
        self.min_poll_seconds = max(0, min_poll_seconds)

    def is_configured(self) -> bool:
        return self.tasks.is_configured()

    async def health(self, config_override: dict[str, Any] | None = None) -> dict[str, Any]:
        return await self.tasks.health(config_override)

    @staticmethod
    def _empty_state() -> dict[str, Any]:
        return {
            "version": STATE_VERSION,
            "last_poll_at": 0.0,
            "round_robin": 0,
            "seeded": False,
            "snapshots": {},
            "comment_items": {},
            "activity_items": {},
            "local_read": {},
            "local_archived": {},
        }

    def _load_state(self) -> dict[str, Any]:
        try:
            raw = json.loads(self.state_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return self._empty_state()
        except (OSError, json.JSONDecodeError) as exc:
            raise ConfigError("Notion Inbox state is corrupt and was not changed") from exc
        if not isinstance(raw, dict) or raw.get("version") != STATE_VERSION:
            raise ConfigError("Notion Inbox state version is unsupported")
        state = self._empty_state()
        for key in state:
            if key in raw and isinstance(raw[key], type(state[key])):
                state[key] = raw[key]
        return state

    def _save_state(self, state: dict[str, Any]) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if os.name == "posix":
            os.chmod(self.state_path.parent, 0o700)
        fd, tmp_name = tempfile.mkstemp(prefix=f".{self.state_path.name}.", dir=self.state_path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(state, handle, indent=2, sort_keys=True)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            if os.name == "posix":
                os.chmod(tmp_name, 0o600)
            os.replace(tmp_name, self.state_path)
            if os.name == "posix":
                os.chmod(self.state_path, 0o600)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

    @staticmethod
    def _digest(value: Any) -> str:
        payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    @classmethod
    def _activity_id(cls, data_source_id: str, page_id: str, kind: str, timestamp: str, digest: str) -> str:
        return "notion-" + cls._digest([data_source_id, page_id, kind, timestamp, digest])

    @staticmethod
    def _mapped_snapshot(page: dict[str, Any], mapping: dict[str, Any]) -> dict[str, Any]:
        properties = page.get("properties") or {}
        result = {}
        for key in ("title", "status", "assignee", "priority", "due_at"):
            reference = str(mapping.get(key) or "")
            if not reference:
                continue
            result[key] = next(
                (value for name, value in properties.items() if name == reference or str((value or {}).get("id") or "") == reference),
                None,
            )
        return result

    @staticmethod
    def _item_from_state(raw: Any) -> NormalizedInboxItem | None:
        try:
            return NormalizedInboxItem.model_validate(raw)
        except Exception:
            return None

    def _visible_items(self, state: dict[str, Any], limit: int) -> list[NormalizedInboxItem]:
        hidden = set(state["local_archived"])
        read = set(state["local_read"])
        items = []
        for raw in [*state["comment_items"].values(), *state["activity_items"].values()]:
            item = self._item_from_state(raw)
            if item is None or item.id in hidden:
                continue
            if item.id in read and item.unread:
                item = item.model_copy(update={"unread": False})
            items.append(item)
        items.sort(key=lambda item: item.created_at, reverse=True)
        return items[: min(max(limit, 1), 100)]

    @staticmethod
    def _parse_time(value: Any) -> datetime | None:
        try:
            return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            return None

    def _prune(self, state: dict[str, Any], active_page_ids: set[str]) -> None:
        for page_id in set(state["snapshots"]) - active_page_ids:
            state["snapshots"].pop(page_id, None)
        for item_id, raw in list(state["comment_items"].items()):
            if str((raw.get("container") or {}).get("id") or "") not in active_page_ids:
                state["comment_items"].pop(item_id, None)
        cutoff = datetime.fromtimestamp(self.clock(), timezone.utc) - timedelta(days=RETENTION_DAYS)
        for key in ("local_read", "local_archived"):
            for item_id, timestamp in list(state[key].items()):
                parsed = self._parse_time(timestamp)
                if parsed is None or parsed < cutoff:
                    state[key].pop(item_id, None)

    async def _query_pages(self, client, config: dict[str, Any], schema: dict[str, Any]) -> list[dict[str, Any]]:
        identity = await self.tasks._identity(client)
        body: dict[str, Any] = {"page_size": MAX_TASKS, "sorts": [{"timestamp": "last_edited_time", "direction": "descending"}]}
        assignee = config["mapping"].get("assignee")
        if assignee:
            body["filter"] = {"property": assignee, "people": {"contains": identity["filter_user_id"]}}
        escaped = urllib.parse.quote(config["data_source_id"], safe="")
        payload = await asyncio.to_thread(client.request, "POST", f"/v1/data_sources/{escaped}/query", body)
        if bool(payload.get("has_more")):
            # The source is intentionally bounded. Do not follow workspace-wide pagination.
            pass
        pages = [page for page in (payload.get("results") or [])[:MAX_TASKS] if isinstance(page, dict) and page.get("id")]
        closed = {str(item).lower() for item in config["mapping"].get("closed_values", [])}
        return [page for page in pages if self.tasks._normalize(page, config, schema).status.label.lower() not in closed]

    async def _detail(self, client, page: dict[str, Any], snapshot: dict[str, Any] | None) -> dict[str, Any]:
        page_id = str(page["id"])
        comments_path = f"/v1/comments?block_id={urllib.parse.quote(page_id, safe='')}&page_size=100"
        comments_call = asyncio.to_thread(client.request, "GET", comments_path)
        edited = str(page.get("last_edited_time") or "")
        needs_content = snapshot is None or snapshot.get("content_checked_edited") != edited
        blocks_call = asyncio.to_thread(client.request, "GET", f"/v1/blocks/{urllib.parse.quote(page_id, safe='')}/children?page_size=100") if needs_content else None
        if blocks_call:
            comments, blocks = await asyncio.gather(comments_call, blocks_call)
        else:
            comments, blocks = await comments_call, None
        return {"page": page, "comments": comments, "blocks": blocks}

    @staticmethod
    def _content_digest(blocks: dict[str, Any] | None) -> str | None:
        if blocks is None:
            return None
        text = []
        size = 0
        for block in (blocks.get("results") or [])[:100]:
            if not isinstance(block, dict):
                continue
            value = NotionConnector._block_text(block)
            if not value:
                continue
            remaining = 20_000 - size
            if remaining <= 0:
                break
            text.append(value[:remaining])
            size += len(text[-1])
        return NotionInboxConnector._digest(text)

    def _activity_item(self, page: dict[str, Any], config: dict[str, Any], kind: str, digest: str, title: str) -> NormalizedInboxItem:
        page_id = str(page["id"])
        timestamp = str(page.get("last_edited_time") or page.get("created_time") or "")
        return NormalizedInboxItem(
            source="notion",
            id=self._activity_id(config["data_source_id"], page_id, kind, timestamp, digest),
            kind="update",
            title=title,
            preview="Detected in the configured Notion task data source.",
            container=EntityRef(id=page_id, name=_plain(((page.get("properties") or {}).get("Name") or {}).get("title")) or "Notion task"),
            created_at=timestamp,
            unread=True,
            source_url=str(page.get("url") or f"https://www.notion.so/{page_id.replace('-', '')}"),
            context_capability="attach",
        )

    async def list_inbox(self, limit: int = 100) -> list[NormalizedInboxItem]:
        state = self._load_state()
        now = self.clock()
        if self.min_poll_seconds and now - float(state["last_poll_at"]) < self.min_poll_seconds:
            return self._visible_items(state, limit)
        config = self.tasks._config()
        client = self.tasks._client(config)
        schema = await self.tasks._schema(client, config["data_source_id"])
        self.tasks.validate_mapping(self.tasks._properties(schema), config["mapping"])
        pages = await self._query_pages(client, config, schema)
        active_ids = {str(page["id"]) for page in pages}
        self._prune(state, active_ids)
        was_seeded = bool(state["seeded"])

        for page in pages:
            page_id = str(page["id"])
            mapped = self._mapped_snapshot(page, config["mapping"])
            properties_digest = self._digest(mapped)
            prior = state["snapshots"].get(page_id)
            if prior is None:
                state["snapshots"][page_id] = {
                    "properties_digest": properties_digest,
                    "observed_edited": str(page.get("last_edited_time") or ""),
                    "content_checked_edited": "",
                    "content_digest": None,
                    "comments_seeded": False,
                    "comment_ids": [],
                }
                if was_seeded:
                    item = self._activity_item(page, config, "created", properties_digest, "Notion task created")
                    state["activity_items"][item.id] = item.model_dump(mode="json")
            else:
                if prior.get("properties_digest") != properties_digest:
                    item = self._activity_item(page, config, "properties", properties_digest, "Notion task properties changed")
                    state["activity_items"][item.id] = item.model_dump(mode="json")
                prior["properties_digest"] = properties_digest
                prior["observed_edited"] = str(page.get("last_edited_time") or "")

        if pages:
            start = int(state["round_robin"]) % len(pages)
            count = min(DETAIL_BATCH, len(pages) - start)
            selected = pages[start:start + count]
            state["round_robin"] = (start + count) % len(pages)
        else:
            selected = []
            state["round_robin"] = 0
        semaphore = asyncio.Semaphore(5)

        async def bounded(page: dict[str, Any]) -> dict[str, Any]:
            async with semaphore:
                return await self._detail(client, page, state["snapshots"].get(str(page["id"])))

        details = await asyncio.gather(*(bounded(page) for page in selected))
        author_ids = {
            str((comment.get("created_by") or {}).get("id"))
            for detail in details
            for comment in ((detail["comments"] or {}).get("results") or [])[:100]
            if isinstance(comment, dict) and (comment.get("created_by") or {}).get("id")
        }
        users = await self.tasks._users(client, author_ids) if author_ids else {}
        for detail in details:
            page = detail["page"]
            page_id = str(page["id"])
            snapshot = state["snapshots"][page_id]
            blocks_digest = self._content_digest(detail["blocks"])
            if blocks_digest is not None:
                if snapshot.get("content_digest") is not None and snapshot.get("content_digest") != blocks_digest:
                    item = self._activity_item(page, config, "content", blocks_digest, "Notion task content changed")
                    state["activity_items"][item.id] = item.model_dump(mode="json")
                snapshot["content_digest"] = blocks_digest
                snapshot["content_checked_edited"] = str(page.get("last_edited_time") or "")

            comments = [
                comment for comment in ((detail["comments"] or {}).get("results") or [])[:100]
                if isinstance(comment, dict) and comment.get("id") and not comment.get("resolved")
            ]
            current_ids = {str(comment["id"]) for comment in comments}
            known_ids = {str(item_id) for item_id in snapshot.get("comment_ids", [])}
            for item_id, raw in list(state["comment_items"].items()):
                if str((raw.get("container") or {}).get("id") or "") == page_id and item_id not in current_ids:
                    state["comment_items"].pop(item_id, None)
            if snapshot.get("comments_seeded"):
                for comment in comments:
                    comment_id = str(comment["id"])
                    if comment_id in known_ids or comment_id in state["comment_items"]:
                        continue
                    author_id = str((comment.get("created_by") or {}).get("id") or "")
                    actor = users.get(author_id) or (PersonRef(id=author_id, name="Notion user") if author_id else None)
                    item = NormalizedInboxItem(
                        source="notion",
                        id=comment_id,
                        kind="comment",
                        title="New Notion comment",
                        preview=_plain(comment.get("rich_text"))[:2000] or None,
                        actor=actor,
                        container=EntityRef(id=page_id, name=_plain(((page.get("properties") or {}).get("Name") or {}).get("title")) or "Notion task"),
                        created_at=str(comment.get("created_time") or page.get("last_edited_time") or ""),
                        unread=True,
                        source_url=str(page.get("url") or f"https://www.notion.so/{page_id.replace('-', '')}"),
                        context_capability="attach",
                    )
                    state["comment_items"][comment_id] = item.model_dump(mode="json")
            snapshot["comment_ids"] = sorted(current_ids)
            snapshot["comments_seeded"] = True

        state["seeded"] = True
        state["last_poll_at"] = now
        self._save_state(state)
        return self._visible_items(state, limit) if was_seeded else []

    def mark_read_local(self, item_id: str) -> dict[str, Any]:
        state = self._load_state()
        state["local_read"][item_id] = datetime.fromtimestamp(self.clock(), timezone.utc).isoformat()
        self._save_state(state)
        return {"ok": True, "scope": "mission-control-local", "state": "read", "id": item_id}

    def archive_local(self, item_id: str) -> dict[str, Any]:
        state = self._load_state()
        state["local_archived"][item_id] = datetime.fromtimestamp(self.clock(), timezone.utc).isoformat()
        self._save_state(state)
        return {"ok": True, "scope": "mission-control-local", "state": "archived", "id": item_id}

    async def get_inbox_context(self, item_id: str) -> Any:
        state = self._load_state()
        raw = state["comment_items"].get(item_id) or state["activity_items"].get(item_id)
        page_id = str((raw.get("container") or {}).get("id") or "") if isinstance(raw, dict) else ""
        if not page_id:
            raise ProviderError("Notion activity item was not found", status_code=404)
        return await self.tasks.get_task_context(page_id)