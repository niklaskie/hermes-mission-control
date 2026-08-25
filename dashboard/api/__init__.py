"""Mission Control namespaced FastAPI routes.

Hermes currently imports this ``__init__.py`` as a file module. Mark it as a
package before relative imports so the documented api/__init__.py layout works
without a Hermes Core change.
"""

from __future__ import annotations

import sys
import re
from pathlib import Path
from typing import Any, Literal

# Bootstrap package semantics for Hermes' spec_from_file_location loader.
__path__ = [str(Path(__file__).resolve().parent)]
if __spec__ is not None:
    __spec__.submodule_search_locations = list(__path__)
if __package__:
    sys.modules.setdefault(__package__, sys.modules[__name__])

from fastapi import APIRouter, Body, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from .config_store import ConfigStore
from .connectors.buzz import BuzzConnector
from .connectors.linear import LinearConnector
from .connectors.linear_inbox import LinearInboxConnector
from .connectors.multica import MulticaConnector
from .connectors.multica_inbox import MulticaInboxConnector
from .connectors.notion import NotionConnector
from .connectors.notion_inbox import NotionInboxConnector
from .errors import AmbiguousConnectionError, MissionControlError, UnknownConnectorError
from .models import TaskStatus
from .service import MissionControlService

router = APIRouter()
store = ConfigStore()
mission_control = MissionControlService({
    "multica": lambda scoped_store: MulticaConnector(store=scoped_store),
    "linear": lambda scoped_store: LinearConnector(scoped_store),
    "notion": lambda scoped_store: NotionConnector(scoped_store),
}, inbox_connectors={
    "buzz": lambda scoped_store: BuzzConnector(scoped_store),
    "linear": lambda scoped_store: LinearInboxConnector(scoped_store),
    "multica": lambda scoped_store: MulticaInboxConnector(scoped_store),
    "notion": lambda scoped_store: NotionInboxConnector(scoped_store),
}, store=store)


class RequestModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LinearConfig(RequestModel):
    token: str


class MulticaConfig(RequestModel):
    server_url: str
    workspace_id: str
    token: str


class NotionMapping(RequestModel):
    title: str
    status: str
    assignee: str = ""
    priority: str = ""
    due_at: str = ""
    closed_values: list[str]


class NotionConfig(RequestModel):
    token: str
    data_source_id: str
    mapping: NotionMapping


class NotionInspect(RequestModel):
    token: str
    data_source_id: str


class NotionDiscover(RequestModel):
    token: str


class BuzzConfig(RequestModel):
    channel_ids: list[str] = Field(min_length=1, max_length=100)
    event_types: list[Literal["mention", "reply"]] = Field(min_length=1, max_length=2)


class StatusUpdate(RequestModel):
    status_id: str


class EnabledUpdate(RequestModel):
    enabled: bool


class SnoozeUpdate(RequestModel):
    minutes: int = Field(ge=1, le=10080)


_SAFE_TASK_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,255}$")
_SAFE_CONNECTION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def _validate_task_id(task_id: str) -> None:
    if not _SAFE_TASK_ID.fullmatch(task_id):
        raise ValueError("Invalid task id")


def _validate_connection_id(connection_id: str) -> None:
    if not _SAFE_CONNECTION_ID.fullmatch(connection_id):
        raise ValueError("Invalid connection id")


def _http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, MissionControlError):
        return HTTPException(status_code=exc.status_code, detail=str(exc))
    if isinstance(exc, ValueError):
        return HTTPException(status_code=400, detail=str(exc))
    return HTTPException(status_code=500, detail="Mission Control request failed")


@router.get("/health")
async def health():
    connections = await mission_control.all_connection_statuses()
    return {
        "ok": any(item["healthy"] for item in connections),
        "connectors": mission_control.all_provider_statuses(connections),
        "connections": connections,
    }


@router.get("/connectors")
async def connectors():
    return {"connectors": await mission_control.connector_statuses()}


@router.get("/connections")
async def connections():
    return {"connections": await mission_control.all_connection_statuses()}


@router.put("/connectors/linear/config")
async def save_linear_config(request: LinearConfig):
    connector = mission_control.connector("linear")
    config = {"token": request.token}
    try:
        health_result = await connector.health(config)
        store.save_connection("linear", config, MissionControlService.account_summary("linear", health_result))
        return {"ok": True, "configured": True, "enabled": True}
    except Exception as exc:
        raise _http_error(exc) from exc


@router.put("/connectors/multica/config")
async def save_multica_config(request: MulticaConfig):
    connector = mission_control.connector("multica")
    config = request.model_dump()
    try:
        health_result = await connector.health(config)
        store.save_connection("multica", config, MissionControlService.account_summary("multica", health_result))
        return {"ok": True, "configured": True, "enabled": True}
    except Exception as exc:
        raise _http_error(exc) from exc


@router.put("/connectors/notion/config")
async def save_notion_config(request: NotionConfig):
    connector = mission_control.connector("notion")
    config = {"token": request.token, "data_source_id": request.data_source_id, "mapping": request.mapping.model_dump()}
    try:
        health_result = await connector.health(config)
        store.save_connection("notion", config, MissionControlService.account_summary("notion", health_result))
        return {"ok": True, "configured": True, "enabled": True}
    except Exception as exc:
        raise _http_error(exc) from exc


async def _create_connection(source: str, config: dict[str, Any]) -> dict[str, Any]:
    connector = mission_control.connector_for_config(source)
    health_result = await connector.health(config)
    summary = MissionControlService.account_summary(source, health_result)
    connection_id = store.create_connection(source, config, summary)
    return {"ok": True, "connection_id": connection_id, "configured": True, "enabled": True}


async def _update_connection(source: str, connection_id: str, config: dict[str, Any]) -> dict[str, Any]:
    _validate_connection_id(connection_id)
    if source == "multica" and connection_id == "multica-cli":
        raise ValueError("External Multica CLI access cannot be replaced here; add an API account instead")
    connector = mission_control.connector(source, connection_id)
    health_result = await connector.health(config)
    summary = MissionControlService.account_summary(source, health_result)
    enabled = store.update_connection(source, connection_id, config, summary)
    return {"ok": True, "connection_id": connection_id, "configured": True, "enabled": enabled}


async def _create_inbox_connection(source: str, config: dict[str, Any]) -> dict[str, Any]:
    connector = mission_control.inbox_connector_for_config(source)
    health_result = await connector.health(config)
    summary = MissionControlService.account_summary(source, health_result)
    connection_id = store.create_connection(source, config, summary)
    return {"ok": True, "connection_id": connection_id, "configured": True, "enabled": True}


async def _update_inbox_connection(source: str, connection_id: str, config: dict[str, Any]) -> dict[str, Any]:
    _validate_connection_id(connection_id)
    connector = mission_control.inbox_connector(source, connection_id)
    health_result = await connector.health(config)
    summary = MissionControlService.account_summary(source, health_result)
    enabled = store.update_connection(source, connection_id, config, summary)
    return {"ok": True, "connection_id": connection_id, "configured": True, "enabled": enabled}


@router.post("/connectors/linear/connections", status_code=201)
async def create_linear_connection(request: LinearConfig):
    try:
        return await _create_connection("linear", {"token": request.token})
    except Exception as exc:
        raise _http_error(exc) from exc


@router.put("/connectors/linear/connections/{connection_id}")
async def update_linear_connection(connection_id: str, request: LinearConfig):
    try:
        return await _update_connection("linear", connection_id, {"token": request.token})
    except Exception as exc:
        raise _http_error(exc) from exc


@router.post("/connectors/multica/connections", status_code=201)
async def create_multica_connection(request: MulticaConfig):
    try:
        return await _create_connection("multica", request.model_dump())
    except Exception as exc:
        raise _http_error(exc) from exc


@router.put("/connectors/multica/connections/{connection_id}")
async def update_multica_connection(connection_id: str, request: MulticaConfig):
    try:
        return await _update_connection("multica", connection_id, request.model_dump())
    except Exception as exc:
        raise _http_error(exc) from exc


@router.post("/connectors/notion/connections", status_code=201)
async def create_notion_connection(request: NotionConfig):
    config = {"token": request.token, "data_source_id": request.data_source_id, "mapping": request.mapping.model_dump()}
    try:
        return await _create_connection("notion", config)
    except Exception as exc:
        raise _http_error(exc) from exc


@router.put("/connectors/notion/connections/{connection_id}")
async def update_notion_connection(connection_id: str, request: NotionConfig):
    config = {"token": request.token, "data_source_id": request.data_source_id, "mapping": request.mapping.model_dump()}
    try:
        return await _update_connection("notion", connection_id, config)
    except Exception as exc:
        raise _http_error(exc) from exc


@router.get("/connectors/buzz/discover")
async def discover_buzz():
    try:
        return await mission_control.inbox_connector_for_config("buzz").discover()
    except Exception as exc:
        raise _http_error(exc) from exc


@router.post("/connectors/buzz/connections", status_code=201)
async def create_buzz_connection(request: BuzzConfig):
    try:
        return await _create_inbox_connection("buzz", request.model_dump())
    except Exception as exc:
        raise _http_error(exc) from exc


@router.put("/connectors/buzz/connections/{connection_id}")
async def update_buzz_connection(connection_id: str, request: BuzzConfig):
    try:
        return await _update_inbox_connection("buzz", connection_id, request.model_dump())
    except Exception as exc:
        raise _http_error(exc) from exc


@router.put("/connectors/{source}/connections/{connection_id}/enabled")
async def set_connection_enabled(source: str, connection_id: str, request: EnabledUpdate):
    try:
        _validate_connection_id(connection_id)
        mission_control.connection_connector(source, connection_id)
        if source == "multica" and connection_id == "multica-cli":
            store.set_external_connection_enabled(source, connection_id, request.enabled)
        else:
            store.set_connection_enabled(source, connection_id, request.enabled)
        return {"ok": True, "connection_id": connection_id, "configured": True, "enabled": request.enabled}
    except Exception as exc:
        raise _http_error(exc) from exc


@router.delete("/connectors/{source}/connections/{connection_id}")
async def delete_connection(source: str, connection_id: str):
    try:
        _validate_connection_id(connection_id)
        mission_control.connection_connector(source, connection_id)
        if source == "multica" and connection_id == "multica-cli":
            store.disconnect_external_connection(source, connection_id)
        else:
            store.delete_connection(source, connection_id)
        return {"ok": True, "connection_id": connection_id, "configured": False}
    except Exception as exc:
        raise _http_error(exc) from exc


@router.delete("/connectors/{source}/config")
async def delete_connector_config(source: str):
    if source not in {"multica", "linear", "notion"}:
        raise HTTPException(status_code=400, detail="This connector has no plugin-owned configuration")
    rows = store.connection_records(source)
    if len(rows) > 1:
        raise _http_error(AmbiguousConnectionError(f"{source} has multiple connections; connection_id is required"))
    if rows:
        store.delete_connection(source, str(rows[0]["id"]))
    elif source == "multica":
        store.disconnect_external_connector(source)
    else:
        store.delete_connector(source)
    return {"ok": True, "configured": False}


@router.put("/connectors/{source}/enabled")
async def set_connector_enabled(source: str, request: EnabledUpdate):
    try:
        connector = mission_control.connector(source)
        if not connector.is_configured():
            raise ValueError(f"{connector.name} is not configured")
        store.set_enabled(source, request.enabled)
        return {"ok": True, "configured": True, "enabled": request.enabled}
    except Exception as exc:
        raise _http_error(exc) from exc


@router.post("/connectors/notion/inspect")
async def inspect_notion(request: NotionInspect):
    connector = mission_control.connector_for_config("notion")
    try:
        return await connector.inspect_data_source(request.token, request.data_source_id)
    except Exception as exc:
        raise _http_error(exc) from exc


@router.post("/connectors/notion/discover")
async def discover_notion(request: NotionDiscover):
    connector = mission_control.connector_for_config("notion")
    try:
        return await connector.discover_data_sources(request.token)
    except Exception as exc:
        raise _http_error(exc) from exc


@router.post("/connectors/{source}/test")
async def test_connector(source: str, payload: dict[str, Any] | None = Body(default=None)):
    try:
        connector = mission_control.connector_for_config(source) if payload else mission_control.connector(source)
        override = None
        if payload:
            if source == "multica":
                override = {key: str(payload.get(key) or "") for key in ("server_url", "workspace_id", "token")}
            elif source == "linear":
                override = {"token": str(payload.get("token") or "")}
            elif source == "notion":
                mapping = payload.get("mapping")
                override = {"token": str(payload.get("token") or ""), "data_source_id": str(payload.get("data_source_id") or ""), "mapping": mapping if isinstance(mapping, dict) else {}}
        result = await connector.health(override)
        return {"ok": True, "result": result}
    except UnknownConnectorError as exc:
        raise _http_error(exc) from exc
    except Exception as exc:
        raise _http_error(exc) from exc


@router.get("/tasks")
async def list_tasks():
    try:
        return await mission_control.list_tasks(limit=100)
    except Exception as exc:
        raise _http_error(exc) from exc


@router.get("/inbox")
async def list_inbox():
    try:
        return await mission_control.list_inbox(limit=100)
    except Exception as exc:
        raise _http_error(exc) from exc


@router.get("/inbox/{source}/{connection_id}/{item_id}/context")
async def inbox_context(source: str, connection_id: str, item_id: str):
    try:
        _validate_connection_id(connection_id)
        _validate_task_id(item_id)
        context = await mission_control.get_inbox_context(source, connection_id, item_id)
        return context.model_dump(mode="json") if hasattr(context, "model_dump") else context
    except Exception as exc:
        raise _http_error(exc) from exc


@router.post("/inbox/{source}/{connection_id}/{item_id}/read")
async def mark_inbox_read(source: str, connection_id: str, item_id: str):
    try:
        _validate_connection_id(connection_id)
        _validate_task_id(item_id)
        return await mission_control.mark_inbox_read(source, connection_id, item_id)
    except Exception as exc:
        raise _http_error(exc) from exc


@router.post("/inbox/{source}/{connection_id}/{item_id}/archive")
async def archive_inbox_local(source: str, connection_id: str, item_id: str):
    try:
        _validate_connection_id(connection_id)
        _validate_task_id(item_id)
        return await mission_control.archive_inbox(source, connection_id, item_id)
    except Exception as exc:
        raise _http_error(exc) from exc


@router.post("/inbox/{source}/{connection_id}/{item_id}/snooze")
async def snooze_inbox_local(source: str, connection_id: str, item_id: str, request: SnoozeUpdate):
    try:
        _validate_connection_id(connection_id)
        _validate_task_id(item_id)
        return mission_control.snooze_inbox_local(source, connection_id, item_id, request.minutes)
    except Exception as exc:
        raise _http_error(exc) from exc


@router.get("/tasks/{source}/{connection_id}/{task_id}/context")
async def connection_task_context(source: str, connection_id: str, task_id: str):
    try:
        _validate_connection_id(connection_id)
        _validate_task_id(task_id)
        context = await mission_control.get_task_context(source, connection_id, task_id)
        return context.model_dump(mode="json")
    except Exception as exc:
        raise _http_error(exc) from exc


@router.post("/tasks/{source}/{connection_id}/{task_id}/status")
async def update_connection_task_status(source: str, connection_id: str, task_id: str, request: StatusUpdate):
    try:
        _validate_connection_id(connection_id)
        _validate_task_id(task_id)
        TaskStatus(id=request.status_id, label=request.status_id, category="unknown")
        task = await mission_control.update_status(source, connection_id, task_id, request.status_id)
        return task.model_dump(mode="json")
    except Exception as exc:
        raise _http_error(exc) from exc


@router.get("/tasks/{source}/{task_id}/context")
async def task_context(source: str, task_id: str):
    try:
        _validate_task_id(task_id)
        context = await mission_control.connector(source).get_task_context(task_id)
        return context.model_dump(mode="json")
    except Exception as exc:
        raise _http_error(exc) from exc


@router.post("/tasks/{source}/{task_id}/status")
async def update_task_status(source: str, task_id: str, request: StatusUpdate):
    try:
        _validate_task_id(task_id)
        TaskStatus(id=request.status_id, label=request.status_id, category="unknown")
        task = await mission_control.connector(source).update_status(task_id, request.status_id)
        return task.model_dump(mode="json")
    except Exception as exc:
        raise _http_error(exc) from exc
