"""Linear GraphQL task connector."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any

from .base import TaskConnector
from ..config_store import ConfigStore
from ..errors import NotConfiguredError, ProviderError
from ..http import JsonHttpClient
from ..models import ContextEntry, ContextSection, EntityRef, NormalizedTask, PersonRef, TaskContext, TaskPriority, TaskStatus

LINEAR_ENDPOINT = "https://api.linear.app/graphql"
STATE_CATEGORIES = {
    "backlog": "backlog",
    "unstarted": "unstarted",
    "started": "started",
    "completed": "completed",
    "canceled": "canceled",
    "cancelled": "canceled",
}
PRIORITIES = {
    0: TaskPriority(id="0", label="No priority", rank=0),
    1: TaskPriority(id="1", label="Urgent", rank=4),
    2: TaskPriority(id="2", label="High", rank=3),
    3: TaskPriority(id="3", label="Medium", rank=2),
    4: TaskPriority(id="4", label="Low", rank=1),
}

LIST_QUERY = """
query MissionControlAssignedIssues($first: Int!) {
  viewer {
    id name
    assignedIssues(first: $first, filter: { state: { type: { nin: [\"completed\", \"canceled\"] } } }) {
      nodes {
        id identifier title description url priority dueDate createdAt updatedAt
        state { id name type }
        team { id name states { nodes { id name type } } }
        project { id name }
        creator { id name avatarUrl }
        assignee { id name avatarUrl }
      }
    }
  }
}
"""
CONTEXT_QUERY = """
query MissionControlIssueContext($id: String!) {
  issue(id: $id) {
    id identifier title description url priority dueDate createdAt updatedAt
    state { id name type }
    team { id name states { nodes { id name type } } }
    project { id name }
    creator { id name avatarUrl }
    assignee { id name avatarUrl }
    comments(last: 20) { nodes { id body createdAt user { id name } } }
  }
}
"""
UPDATE_MUTATION = """
mutation MissionControlIssueUpdate($id: String!, $stateId: String!) {
  issueUpdate(id: $id, input: { stateId: $stateId }) {
    success
    issue {
      id identifier title description url priority dueDate createdAt updatedAt
      state { id name type }
      team { id name states { nodes { id name type } } }
      project { id name }
      creator { id name avatarUrl }
      assignee { id name avatarUrl }
    }
  }
}
"""
VIEWER_QUERY = "query MissionControlViewer { viewer { id name organization { id name } } }"


def _dt(value: Any, *, required: bool = False) -> datetime | None:
    if value in {None, ""}:
        return datetime.now(timezone.utc) if required else None
    text = str(value)
    if len(text) == 10:
        text += "T00:00:00+00:00"
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


class LinearConnector(TaskConnector):
    id = "linear"
    name = "Linear"

    def __init__(self, store: ConfigStore, *, endpoint: str = LINEAR_ENDPOINT):
        self.store = store
        self.endpoint = endpoint

    def _config(self, override: dict[str, Any] | None = None) -> dict[str, str]:
        raw = dict(override or self.store.connector(self.id))
        token = str(raw.get("token") or "")
        if not token:
            raise NotConfiguredError("Linear is not configured")
        return {"token": token}

    def _client(self, config: dict[str, str]) -> tuple[JsonHttpClient, str]:
        base, _, path = self.endpoint.partition("/graphql")
        return JsonHttpClient(base, headers={"Authorization": config["token"]}), "/graphql" + path

    def is_configured(self) -> bool:
        try:
            self._config()
            return True
        except NotConfiguredError:
            return False

    async def _graphql(self, query: str, variables: dict[str, Any], override: dict[str, Any] | None = None) -> dict[str, Any]:
        config = self._config(override)
        client, path = self._client(config)
        payload = await asyncio.to_thread(client.request, "POST", path, {"query": query, "variables": variables})
        if not isinstance(payload, dict):
            raise ProviderError("Linear returned an invalid GraphQL response")
        if payload.get("errors"):
            raise ProviderError("Linear GraphQL request failed", status_code=502)
        data = payload.get("data")
        if not isinstance(data, dict):
            raise ProviderError("Linear response did not contain data")
        return data

    async def health(self, config_override: dict[str, Any] | None = None) -> dict[str, Any]:
        data = await self._graphql(VIEWER_QUERY, {}, config_override)
        viewer = data.get("viewer") or {}
        organization = viewer.get("organization") or {}
        return {
            "ok": True,
            "identity": {"id": viewer.get("id"), "name": viewer.get("name")},
            "workspace": {"id": organization.get("id"), "name": organization.get("name")},
        }

    @staticmethod
    def _state(raw: dict[str, Any]) -> TaskStatus:
        state_type = str(raw.get("type") or "unknown").lower()
        return TaskStatus(id=str(raw.get("id") or "unknown"), label=str(raw.get("name") or "Unknown"), category=STATE_CATEGORIES.get(state_type, "unknown"))

    def _normalize(self, issue: dict[str, Any]) -> NormalizedTask:
        team = issue.get("team") or {}
        project = issue.get("project") or {}
        creator = issue.get("creator") or None
        assignee = issue.get("assignee") or None
        states = ((team.get("states") or {}).get("nodes") or [])
        status_options = [self._state(item) for item in states if isinstance(item, dict)]
        current = self._state(issue.get("state") or {})
        if not any(item.id == current.id for item in status_options):
            status_options.append(current)
        priority_number = int(issue.get("priority") or 0)
        return NormalizedTask(
            source="linear",
            id=str(issue.get("id") or ""),
            key=str(issue.get("identifier") or "") or None,
            url=str(issue.get("url") or ""),
            workspace=EntityRef(id=str(team.get("id") or "linear"), name=str(team.get("name") or "Linear")),
            container=EntityRef(id=str(project.get("id") or team.get("id") or "linear"), name=str(project.get("name") or team.get("name") or "Linear")),
            title=str(issue.get("title") or ""),
            description_preview=str(issue.get("description") or "")[:500] or None,
            status=current,
            status_options=status_options,
            priority=PRIORITIES.get(priority_number, PRIORITIES[0]),
            due_at=_dt(issue.get("dueDate")),
            updated_at=_dt(issue.get("updatedAt"), required=True),
            created_at=_dt(issue.get("createdAt")),
            creator=PersonRef(id=str(creator.get("id")), name=str(creator.get("name") or "Unknown"), avatar_url=creator.get("avatarUrl")) if creator else None,
            assignee=PersonRef(id=str(assignee.get("id")), name=str(assignee.get("name") or "Unknown"), avatar_url=assignee.get("avatarUrl")) if assignee else None,
        )

    async def list_tasks(self, limit: int = 100) -> list[NormalizedTask]:
        data = await self._graphql(LIST_QUERY, {"first": min(limit, 100)})
        rows = (((data.get("viewer") or {}).get("assignedIssues") or {}).get("nodes") or [])
        tasks = [self._normalize(item) for item in rows[:100] if isinstance(item, dict)]
        return [task for task in tasks if task.status.category not in {"completed", "canceled"}]

    async def get_task_context(self, task_id: str) -> TaskContext:
        data = await self._graphql(CONTEXT_QUERY, {"id": task_id})
        issue = data.get("issue")
        if not isinstance(issue, dict):
            raise ProviderError("Linear issue was not found", status_code=404)
        task = self._normalize(issue)
        entries = [
            ContextEntry(author=str((item.get("user") or {}).get("name") or "Unknown"), created_at=_dt(item.get("createdAt")), text=str(item.get("body") or ""))
            for item in (((issue.get("comments") or {}).get("nodes")) or [])[-20:]
            if isinstance(item, dict)
        ]
        return TaskContext(task=task, description=str(issue.get("description") or ""), sections=[ContextSection(title="Comments", entries=entries)], source_url=task.url, truncated=False)

    async def update_status(self, task_id: str, status_id: str) -> NormalizedTask:
        data = await self._graphql(UPDATE_MUTATION, {"id": task_id, "stateId": status_id})
        result = data.get("issueUpdate") or {}
        if not result.get("success") or not isinstance(result.get("issue"), dict):
            raise ProviderError("Linear status update failed")
        return self._normalize(result["issue"])
