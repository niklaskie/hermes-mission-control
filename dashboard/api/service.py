"""Connector registry and partial-failure-isolated fan-out."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any, Callable, cast

from .config_store import ConfigStore
from .connectors.base import InboxConnector, TaskConnector
from .errors import AmbiguousConnectionError, UnknownConnectorError


class _ScopedStore:
    def __init__(self, parent: ConfigStore, source: str, connection_id: str, *, external: bool = False):
        self.parent = parent
        self.source = source
        self.connection_id = connection_id
        self.external = external

    def connector(self, source: str) -> dict[str, Any]:
        if source != self.source or self.external:
            return {}
        return self.parent.connection(source, self.connection_id)


class MissionControlService:
    def __init__(
        self,
        connectors: list[TaskConnector] | dict[str, Callable[[Any], TaskConnector]],
        *,
        inbox_connectors: list[InboxConnector] | dict[str, Callable[[Any], InboxConnector]] | None = None,
        store: ConfigStore | None = None,
    ):
        self.store = store
        if isinstance(connectors, dict):
            self.factories: dict[str, Callable[[Any], TaskConnector]] | None = connectors
            self.connectors: dict[str, TaskConnector] = {}
        else:
            self.factories = None
            self.connectors = {connector.id: connector for connector in connectors}
        inbox_connectors = inbox_connectors or []
        if isinstance(inbox_connectors, dict):
            self.inbox_factories: dict[str, Callable[[Any], InboxConnector]] | None = inbox_connectors
            self.inbox_connectors: dict[str, InboxConnector] = {}
        else:
            self.inbox_factories = None
            self.inbox_connectors = {connector.id: connector for connector in inbox_connectors}

    @staticmethod
    def account_summary(source: str, health_result: dict[str, Any]) -> dict[str, Any]:
        def entity(value: Any) -> dict[str, str] | None:
            if not isinstance(value, dict):
                return None
            result = {key: str(value[key]) for key in ("id", "name") if value.get(key) not in {None, ""}}
            return result or None

        summary: dict[str, Any] = {"provider": source}
        user = entity(health_result.get("identity"))
        workspace = entity(health_result.get("workspace"))
        if workspace is None and health_result.get("workspace_id"):
            workspace_id = str(health_result["workspace_id"])
            workspace = {"id": workspace_id, "name": workspace_id}
        data_source = entity(health_result.get("data_source"))
        if user:
            summary["user"] = user
        if workspace:
            summary["workspace"] = workspace
        if data_source:
            summary["data_source"] = data_source
        return summary

    @staticmethod
    def connection_name(summary: dict[str, Any] | None, fallback: str) -> str:
        summary = summary or {}
        user = summary.get("user") if isinstance(summary.get("user"), dict) else {}
        data_source = summary.get("data_source")
        workspace = summary.get("workspace")
        container = data_source if isinstance(data_source, dict) else workspace if isinstance(workspace, dict) else {}
        names = [str(value) for value in (user.get("name"), container.get("name")) if value]
        return (" · ".join(names) or fallback)[:200]

    def _bindings(self, *, placeholders: bool = False) -> list[dict[str, Any]]:
        if self.factories is None:
            bindings = []
            for connector in self.connectors.values():
                disconnected = self.store.is_disconnected(connector.id) if self.store else False
                configured = connector.is_configured() and not disconnected
                config_source = getattr(connector, "config_source", None)
                bindings.append({
                    "source": connector.id,
                    "connection_id": None,
                    "connector": connector,
                    "configured": configured,
                    "enabled": configured and (not self.store or self.store.is_enabled(connector.id)),
                    "account_summary": self.store.connector_state(connector.id).get("account_summary") if self.store else None,
                    "config_source": (config_source() if callable(config_source) else "plugin") if configured else None,
                    "external": False,
                    "disconnected": disconnected,
                })
            return bindings

        if self.store is None:
            raise RuntimeError("Multi-account connectors require a ConfigStore")
        bindings: list[dict[str, Any]] = []
        for source, factory in self.factories.items():
            source_bindings = []
            for record in self.store.connection_records(source):
                connection_id = str(record.get("id") or "")
                connector = factory(_ScopedStore(self.store, source, connection_id))
                source_bindings.append({
                    "source": source,
                    "connection_id": connection_id,
                    "connector": connector,
                    "configured": connector.is_configured(),
                    "enabled": record.get("enabled") is not False,
                    "account_summary": record.get("account_summary") if isinstance(record.get("account_summary"), dict) else None,
                    "config_source": "plugin",
                    "external": False,
                    "disconnected": False,
                })
            if source == "multica":
                state = self.store.external_connection_state(source, "multica-cli")
                external_connector = factory(_ScopedStore(self.store, source, "multica-cli", external=True))
                if external_connector.is_configured():
                    disconnected = state.get("disconnected") is True
                    source_bindings.append({
                        "source": source,
                        "connection_id": "multica-cli",
                        "connector": external_connector,
                        "configured": True,
                        "enabled": not disconnected and state.get("enabled") is not False,
                        "account_summary": state.get("account_summary") if isinstance(state.get("account_summary"), dict) else None,
                        "config_source": "cli",
                        "external": True,
                        "disconnected": disconnected,
                    })
            bindings.extend(source_bindings)
            if placeholders and not source_bindings:
                bindings.append({
                    "source": source,
                    "connection_id": None,
                    "connector": factory(_ScopedStore(self.store, source, f"{source}-new")),
                    "configured": False,
                    "enabled": False,
                    "account_summary": None,
                    "config_source": None,
                    "external": False,
                    "disconnected": False,
                })
        return bindings

    def _inbox_bindings(self, *, placeholders: bool = False) -> list[dict[str, Any]]:
        if self.inbox_factories is None:
            bindings = []
            for connector in self.inbox_connectors.values():
                configured = connector.is_configured()
                bindings.append({
                    "source": connector.id,
                    "connection_id": None,
                    "connector": connector,
                    "configured": configured,
                    "enabled": configured,
                    "account_summary": None,
                    "config_source": "plugin" if configured else None,
                })
            return bindings
        if self.store is None:
            raise RuntimeError("Inbox connectors require a ConfigStore")
        bindings: list[dict[str, Any]] = []
        for source, factory in self.inbox_factories.items():
            records = self.store.connection_records(source)
            for record in records:
                connection_id = str(record.get("id") or "")
                connector = factory(_ScopedStore(self.store, source, connection_id))
                bindings.append({
                    "source": source,
                    "connection_id": connection_id,
                    "connector": connector,
                    "configured": connector.is_configured(),
                    "enabled": record.get("enabled") is not False,
                    "account_summary": record.get("account_summary") if isinstance(record.get("account_summary"), dict) else None,
                    "config_source": "plugin",
                    "external": False,
                    "disconnected": False,
                })
            if source == "multica":
                state = self.store.external_connection_state(source, "multica-cli")
                external_connector = factory(_ScopedStore(self.store, source, "multica-cli", external=True))
                if external_connector.is_configured():
                    disconnected = state.get("disconnected") is True
                    bindings.append({
                        "source": source,
                        "connection_id": "multica-cli",
                        "connector": external_connector,
                        "configured": True,
                        "enabled": not disconnected and state.get("enabled") is not False,
                        "account_summary": state.get("account_summary") if isinstance(state.get("account_summary"), dict) else None,
                        "config_source": "cli",
                        "external": True,
                        "disconnected": disconnected,
                    })
            if placeholders and not any(binding["source"] == source for binding in bindings):
                bindings.append({
                    "source": source,
                    "connection_id": None,
                    "connector": factory(_ScopedStore(self.store, source, f"{source}-new")),
                    "configured": False,
                    "enabled": False,
                    "account_summary": None,
                    "config_source": None,
                    "external": False,
                    "disconnected": False,
                })
        return bindings

    def connector(self, source: str, connection_id: str | None = None) -> TaskConnector:
        if self.factories is None:
            try:
                return self.connectors[source]
            except KeyError as exc:
                raise UnknownConnectorError(f"Unknown connector: {source}") from exc
        if source not in self.factories:
            raise UnknownConnectorError(f"Unknown connector: {source}")
        matching = [binding for binding in self._bindings() if binding["source"] == source]
        if connection_id is None and len(matching) > 1:
            raise AmbiguousConnectionError(f"{source} has multiple connections; connection_id is required")
        for binding in matching:
            if connection_id is None or binding["connection_id"] == connection_id:
                return binding["connector"]
        if connection_id is None:
            return self.connector_for_config(source)
        raise UnknownConnectorError(f"Unknown connection: {source}/{connection_id}")

    def connector_for_config(self, source: str) -> TaskConnector:
        if self.factories is None:
            return self.connector(source)
        if source not in self.factories or self.store is None:
            raise UnknownConnectorError(f"Unknown connector: {source}")
        return self.factories[source](_ScopedStore(self.store, source, f"{source}-new"))

    def inbox_connector(self, source: str, connection_id: str | None = None) -> InboxConnector:
        if self.inbox_factories is None:
            try:
                return self.inbox_connectors[source]
            except KeyError as exc:
                raise UnknownConnectorError(f"Unknown connector: {source}") from exc
        if source not in self.inbox_factories:
            raise UnknownConnectorError(f"Unknown connector: {source}")
        matching = [binding for binding in self._inbox_bindings() if binding["source"] == source]
        if connection_id is None and len(matching) > 1:
            raise AmbiguousConnectionError(f"{source} has multiple connections; connection_id is required")
        for binding in matching:
            if connection_id is None or binding["connection_id"] == connection_id:
                return binding["connector"]
        if connection_id is None:
            return self.inbox_connector_for_config(source)
        raise UnknownConnectorError(f"Unknown connection: {source}/{connection_id}")

    def inbox_connector_for_config(self, source: str) -> InboxConnector:
        if self.inbox_factories is None:
            return self.inbox_connector(source)
        if source not in self.inbox_factories or self.store is None:
            raise UnknownConnectorError(f"Unknown connector: {source}")
        return self.inbox_factories[source](_ScopedStore(self.store, source, f"{source}-new"))

    def connection_connector(self, source: str, connection_id: str | None = None) -> TaskConnector | InboxConnector:
        if (self.factories is not None and source in self.factories) or source in self.connectors:
            return self.connector(source, connection_id)
        return self.inbox_connector(source, connection_id)

    def _binding(self, source: str, connection_id: str) -> dict[str, Any]:
        for binding in self._bindings():
            if binding["source"] == source and binding["connection_id"] == connection_id:
                return binding
        raise UnknownConnectorError(f"Unknown connection: {source}/{connection_id}")

    def _inbox_binding(self, source: str, connection_id: str) -> dict[str, Any]:
        for binding in self._inbox_bindings():
            if binding["source"] == source and binding["connection_id"] == connection_id:
                return binding
        raise UnknownConnectorError(f"Unknown connection: {source}/{connection_id}")

    def _with_connection(self, task: Any, binding: dict[str, Any]) -> Any:
        connection_id = binding["connection_id"]
        if connection_id is None:
            return task
        name = self.connection_name(binding.get("account_summary"), connection_id)
        return task.model_copy(update={"connection_id": connection_id, "connection_name": name})

    async def connection_statuses(self) -> list[dict[str, Any]]:
        health_limit = asyncio.Semaphore(10)

        async def status(binding: dict[str, Any]) -> dict[str, Any]:
            connector = binding["connector"]
            configured = bool(binding["configured"])
            enabled = configured and bool(binding["enabled"])
            config_summary = getattr(connector, "config_summary", None)
            healthy = False
            error = None
            health_result: dict[str, Any] | None = None
            account_summary = binding.get("account_summary")
            if configured and enabled:
                try:
                    async with health_limit:
                        health_result = await connector.health()
                    healthy = True
                    account_summary = self.account_summary(binding["source"], health_result or {})
                    if self.store and account_summary != binding.get("account_summary"):
                        if binding["connection_id"] is None:
                            self.store.save_account_summary(binding["source"], account_summary)
                        elif binding["external"]:
                            state = self.store.external_connection_state(binding["source"], binding["connection_id"])
                            state["account_summary"] = account_summary
                            self.store.save_external_connection_state(binding["source"], binding["connection_id"], state)
                        else:
                            self.store.save_connection_summary(binding["source"], binding["connection_id"], account_summary)
                except Exception as exc:
                    error = str(exc)
            return {
                "id": binding["source"],
                "connection_id": binding["connection_id"],
                "display_name": connector.name,
                "connection_name": self.connection_name(account_summary, binding["connection_id"] or connector.name),
                "configured": configured,
                "enabled": enabled,
                "disconnected": bool(binding.get("disconnected")),
                "healthy": healthy,
                "error": error,
                "account_summary": account_summary,
                "supports_status_update": connector.supports_status_update,
                "config_source": binding["config_source"] if configured else None,
                "config_summary": (health_result or {}).get("config_summary") or (config_summary() if callable(config_summary) else None),
            }

        return list(await asyncio.gather(*(status(item) for item in self._bindings(placeholders=True))))

    async def inbox_connection_statuses(self) -> list[dict[str, Any]]:
        health_limit = asyncio.Semaphore(10)

        async def status(binding: dict[str, Any]) -> dict[str, Any]:
            connector = binding["connector"]
            configured = bool(binding["configured"])
            enabled = configured and bool(binding["enabled"])
            healthy = False
            error = None
            health_result: dict[str, Any] | None = None
            account_summary = binding.get("account_summary")
            if enabled:
                try:
                    async with health_limit:
                        health_result = await connector.health()
                    healthy = True
                    account_summary = self.account_summary(binding["source"], health_result or {})
                    if self.store and binding["connection_id"] and account_summary != binding.get("account_summary"):
                        if binding.get("external"):
                            state = self.store.external_connection_state(binding["source"], binding["connection_id"])
                            state["account_summary"] = account_summary
                            self.store.save_external_connection_state(binding["source"], binding["connection_id"], state)
                        else:
                            self.store.save_connection_summary(binding["source"], binding["connection_id"], account_summary)
                except Exception as exc:
                    error = str(exc)
            config_summary = getattr(connector, "config_summary", None)
            return {
                "id": binding["source"],
                "connection_id": binding["connection_id"],
                "display_name": connector.name,
                "connection_name": self.connection_name(account_summary, binding["connection_id"] or connector.name),
                "configured": configured,
                "enabled": enabled,
                "disconnected": bool(binding.get("disconnected")),
                "healthy": healthy,
                "error": error,
                "account_summary": account_summary,
                "supports_status_update": False,
                "supports_context": connector.supports_context,
                "supports_mark_read": connector.supports_mark_read,
                "supports_archive": connector.supports_archive,
                "supports_snooze": connector.supports_snooze,
                "read_scope": connector.read_scope,
                "archive_scope": connector.archive_scope,
                "snooze_scope": connector.snooze_scope,
                "config_source": binding["config_source"] if configured else None,
                "config_summary": (health_result or {}).get("config_summary") or (config_summary() if callable(config_summary) else None),
            }

        return list(await asyncio.gather(*(status(item) for item in self._inbox_bindings(placeholders=True))))

    async def all_connection_statuses(self) -> list[dict[str, Any]]:
        task_statuses, inbox_statuses = await asyncio.gather(self.connection_statuses(), self.inbox_connection_statuses())
        inbox_by_connection = {
            (item["id"], item.get("connection_id")): item
            for item in inbox_statuses
        }
        merged = []
        for item in task_statuses:
            inbox = inbox_by_connection.pop((item["id"], item.get("connection_id")), None)
            merged.append({
                **item,
                **({
                    "supports_context": inbox["supports_context"],
                    "supports_mark_read": inbox["supports_mark_read"],
                    "supports_archive": inbox["supports_archive"],
                    "supports_snooze": inbox["supports_snooze"],
                    "read_scope": inbox["read_scope"],
                    "archive_scope": inbox["archive_scope"],
                    "snooze_scope": inbox["snooze_scope"],
                } if inbox else {}),
            })
        return [*merged, *inbox_by_connection.values()]

    def provider_statuses(self, statuses: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if self.factories is None:
            return statuses
        result = []
        for source in self.factories:
            rows = [item for item in statuses if item["id"] == source]
            configured = [item for item in rows if item["configured"]]
            preferred = next((item for item in configured if str(item.get("connection_id") or "").endswith("-default")), None)
            preferred = preferred or next((item for item in configured if item.get("connection_id") == "multica-cli"), None)
            preferred = preferred or (configured[0] if configured else rows[0])
            result.append({**preferred, "connection_count": len(configured)})
        return result

    async def connector_statuses(self) -> list[dict[str, Any]]:
        statuses = await self.all_connection_statuses()
        return self.all_provider_statuses(statuses)

    def all_provider_statuses(self, statuses: list[dict[str, Any]]) -> list[dict[str, Any]]:
        task_sources = self.factories or self.connectors
        inbox_sources = self.inbox_factories or self.inbox_connectors
        task_statuses = [item for item in statuses if item["id"] in task_sources]
        inbox_only_sources = [source for source in inbox_sources if source not in task_sources]
        inbox_statuses = [item for item in statuses if item["id"] in inbox_only_sources]
        return [*self.provider_statuses(task_statuses), *self._provider_statuses_for(inbox_statuses, inbox_only_sources)]

    @staticmethod
    def _provider_statuses_for(statuses: list[dict[str, Any]], sources: Any) -> list[dict[str, Any]]:
        result = []
        for source in sources:
            rows = [item for item in statuses if item["id"] == source]
            if not rows:
                continue
            configured = [item for item in rows if item["configured"]]
            preferred = next((item for item in configured if str(item.get("connection_id") or "").endswith("-default")), None)
            preferred = preferred or (configured[0] if configured else rows[0])
            result.append({**preferred, "connection_count": len(configured)})
        return result

    async def list_tasks(self, limit: int = 100) -> dict[str, Any]:
        active = [item for item in self._bindings() if item["configured"] and item["enabled"]]
        poll_limit = asyncio.Semaphore(10)

        async def list_one(binding: dict[str, Any]):
            async with poll_limit:
                return await binding["connector"].list_tasks(min(limit, 100))

        results = await asyncio.gather(
            *(list_one(item) for item in active),
            return_exceptions=True,
        )
        tasks = []
        errors: dict[str, str] = {}
        for binding, result in zip(active, results):
            error_key = binding["source"] if binding["connection_id"] is None else f'{binding["source"]}:{binding["connection_id"]}'
            if isinstance(result, BaseException):
                errors[error_key] = str(result)
            else:
                tasks.extend(self._with_connection(task, binding) for task in result[:100])
        tasks.sort(
            key=lambda task: (
                task.updated_at,
                task.due_at or datetime.min.replace(tzinfo=timezone.utc),
            ),
            reverse=True,
        )
        return {
            "tasks": [task.model_dump(mode="json") for task in tasks],
            "sources": list(dict.fromkeys(item["source"] for item in active)),
            "connections": [item["connection_id"] for item in active if item["connection_id"]],
            "errors": errors,
            "refreshed_at": datetime.now(timezone.utc).isoformat(),
        }

    async def list_inbox(self, limit: int = 100) -> dict[str, Any]:
        active = [item for item in self._inbox_bindings() if item["configured"] and item["enabled"]]
        poll_limit = asyncio.Semaphore(10)

        async def list_one(binding: dict[str, Any]):
            async with poll_limit:
                return await binding["connector"].list_inbox(min(limit, 100))

        results = await asyncio.gather(*(list_one(item) for item in active), return_exceptions=True)
        items = []
        errors: dict[str, str] = {}
        for binding, result in zip(active, results):
            error_key = binding["source"] if binding["connection_id"] is None else f'{binding["source"]}:{binding["connection_id"]}'
            if isinstance(result, BaseException):
                errors[error_key] = str(result)
                continue
            for item in result[:100]:
                if not item.unread:
                    continue
                connection_id = binding["connection_id"]
                if connection_id is not None:
                    item = item.model_copy(update={
                        "connection_id": connection_id,
                        "connection_name": self.connection_name(binding.get("account_summary"), connection_id),
                    })
                items.append(item)
        items.sort(key=lambda item: item.created_at, reverse=True)
        items = items[:200]
        capabilities = {
            (binding["source"] if binding["connection_id"] is None else f'{binding["source"]}:{binding["connection_id"]}'): {
                "supports_context": binding["connector"].supports_context,
                "supports_mark_read": binding["connector"].supports_mark_read,
                "supports_archive": binding["connector"].supports_archive,
                "supports_snooze": binding["connector"].supports_snooze,
                "read_scope": binding["connector"].read_scope,
                "archive_scope": binding["connector"].archive_scope,
                "snooze_scope": binding["connector"].snooze_scope,
            }
            for binding in active
        }
        return {
            "items": [item.model_dump(mode="json") for item in items],
            "sources": list(dict.fromkeys(item["source"] for item in active)),
            "capabilities": capabilities,
            "errors": errors,
            "refreshed_at": datetime.now(timezone.utc).isoformat(),
        }

    def archive_inbox_local(self, source: str, connection_id: str, item_id: str) -> dict[str, Any]:
        connector = self.inbox_connector(source, connection_id)
        archive = getattr(connector, "archive_local", None)
        if not callable(archive):
            raise ValueError(f"{connector.name} does not support local archive state")
        return cast(dict[str, Any], archive(item_id))

    async def archive_inbox(self, source: str, connection_id: str, item_id: str) -> dict[str, Any]:
        connector = self.inbox_connector(source, connection_id)
        if connector.archive_scope == "native":
            return cast(dict[str, Any], await connector.archive(item_id))
        if connector.archive_scope == "local":
            return self.archive_inbox_local(source, connection_id, item_id)
        raise ValueError(f"{connector.name} does not support archive state")

    def snooze_inbox_local(self, source: str, connection_id: str, item_id: str, minutes: int) -> dict[str, Any]:
        connector = self.inbox_connector(source, connection_id)
        snooze = getattr(connector, "snooze_local", None)
        if not callable(snooze):
            raise ValueError(f"{connector.name} does not support local snooze state")
        return cast(dict[str, Any], snooze(item_id, minutes=minutes))

    async def mark_inbox_read(self, source: str, connection_id: str, item_id: str) -> dict[str, Any]:
        connector = self.inbox_connector(source, connection_id)
        if connector.read_scope == "native":
            return cast(dict[str, Any], await connector.mark_read(item_id, unread=False))
        if connector.read_scope == "local":
            mark_read = getattr(connector, "mark_read_local", None)
            if callable(mark_read):
                return cast(dict[str, Any], mark_read(item_id))
        raise ValueError(f"{connector.name} does not support read state")

    async def get_inbox_context(self, source: str, connection_id: str, item_id: str) -> Any:
        binding = self._inbox_binding(source, connection_id)
        connector = binding["connector"]
        if not connector.supports_context:
            raise ValueError(f"{connector.name} does not support Inbox context")
        context = await connector.get_inbox_context(item_id)
        if hasattr(context, "task"):
            return context.model_copy(update={"task": self._with_connection(context.task, binding)})
        return context

    async def get_task_context(self, source: str, connection_id: str, task_id: str) -> Any:
        binding = self._binding(source, connection_id)
        context = await binding["connector"].get_task_context(task_id)
        return context.model_copy(update={"task": self._with_connection(context.task, binding)})

    async def update_status(self, source: str, connection_id: str, task_id: str, status_id: str) -> Any:
        binding = self._binding(source, connection_id)
        task = await binding["connector"].update_status(task_id, status_id)
        return self._with_connection(task, binding)
