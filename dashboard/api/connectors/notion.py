"""Mapped Notion task-data-source connector."""

from __future__ import annotations

import asyncio
import urllib.parse
from datetime import datetime, timezone
from typing import Any

from .base import TaskConnector
from ..config_store import ConfigStore
from ..errors import ConfigError, NotConfiguredError, ProviderError
from ..http import JsonHttpClient
from ..models import ContextEntry, ContextSection, EntityRef, NormalizedTask, PersonRef, TaskContext, TaskPriority, TaskStatus

NOTION_ENDPOINT = "https://api.notion.com"
NOTION_VERSION = "2026-03-11"


def _dt(value: Any, *, required: bool = False) -> datetime | None:
    if value in {None, ""}:
        return datetime.now(timezone.utc) if required else None
    text = str(value)
    if len(text) == 10:
        text += "T00:00:00+00:00"
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def _plain(rich: Any) -> str:
    if not isinstance(rich, list):
        return ""
    return "".join(str(item.get("plain_text") or item.get("text", {}).get("content") or "") for item in rich if isinstance(item, dict))


class NotionConnector(TaskConnector):
    id = "notion"
    name = "Notion"

    def __init__(self, store: ConfigStore, *, endpoint: str = NOTION_ENDPOINT):
        self.store = store
        self.endpoint = endpoint.rstrip("/")

    def _config(self, override: dict[str, Any] | None = None) -> dict[str, Any]:
        config = dict(override or self.store.connector(self.id))
        token = str(config.get("token") or "")
        data_source_id = str(config.get("data_source_id") or "")
        mapping = config.get("mapping")
        if not token or not data_source_id or not isinstance(mapping, dict):
            raise NotConfiguredError("Notion is not configured")
        return {"token": token, "data_source_id": data_source_id, "mapping": dict(mapping)}

    def _client(self, config: dict[str, Any]) -> JsonHttpClient:
        return JsonHttpClient(self.endpoint, headers={"Authorization": f"Bearer {config['token']}", "Notion-Version": NOTION_VERSION})

    def is_configured(self) -> bool:
        try:
            self._config()
            return True
        except NotConfiguredError:
            return False

    def config_summary(self) -> dict[str, Any] | None:
        config = self.store.connector(self.id)
        mapping = config.get("mapping")
        if not config.get("data_source_id") or not isinstance(mapping, dict):
            return None
        return {"data_source_id": str(config["data_source_id"]), "mapping": dict(mapping)}

    async def _identity(self, client: JsonHttpClient) -> dict[str, Any]:
        payload = await asyncio.to_thread(client.request, "GET", "/v1/users/me")
        owner = ((payload.get("bot") or {}).get("owner") or {}) if isinstance(payload, dict) else {}
        owner_user = owner.get("user") or {} if owner.get("type") == "user" else {}
        identity = owner_user if owner_user.get("id") else payload
        filter_user_id = str(owner_user.get("id") or (payload.get("id") if payload.get("type") == "person" else "me"))
        return {
            "id": identity.get("id"),
            "name": identity.get("name") or identity.get("person", {}).get("email") or "Notion user",
            "type": identity.get("type") or payload.get("type"),
            "filter_user_id": filter_user_id,
        }

    async def _users(self, client: JsonHttpClient, user_ids: set[str] | None = None) -> dict[str, PersonRef]:
        users: dict[str, PersonRef] = {}
        try:
            payload = await asyncio.to_thread(client.request, "GET", "/v1/users?page_size=100")
        except ProviderError:
            payload = {}
        users.update({
            str(item["id"]): PersonRef(
                id=str(item["id"]),
                name=str(item.get("name") or item.get("person", {}).get("email") or "Notion user"),
                avatar_url=item.get("avatar_url"),
            )
            for item in (payload.get("results") or [])[:100]
            if isinstance(item, dict) and item.get("id")
        })
        semaphore = asyncio.Semaphore(3)

        async def retrieve(user_id: str) -> tuple[str, PersonRef] | None:
            try:
                async with semaphore:
                    item = await asyncio.to_thread(client.request, "GET", f"/v1/users/{urllib.parse.quote(user_id, safe='')}")
            except ProviderError:
                return None
            if not isinstance(item, dict) or not item.get("id"):
                return None
            return user_id, PersonRef(
                id=user_id,
                name=str(item.get("name") or item.get("person", {}).get("email") or "Notion user"),
                avatar_url=item.get("avatar_url"),
            )

        missing = sorted(set(user_ids or set()) - set(users))
        resolved = await asyncio.gather(*(retrieve(user_id) for user_id in missing))
        users.update(item for item in resolved if item is not None)
        return users

    async def _schema(self, client: JsonHttpClient, data_source_id: str) -> dict[str, Any]:
        escaped = urllib.parse.quote(data_source_id, safe="")
        try:
            return await asyncio.to_thread(client.request, "GET", f"/v1/data_sources/{escaped}")
        except ProviderError as exc:
            if exc.status_code == 404:
                raise ProviderError("Notion data source was not found; ensure it is shared with this token", status_code=404) from exc
            raise

    @staticmethod
    def _properties(schema: dict[str, Any]) -> list[dict[str, Any]]:
        result = []
        completed_names = {"complete", "completed", "done", "closed", "finished", "abgeschlossen", "erledigt", "fertig"}
        for name, value in (schema.get("properties") or {}).items():
            if not isinstance(value, dict):
                continue
            kind = str(value.get("type") or "unknown")
            detail = value.get(kind, {}) or {}
            raw_options = [item for item in detail.get("options", []) if isinstance(item, dict) and item.get("name")]
            option_names = [str(item["name"]) for item in raw_options]
            option_name_by_id = {str(item.get("id")): str(item["name"]) for item in raw_options if item.get("id")}
            completed_options = []
            for group in detail.get("groups", []) if isinstance(detail.get("groups"), list) else []:
                if not isinstance(group, dict) or str(group.get("name") or "").strip().lower() not in completed_names:
                    continue
                completed_options.extend(option_name_by_id[item_id] for item_id in map(str, group.get("option_ids", [])) if item_id in option_name_by_id)
            if not completed_options:
                completed_options = [option for option in option_names if option.strip().lower() in completed_names]
            result.append({
                "id": str(value.get("id") or name),
                "name": str(name),
                "type": kind,
                "options": option_names,
                "completed_options": completed_options,
            })
        return result

    @staticmethod
    def _suggest_property(
        properties: list[dict[str, Any]],
        types: set[str],
        keywords: tuple[str, ...],
        *,
        allow_fallback: bool = False,
    ) -> dict[str, Any] | None:
        candidates = [item for item in properties if item["type"] in types]
        semantic = next(
            (item for item in candidates if any(keyword in item["name"].strip().lower() for keyword in keywords)),
            None,
        )
        return semantic or (candidates[0] if allow_fallback and candidates else None)

    @classmethod
    def _suggest_mapping(cls, properties: list[dict[str, Any]]) -> tuple[dict[str, Any], dict[str, dict[str, Any] | None]]:
        title = cls._suggest_property(properties, {"title"}, ("title", "name", "titel", "aufgabe"), allow_fallback=True)
        status = cls._suggest_property(properties, {"status"}, ("status", "state"), allow_fallback=True)
        if status is None:
            status = cls._suggest_property(properties, {"select"}, ("status", "state"))
        assignee = cls._suggest_property(properties, {"people"}, ("assignee", "owner", "responsible", "verantwortlich", "zuständig"))
        if assignee is None and len([item for item in properties if item["type"] == "people"]) == 1:
            assignee = cls._suggest_property(properties, {"people"}, (), allow_fallback=True)
        due = cls._suggest_property(properties, {"date"}, ("due", "deadline", "end date", "fällig", "startdatum"))
        if due is None and len([item for item in properties if item["type"] == "date"]) == 1:
            due = cls._suggest_property(properties, {"date"}, (), allow_fallback=True)
        if status is None and due is not None and len([item for item in properties if item["type"] == "select"]) == 1:
            status = cls._suggest_property(properties, {"select"}, (), allow_fallback=True)
        priority = cls._suggest_property(properties, {"select"}, ("priority", "priorität", "prio"))
        if priority and status and priority["id"] == status["id"]:
            priority = None
        matches = {"title": title, "status": status, "assignee": assignee, "priority": priority, "due_at": due}
        suggested: dict[str, Any] = {"closed_values": status.get("completed_options", []) if status else []}
        for key, match in matches.items():
            if match:
                suggested[key] = match["id"]
        return suggested, matches

    @classmethod
    def _looks_like_task_data_source(cls, properties: list[dict[str, Any]]) -> bool:
        _suggested, matches = cls._suggest_mapping(properties)
        return bool(matches["title"] and matches["status"] and matches["assignee"])

    @staticmethod
    def _mapped_property(properties: list[dict[str, Any]], reference: Any) -> dict[str, Any] | None:
        value = str(reference or "")
        return next((item for item in properties if item["id"] == value or item["name"] == value), None)

    @staticmethod
    def _schema_property(schema: dict[str, Any], reference: Any) -> tuple[str, dict[str, Any]] | tuple[None, None]:
        value = str(reference or "")
        for name, prop in (schema.get("properties") or {}).items():
            if isinstance(prop, dict) and (str(name) == value or str(prop.get("id") or "") == value):
                return str(name), prop
        return None, None

    @staticmethod
    def _page_property(page_properties: dict[str, Any], name: str | None, reference: Any) -> dict[str, Any]:
        if name and isinstance(page_properties.get(name), dict):
            return page_properties[name]
        value = str(reference or "")
        return next((prop for prop in page_properties.values() if isinstance(prop, dict) and str(prop.get("id") or "") == value), {})

    @staticmethod
    def validate_mapping(properties: list[dict[str, Any]], mapping: dict[str, Any]) -> None:
        required = {"title": {"title"}, "status": {"status", "select"}}
        optional = {"assignee": {"people"}, "priority": {"select"}, "due_at": {"date"}}
        for key, allowed in required.items():
            prop = NotionConnector._mapped_property(properties, mapping.get(key))
            if prop is None or prop["type"] not in allowed:
                raise ConfigError(f"Notion mapping {key} must reference {sorted(allowed)}")
        for key, allowed in optional.items():
            reference = str(mapping.get(key) or "")
            prop = NotionConnector._mapped_property(properties, reference)
            if reference and (prop is None or prop["type"] not in allowed):
                raise ConfigError(f"Notion mapping {key} must reference {sorted(allowed)}")
        closed = mapping.get("closed_values")
        if not isinstance(closed, list) or not closed or not all(isinstance(item, str) and item.strip() for item in closed):
            raise ConfigError("Notion closed_values must be a list of status names")

    async def inspect_data_source(self, token: str, data_source_id: str) -> dict[str, Any]:
        config = {"token": token, "data_source_id": data_source_id, "mapping": {}}
        client = self._client(config)
        identity, schema = await asyncio.gather(self._identity(client), self._schema(client, data_source_id))
        properties = self._properties(schema)
        suggested, matches = self._suggest_mapping(properties)
        return {
            "identity": identity,
            "data_source_id": str(schema.get("id") or data_source_id),
            "display_name": _plain(schema.get("title")) or str(schema.get("name") or "Notion tasks"),
            "properties": properties,
            "suggested_mapping": suggested,
            "task_like": bool(matches["title"] and matches["status"] and matches["assignee"]),
        }

    async def discover_data_sources(self, token: str) -> dict[str, Any]:
        """List data sources visible to a PAT without exposing the token."""
        config = {"token": token, "data_source_id": "pending", "mapping": {}}
        client = self._client(config)
        identity, payload = await asyncio.gather(
            self._identity(client),
            asyncio.to_thread(
                client.request,
                "POST",
                "/v1/search",
                {
                    "filter": {"property": "object", "value": "data_source"},
                    "sort": {"direction": "descending", "timestamp": "last_edited_time"},
                    "page_size": 100,
                },
            ),
        )
        semaphore = asyncio.Semaphore(3)

        async def inspect_candidate(item: Any) -> dict[str, Any] | None:
            if not isinstance(item, dict) or not item.get("id"):
                return None
            schema = item
            properties = self._properties(schema)
            if not properties:
                try:
                    async with semaphore:
                        schema = await self._schema(client, str(item["id"]))
                    properties = self._properties(schema)
                except ProviderError:
                    return None
            if not self._looks_like_task_data_source(properties):
                return None
            suggested, _matches = self._suggest_mapping(properties)
            title = _plain(schema.get("title")) or _plain(item.get("title")) or str(schema.get("name") or item.get("name") or "Untitled data source")
            return {
                "id": str(schema.get("id") or item["id"]),
                "name": title,
                "url": schema.get("url") or item.get("url"),
                "suggested_mapping": suggested,
            }

        candidates = [item for item in (payload.get("results") or [])[:100] if isinstance(item, dict) and item.get("id")]
        inspected = await asyncio.gather(*(inspect_candidate(item) for item in candidates))
        rows = [item for item in inspected if item is not None]
        return {
            "identity": identity,
            "data_sources": rows,
            "truncated": bool(payload.get("has_more")),
            "ignored_non_task_sources": len(candidates) - len(rows),
        }

    async def health(self, config_override: dict[str, Any] | None = None) -> dict[str, Any]:
        config = self._config(config_override)
        client = self._client(config)
        identity, schema = await asyncio.gather(self._identity(client), self._schema(client, config["data_source_id"]))
        properties = self._properties(schema)
        self.validate_mapping(properties, config["mapping"])
        mapping_names = {
            key: (self._mapped_property(properties, reference) or {}).get("name") or ""
            for key, reference in config["mapping"].items()
            if key != "closed_values"
        }
        data_source_name = _plain(schema.get("title")) or "Notion tasks"
        return {
            "ok": True,
            "identity": identity,
            "data_source": {"id": schema.get("id"), "name": data_source_name},
            "config_summary": {"data_source_id": str(schema.get("id") or config["data_source_id"]), "data_source_name": data_source_name, "mapping": mapping_names},
        }

    @classmethod
    def _status_options(cls, schema: dict[str, Any], status_reference: str, status_type: str, closed: set[str]) -> list[TaskStatus]:
        _name, prop = cls._schema_property(schema, status_reference)
        prop = prop or {}
        detail = prop.get(status_type) or {}
        options = detail.get("options", [])
        option_name_by_id = {str(item.get("id")): str(item.get("name") or "") for item in options if isinstance(item, dict) and item.get("id")}
        categories: dict[str, str] = {}
        completed_groups = {"complete", "completed", "done", "closed", "finished", "abgeschlossen", "erledigt", "fertig"}
        started_groups = {"in progress", "started", "doing", "active", "in bearbeitung", "in arbeit", "laufend"}
        for group in detail.get("groups", []) if isinstance(detail.get("groups"), list) else []:
            if not isinstance(group, dict):
                continue
            group_name = str(group.get("name") or "").strip().lower()
            category = "completed" if group_name in completed_groups else "started" if group_name in started_groups else "unstarted"
            for option_id in map(str, group.get("option_ids", [])):
                if option_id in option_name_by_id:
                    categories[option_name_by_id[option_id].lower()] = category
        result = []
        for option in options:
            name = str(option.get("name") or "")
            category = categories.get(name.lower(), "completed" if name.lower() in closed else "unstarted")
            result.append(TaskStatus(id=name, label=name, category=category))
        return result

    def _normalize(self, page: dict[str, Any], config: dict[str, Any], schema: dict[str, Any], users: dict[str, PersonRef] | None = None) -> NormalizedTask:
        mapping = config["mapping"]
        properties = page.get("properties") or {}
        title_name, _title_schema = self._schema_property(schema, mapping["title"])
        status_name_in_schema, status_schema = self._schema_property(schema, mapping["status"])
        title = _plain(self._page_property(properties, title_name, mapping["title"]).get("title"))
        status_property = self._page_property(properties, status_name_in_schema, mapping["status"])
        status_type = str((status_schema or {}).get("type") or "status")
        status_payload = status_property.get(status_type) or {}
        status_name = str(status_payload.get("name") or "Unknown")
        closed = {str(item).lower() for item in mapping.get("closed_values", [])}
        options = self._status_options(schema, mapping["status"], status_type, closed)
        matched_status = next((item for item in options if item.id == status_name), None)
        category = matched_status.category if matched_status else "completed" if status_name.lower() in closed else "unstarted"
        if not any(item.id == status_name for item in options):
            options.append(TaskStatus(id=status_name, label=status_name, category=category))
        priority = None
        if mapping.get("priority"):
            priority_name, priority_schema = self._schema_property(schema, mapping["priority"])
            payload = self._page_property(properties, priority_name, mapping["priority"]).get("select") or {}
            if payload.get("name"):
                names = [item.get("name") for item in ((priority_schema or {}).get("select") or {}).get("options", [])]
                name = str(payload["name"])
                priority = TaskPriority(id=name, label=name, rank=max(0, len(names) - names.index(name)) if name in names else 0)
        due = None
        if mapping.get("due_at"):
            due_name, _due_schema = self._schema_property(schema, mapping["due_at"])
            due = (self._page_property(properties, due_name, mapping["due_at"]).get("date") or {}).get("start")
        assignee = None
        if mapping.get("assignee"):
            assignee_name, _assignee_schema = self._schema_property(schema, mapping["assignee"])
            people = self._page_property(properties, assignee_name, mapping["assignee"]).get("people") or []
            if people and isinstance(people[0], dict) and people[0].get("id"):
                person = people[0]
                assignee = PersonRef(id=str(person["id"]), name=str(person.get("name") or person.get("person", {}).get("email") or "Notion user"), avatar_url=person.get("avatar_url"))
        creator = None
        raw_creator = page.get("created_by") or {}
        if isinstance(raw_creator, dict) and raw_creator.get("id"):
            creator = (users or {}).get(str(raw_creator["id"])) or PersonRef(id=str(raw_creator["id"]), name=str(raw_creator.get("name") or raw_creator.get("person", {}).get("email") or "Notion user"), avatar_url=raw_creator.get("avatar_url"))
        data_source_name = _plain(schema.get("title")) or str(schema.get("name") or "Notion tasks")
        page_id = str(page.get("id") or "")
        return NormalizedTask(
            source="notion",
            id=page_id,
            key=None,
            url=str(page.get("url") or f"https://www.notion.so/{page_id.replace('-', '')}"),
            workspace=EntityRef(id=str(schema.get("workspace_id") or "notion"), name="Notion"),
            container=EntityRef(id=config["data_source_id"], name=data_source_name),
            title=title,
            description_preview=None,
            status=TaskStatus(id=status_name, label=status_name, category=category),
            status_options=options,
            priority=priority,
            due_at=_dt(due),
            updated_at=_dt(page.get("last_edited_time"), required=True),
            created_at=_dt(page.get("created_time")),
            creator=creator,
            assignee=assignee,
        )

    async def list_tasks(self, limit: int = 100) -> list[NormalizedTask]:
        config = self._config()
        client = self._client(config)
        identity, schema = await asyncio.gather(
            self._identity(client),
            self._schema(client, config["data_source_id"]),
        )
        self.validate_mapping(self._properties(schema), config["mapping"])
        body: dict[str, Any] = {"page_size": min(limit, 100), "sorts": [{"timestamp": "last_edited_time", "direction": "descending"}]}
        assignee = config["mapping"].get("assignee")
        if assignee:
            body["filter"] = {"property": assignee, "people": {"contains": identity["filter_user_id"]}}
        escaped = urllib.parse.quote(config["data_source_id"], safe="")
        payload = await asyncio.to_thread(client.request, "POST", f"/v1/data_sources/{escaped}/query", body)
        pages = [page for page in (payload.get("results") or [])[:100] if isinstance(page, dict)]
        creator_ids = {str(page.get("created_by", {}).get("id")) for page in pages if page.get("created_by", {}).get("id")}
        users = await self._users(client, creator_ids)
        closed = {str(item).lower() for item in config["mapping"].get("closed_values", [])}
        tasks = [self._normalize(page, config, schema, users) for page in pages]
        return [task for task in tasks if task.status.label.lower() not in closed]

    @staticmethod
    def _block_text(block: dict[str, Any]) -> str | None:
        kind = str(block.get("type") or "")
        supported = {"paragraph", "heading_1", "heading_2", "heading_3", "bulleted_list_item", "numbered_list_item", "to_do", "quote", "callout", "code"}
        if kind not in supported:
            return None
        payload = block.get(kind) or {}
        text = _plain(payload.get("rich_text"))
        if kind == "to_do":
            return f"[{'x' if payload.get('checked') else ' '}] {text}"
        return text

    async def get_task_context(self, task_id: str) -> TaskContext:
        config = self._config()
        client = self._client(config)
        escaped = urllib.parse.quote(task_id, safe="")
        page, blocks, schema = await asyncio.gather(
            asyncio.to_thread(client.request, "GET", f"/v1/pages/{escaped}"),
            asyncio.to_thread(client.request, "GET", f"/v1/blocks/{escaped}/children?page_size=100"),
            self._schema(client, config["data_source_id"]),
        )
        creator_id = str((page.get("created_by") or {}).get("id") or "")
        users = await self._users(client, {creator_id} if creator_id else set())
        task = self._normalize(page, config, schema, users)
        entries = []
        child_blocks = False
        for block in (blocks.get("results") or [])[:100]:
            if not isinstance(block, dict):
                continue
            text = self._block_text(block)
            if text:
                entries.append(ContextEntry(text=text))
            child_blocks = child_blocks or bool(block.get("has_children"))
        description = "\n".join(entry.text for entry in entries)
        return TaskContext(
            task=task,
            description=description,
            sections=[ContextSection(title="Page content", entries=entries)],
            source_url=task.url,
            truncated=bool(blocks.get("has_more")) or child_blocks,
        )

    async def update_status(self, task_id: str, status_id: str) -> NormalizedTask:
        config = self._config()
        client = self._client(config)
        schema = await self._schema(client, config["data_source_id"])
        status_reference = config["mapping"]["status"]
        _status_name, status_schema = self._schema_property(schema, status_reference)
        status_type = str((status_schema or {}).get("type") or "")
        if status_type not in {"status", "select"}:
            raise ConfigError("Mapped Notion status property is unsupported")
        body = {"properties": {status_reference: {status_type: {"name": status_id}}}}
        page = await asyncio.to_thread(client.request, "PATCH", f"/v1/pages/{urllib.parse.quote(task_id, safe='')}", body)
        creator_id = str((page.get("created_by") or {}).get("id") or "")
        users = await self._users(client, {creator_id} if creator_id else set())
        return self._normalize(page, config, schema, users)
