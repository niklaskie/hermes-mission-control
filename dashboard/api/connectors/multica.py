"""Multica task connector using the existing local CLI configuration."""

from __future__ import annotations

import asyncio
import json
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .base import TaskConnector
from ..config_store import ConfigStore
from ..errors import NotConfiguredError, ProviderError
from ..http import JsonHttpClient
from ..models import (
    ContextEntry,
    ContextSection,
    EntityRef,
    NormalizedTask,
    PersonRef,
    TaskContext,
    TaskPriority,
    TaskStatus,
)

STATUS_OPTIONS = [
    TaskStatus(id="backlog", label="Backlog", category="backlog"),
    TaskStatus(id="todo", label="Todo", category="unstarted"),
    TaskStatus(id="in_progress", label="In progress", category="started"),
    TaskStatus(id="in_review", label="Review", category="started"),
    TaskStatus(id="blocked", label="Blocked", category="started"),
    TaskStatus(id="done", label="Done", category="completed"),
    TaskStatus(id="cancelled", label="Canceled", category="canceled"),
]
STATUS_BY_ID = {item.id: item for item in STATUS_OPTIONS}
PRIORITIES = {
    "urgent": TaskPriority(id="urgent", label="Urgent", rank=4),
    "high": TaskPriority(id="high", label="High", rank=3),
    "medium": TaskPriority(id="medium", label="Medium", rank=2),
    "low": TaskPriority(id="low", label="Low", rank=1),
    "none": TaskPriority(id="none", label="No priority", rank=0),
}


def _dt(value: Any, *, required: bool = False) -> datetime | None:
    if value in {None, ""}:
        if required:
            return datetime.now(timezone.utc)
        return None
    text = str(value)
    if len(text) == 10:
        text += "T00:00:00+00:00"
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


class MulticaConnector(TaskConnector):
    id = "multica"
    name = "Multica"

    def __init__(self, config_path: Path | None = None, *, store: ConfigStore | None = None):
        self.config_path = config_path or Path.home() / ".multica" / "config.json"
        self.store = store

    def _config(self, override: dict[str, Any] | None = None) -> dict[str, str]:
        raw: dict[str, Any]
        if override is not None:
            raw = dict(override)
        elif self.store and self.store.connector(self.id):
            raw = self.store.connector(self.id)
        else:
            try:
                raw = json.loads(self.config_path.read_text(encoding="utf-8"))
            except FileNotFoundError as exc:
                raise NotConfiguredError("Multica is not configured") from exc
            except (OSError, json.JSONDecodeError) as exc:
                raise NotConfiguredError("Multica configuration cannot be read") from exc
        config = {key: str(raw.get(key) or "").strip() for key in ("server_url", "workspace_id", "token")}
        if not all(config.values()):
            raise NotConfiguredError("Multica configuration is incomplete")
        parsed = urllib.parse.urlparse(config["server_url"])
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise NotConfiguredError("Multica server URL is invalid")
        config["server_url"] = config["server_url"].rstrip("/")
        return config

    def _client(self, override: dict[str, Any] | None = None) -> tuple[JsonHttpClient, dict[str, str]]:
        config = self._config(override)
        return JsonHttpClient(
            config["server_url"],
            headers={
                "Authorization": f"Bearer {config['token']}",
                "X-Workspace-ID": config["workspace_id"],
            },
        ), config

    def is_configured(self) -> bool:
        try:
            self._config()
            return True
        except NotConfiguredError:
            return False

    def config_source(self) -> str | None:
        if self.store and self.store.connector(self.id):
            return "plugin"
        try:
            self._config()
            return "cli"
        except NotConfiguredError:
            return None

    async def health(self, config_override: dict[str, Any] | None = None) -> dict[str, Any]:
        client, config = self._client(config_override)
        me = await asyncio.to_thread(client.request, "GET", "/api/me")
        return {"ok": True, "identity": {"id": me.get("id"), "name": me.get("name")}, "workspace_id": config["workspace_id"]}

    async def _catalogues(self, client: JsonHttpClient, workspace_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
        async def safe(path: str, fallback: Any) -> Any:
            try:
                return await asyncio.to_thread(client.request, "GET", path)
            except ProviderError:
                return fallback

        projects_payload, members_payload, agents_payload, squads_payload = await asyncio.gather(
            safe("/api/projects", {"projects": []}),
            safe(f"/api/workspaces/{urllib.parse.quote(workspace_id, safe='')}/members", []),
            safe("/api/agents", []),
            safe("/api/squads", []),
        )
        projects = {
            str(item.get("id")): item
            for item in (projects_payload or {}).get("projects", [])
            if isinstance(item, dict) and item.get("id")
        }
        actors: dict[str, dict[str, Any]] = {}
        for actor_type, rows, id_key in (
            ("member", members_payload, "user_id"),
            ("agent", agents_payload, "id"),
            ("squad", squads_payload, "id"),
        ):
            for item in rows or []:
                if not isinstance(item, dict) or not item.get(id_key):
                    continue
                actors[f"{actor_type}:{item[id_key]}"] = item
        return projects, actors

    @staticmethod
    def _person(actors: dict[str, Any], actor_type: str, actor_id: Any, server_url: str) -> PersonRef | None:
        actor_id = str(actor_id or "")
        if not actor_id:
            return None
        actor = actors.get(f"{actor_type}:{actor_id}") or {}
        fallback = {"member": "Unknown", "agent": "Agent", "squad": "Squad"}.get(actor_type, "Unknown")
        avatar_url = urllib.parse.urljoin(f"{server_url}/", str(actor.get("avatar_url"))) if actor.get("avatar_url") else None
        return PersonRef(id=actor_id, name=str(actor.get("name") or fallback), avatar_url=avatar_url)

    def _normalize(self, issue: dict[str, Any], config: dict[str, str], projects: dict[str, Any], actors: dict[str, Any]) -> NormalizedTask:
        issue_id = str(issue.get("id") or "")
        project = projects.get(str(issue.get("project_id") or ""), {})
        creator = self._person(actors, str(issue.get("creator_type") or "member"), issue.get("creator_id"), config["server_url"])
        assignee = self._person(actors, str(issue.get("assignee_type") or "member"), issue.get("assignee_id"), config["server_url"])
        status_id = str(issue.get("status") or "todo")
        status = STATUS_BY_ID.get(status_id, TaskStatus(id=status_id, label=status_id.replace("_", " ").title(), category="unknown"))
        priority_id = str(issue.get("priority") or "none")
        priority = PRIORITIES.get(priority_id, TaskPriority(id=priority_id, label=priority_id.title(), rank=0))
        url = str(issue.get("url") or f"{config['server_url']}/issues/{urllib.parse.quote(issue_id, safe='')}")
        return NormalizedTask(
            source="multica",
            id=issue_id,
            key=str(issue.get("identifier") or "") or None,
            url=url,
            workspace=EntityRef(id=config["workspace_id"], name=str(issue.get("workspace_name") or "Multica")),
            container=EntityRef(id=str(project.get("id") or config["workspace_id"]), name=str(project.get("title") or "Multica"), icon=project.get("icon")),
            title=str(issue.get("title") or ""),
            description_preview=str(issue.get("description") or "")[:500] or None,
            status=status,
            status_options=STATUS_OPTIONS,
            priority=priority,
            due_at=_dt(issue.get("due_date")),
            updated_at=_dt(issue.get("updated_at"), required=True),
            created_at=_dt(issue.get("created_at")),
            creator=creator,
            assignee=assignee,
        )

    async def list_tasks(self, limit: int = 100) -> list[NormalizedTask]:
        client, config = self._client()
        me = await asyncio.to_thread(client.request, "GET", "/api/me")
        user_id = str(me.get("id") or "")
        if not user_id:
            raise ProviderError("Multica user identity is missing")
        query = urllib.parse.urlencode({"assignee_id": user_id, "open_only": "true", "limit": min(limit, 100), "sort": "updated_at", "direction": "desc"})
        payload, catalogues = await asyncio.gather(
            asyncio.to_thread(client.request, "GET", f"/api/issues?{query}"),
            self._catalogues(client, config["workspace_id"]),
        )
        projects, actors = catalogues
        rows = payload.get("issues", []) if isinstance(payload, dict) else []
        return [self._normalize(item, config, projects, actors) for item in rows[:100] if isinstance(item, dict)]

    async def get_task_context(self, task_id: str) -> TaskContext:
        client, config = self._client()
        escaped = urllib.parse.quote(task_id, safe="")
        issue, comments, timeline, catalogues = await asyncio.gather(
            asyncio.to_thread(client.request, "GET", f"/api/issues/{escaped}"),
            asyncio.to_thread(client.request, "GET", f"/api/issues/{escaped}/comments"),
            asyncio.to_thread(client.request, "GET", f"/api/issues/{escaped}/timeline"),
            self._catalogues(client, config["workspace_id"]),
        )
        projects, actors = catalogues
        task = self._normalize(issue, config, projects, actors)
        comment_entries = [
            ContextEntry(
                author=(self._person(actors, str(item.get("author_type") or "member"), item.get("author_id"), config["server_url"]) or PersonRef(id="unknown", name="Unknown")).name,
                created_at=_dt(item.get("created_at")),
                text=str(item.get("content") or ""),
            )
            for item in (comments or [])[-20:]
            if isinstance(item, dict)
        ]
        timeline_entries = [
            ContextEntry(
                author=(self._person(actors, str(item.get("actor_type") or "member"), item.get("actor_id"), config["server_url"]) or PersonRef(id="system", name="System")).name,
                created_at=_dt(item.get("created_at")),
                text=f"{item.get('type') or 'activity'}: {json.dumps(item.get('details') or {}, ensure_ascii=False)}",
            )
            for item in (timeline or [])[-20:]
            if isinstance(item, dict)
        ]
        return TaskContext(
            task=task,
            description=str(issue.get("description") or ""),
            sections=[
                ContextSection(title="Comments", entries=comment_entries),
                ContextSection(title="Activity", entries=timeline_entries),
            ],
            source_url=task.url,
            truncated=len(comments or []) > 20 or len(timeline or []) > 20,
        )

    async def update_status(self, task_id: str, status_id: str) -> NormalizedTask:
        if status_id not in STATUS_BY_ID:
            raise ProviderError("Unsupported Multica status", status_code=400)
        client, config = self._client()
        escaped = urllib.parse.quote(task_id, safe="")
        issue, catalogues = await asyncio.gather(
            asyncio.to_thread(client.request, "PUT", f"/api/issues/{escaped}", {"status": status_id}),
            self._catalogues(client, config["workspace_id"]),
        )
        projects, actors = catalogues
        return self._normalize(issue, config, projects, actors)
