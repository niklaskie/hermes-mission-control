"""Safe, profile-scoped connector configuration storage."""

from __future__ import annotations

import json
import os
import re
import tempfile
import uuid
from pathlib import Path
from typing import Any

from hermes_constants import get_hermes_home

from .errors import ConfigError

_STATE_KEY = "_connector_state"
_VERSION_KEY = "schema_version"
_CONNECTIONS_KEY = "connections"
_EXTERNAL_KEY = "external_connections"
_SCHEMA_VERSION = 2
_SOURCES = ("multica", "linear", "notion", "buzz")
_SAFE_CONNECTION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_RESERVED_CONNECTION_IDS = {"multica-cli"}


class ConfigStore:
    def __init__(self, path: Path | None = None):
        self.path = path or get_hermes_home() / "mission-control" / "config.json"

    def load(self) -> dict[str, Any]:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, json.JSONDecodeError) as exc:
            raise ConfigError("Mission Control configuration is corrupt and was not changed") from exc
        if not isinstance(raw, dict):
            raise ConfigError("Mission Control configuration must be a JSON object")
        return raw

    @staticmethod
    def _validate_source(source: str) -> None:
        if source not in _SOURCES:
            raise ValueError(f"Unknown connector: {source}")

    @staticmethod
    def _validate_connection_id(connection_id: str) -> None:
        if not _SAFE_CONNECTION_ID.fullmatch(connection_id):
            raise ValueError("Invalid connection id")

    @classmethod
    def _as_v2(cls, raw: dict[str, Any]) -> dict[str, Any]:
        if raw.get(_VERSION_KEY) == _SCHEMA_VERSION:
            stored_connections = raw.get(_CONNECTIONS_KEY)
            stored_external = raw.get(_EXTERNAL_KEY)
            if not isinstance(stored_connections, dict) or not isinstance(stored_external, dict):
                raise ConfigError("Mission Control connection configuration is corrupt")
            for source, rows in stored_connections.items():
                if source not in _SOURCES or not isinstance(rows, list):
                    raise ConfigError("Mission Control connection configuration is corrupt")
                seen: set[str] = set()
                for item in rows:
                    if not isinstance(item, dict):
                        raise ConfigError(f"Mission Control {source} connection is corrupt")
                    connection_id = item.get("id")
                    config = item.get("config")
                    if not isinstance(connection_id, str) or not _SAFE_CONNECTION_ID.fullmatch(connection_id) or connection_id in seen:
                        raise ConfigError(f"Mission Control {source} connection id is corrupt")
                    if item.get("config_source") != "plugin" or not isinstance(config, dict) or not isinstance(item.get("enabled"), bool):
                        raise ConfigError(f"Mission Control {source} connection is corrupt")
                    if "account_summary" in item and not isinstance(item["account_summary"], dict):
                        raise ConfigError(f"Mission Control {source} account summary is corrupt")
                    seen.add(connection_id)
            for source, states in stored_external.items():
                if source not in _SOURCES or not isinstance(states, dict):
                    raise ConfigError("Mission Control external connection configuration is corrupt")
                for connection_id, state in states.items():
                    if not isinstance(connection_id, str) or not _SAFE_CONNECTION_ID.fullmatch(connection_id) or not isinstance(state, dict):
                        raise ConfigError("Mission Control external connection state is corrupt")
                    if "enabled" in state and not isinstance(state["enabled"], bool):
                        raise ConfigError("Mission Control external enabled state is corrupt")
                    if "disconnected" in state and not isinstance(state["disconnected"], bool):
                        raise ConfigError("Mission Control external disconnected state is corrupt")
                    if "account_summary" in state and not isinstance(state["account_summary"], dict):
                        raise ConfigError("Mission Control external account summary is corrupt")
            return raw

        states = raw.get(_STATE_KEY, {})
        states = states if isinstance(states, dict) else {}
        connections: dict[str, list[dict[str, Any]]] = {}
        external: dict[str, dict[str, dict[str, Any]]] = {}
        for source in _SOURCES:
            config = raw.get(source)
            state = states.get(source, {})
            state = state if isinstance(state, dict) else {}
            if isinstance(config, dict) and config:
                record = {
                    "id": f"{source}-default",
                    "enabled": state.get("enabled") is not False,
                    "config_source": "plugin",
                    "config": dict(config),
                }
                summary = state.get("account_summary")
                if isinstance(summary, dict):
                    record["account_summary"] = dict(summary)
                connections[source] = [record]
            elif source == "multica" and state:
                external[source] = {
                    "multica-cli": {
                        "enabled": state.get("enabled") is not False,
                        "disconnected": state.get("disconnected") is True,
                        **({"account_summary": dict(state["account_summary"])} if isinstance(state.get("account_summary"), dict) else {}),
                    }
                }
        return {
            _VERSION_KEY: _SCHEMA_VERSION,
            _CONNECTIONS_KEY: connections,
            _EXTERNAL_KEY: external,
        }

    def migrate_legacy(self) -> None:
        raw = self.load()
        if raw.get(_VERSION_KEY) == _SCHEMA_VERSION:
            self._as_v2(raw)
            return
        self._write(self._as_v2(raw))

    def _data(self) -> dict[str, Any]:
        return self._as_v2(self.load())

    def connection_records(self, source: str) -> list[dict[str, Any]]:
        self._validate_source(source)
        rows = self._data()[_CONNECTIONS_KEY].get(source, [])
        if not isinstance(rows, list):
            raise ConfigError(f"Mission Control {source} connections are corrupt")
        return [dict(item) for item in rows if isinstance(item, dict)]

    def connection(self, source: str, connection_id: str) -> dict[str, Any]:
        self._validate_connection_id(connection_id)
        for item in self.connection_records(source):
            if item.get("id") == connection_id:
                config = item.get("config")
                return dict(config) if isinstance(config, dict) else {}
        return {}

    def connector(self, source: str, connection_id: str | None = None) -> dict[str, Any]:
        rows = self.connection_records(source)
        if connection_id is None:
            return dict(rows[0].get("config") or {}) if rows else {}
        return self.connection(source, connection_id)

    def create_connection(
        self,
        source: str,
        config: dict[str, Any],
        account_summary: dict[str, Any],
        *,
        connection_id: str | None = None,
    ) -> str:
        self._validate_source(source)
        connection_id = connection_id or f"{source}-{uuid.uuid4().hex[:12]}"
        self._validate_connection_id(connection_id)
        if connection_id in _RESERVED_CONNECTION_IDS:
            raise ValueError("Connection id is reserved")
        data = self._data()
        rows = data[_CONNECTIONS_KEY].setdefault(source, [])
        if any(isinstance(item, dict) and item.get("id") == connection_id for item in rows):
            raise ValueError("Connection id already exists")
        rows.append({
            "id": connection_id,
            "enabled": True,
            "config_source": "plugin",
            "config": dict(config),
            "account_summary": dict(account_summary),
        })
        self._write(data)
        return connection_id

    def update_connection(
        self,
        source: str,
        connection_id: str,
        config: dict[str, Any],
        account_summary: dict[str, Any],
    ) -> bool:
        self._validate_source(source)
        self._validate_connection_id(connection_id)
        data = self._data()
        for item in data[_CONNECTIONS_KEY].get(source, []):
            if isinstance(item, dict) and item.get("id") == connection_id:
                item["config"] = dict(config)
                item["account_summary"] = dict(account_summary)
                enabled = item.get("enabled") is not False
                self._write(data)
                return enabled
        raise ValueError("Connection was not found")

    def set_connection_enabled(self, source: str, connection_id: str, enabled: bool) -> None:
        self._update_connection_field(source, connection_id, "enabled", bool(enabled))

    def save_connection_summary(self, source: str, connection_id: str, summary: dict[str, Any]) -> None:
        self._update_connection_field(source, connection_id, "account_summary", dict(summary))

    def _update_connection_field(self, source: str, connection_id: str, key: str, value: Any) -> None:
        self._validate_source(source)
        self._validate_connection_id(connection_id)
        data = self._data()
        for item in data[_CONNECTIONS_KEY].get(source, []):
            if isinstance(item, dict) and item.get("id") == connection_id:
                item[key] = value
                self._write(data)
                return
        raise ValueError("Connection was not found")

    def delete_connection(self, source: str, connection_id: str) -> None:
        self._validate_source(source)
        self._validate_connection_id(connection_id)
        data = self._data()
        rows = data[_CONNECTIONS_KEY].get(source, [])
        kept = [item for item in rows if not (isinstance(item, dict) and item.get("id") == connection_id)]
        if len(kept) == len(rows):
            raise ValueError("Connection was not found")
        if kept:
            data[_CONNECTIONS_KEY][source] = kept
        else:
            data[_CONNECTIONS_KEY].pop(source, None)
        self._write(data)

    def external_connection_state(self, source: str, connection_id: str) -> dict[str, Any]:
        self._validate_source(source)
        self._validate_connection_id(connection_id)
        source_states = self._data()[_EXTERNAL_KEY].get(source, {})
        state = source_states.get(connection_id, {}) if isinstance(source_states, dict) else {}
        return dict(state) if isinstance(state, dict) else {}

    def save_external_connection_state(self, source: str, connection_id: str, state: dict[str, Any]) -> None:
        self._validate_source(source)
        self._validate_connection_id(connection_id)
        data = self._data()
        data[_EXTERNAL_KEY].setdefault(source, {})[connection_id] = dict(state)
        self._write(data)

    def set_external_connection_enabled(self, source: str, connection_id: str, enabled: bool) -> None:
        state = self.external_connection_state(source, connection_id)
        state["enabled"] = bool(enabled)
        if enabled:
            state["disconnected"] = False
        self.save_external_connection_state(source, connection_id, state)

    def disconnect_external_connection(self, source: str, connection_id: str) -> None:
        state = self.external_connection_state(source, connection_id)
        state.update({"enabled": False, "disconnected": True})
        self.save_external_connection_state(source, connection_id, state)

    # Compatibility helpers for the pre-multi-account routes and connector tests.
    def save_connector(self, source: str, config: dict[str, Any]) -> None:
        rows = self.connection_records(source)
        if rows:
            summary = rows[0].get("account_summary") or {}
            self.update_connection(source, str(rows[0]["id"]), config, summary)
        else:
            self.create_connection(source, config, {}, connection_id=f"{source}-default")

    def save_connection(self, source: str, config: dict[str, Any], account_summary: dict[str, Any]) -> None:
        rows = self.connection_records(source)
        if rows:
            self.update_connection(source, str(rows[0]["id"]), config, account_summary)
        else:
            self.create_connection(source, config, account_summary, connection_id=f"{source}-default")

    def delete_connector(self, source: str) -> None:
        data = self._data()
        data[_CONNECTIONS_KEY].pop(source, None)
        self._write(data)

    def disconnect_external_connector(self, source: str) -> None:
        data = self._data()
        data[_CONNECTIONS_KEY].pop(source, None)
        data[_EXTERNAL_KEY].setdefault(source, {})["multica-cli"] = {"enabled": False, "disconnected": True}
        self._write(data)

    def connector_state(self, source: str) -> dict[str, Any]:
        rows = self.connection_records(source)
        if rows:
            return {key: rows[0][key] for key in ("enabled", "account_summary") if key in rows[0]}
        if source == "multica":
            return self.external_connection_state(source, "multica-cli")
        return {}

    def is_enabled(self, source: str) -> bool:
        return self.connector_state(source).get("enabled") is not False

    def is_disconnected(self, source: str) -> bool:
        return self.connector_state(source).get("disconnected") is True

    def set_enabled(self, source: str, enabled: bool) -> None:
        rows = self.connection_records(source)
        if rows:
            self.set_connection_enabled(source, str(rows[0]["id"]), enabled)
            return
        if source != "multica":
            raise ValueError("Connection was not found")
        state = self.external_connection_state(source, "multica-cli")
        state["enabled"] = bool(enabled)
        self.save_external_connection_state(source, "multica-cli", state)

    def save_account_summary(self, source: str, summary: dict[str, Any]) -> None:
        rows = self.connection_records(source)
        if rows:
            self.save_connection_summary(source, str(rows[0]["id"]), summary)
            return
        if source != "multica":
            raise ValueError("Connection was not found")
        state = self.external_connection_state(source, "multica-cli")
        state["account_summary"] = dict(summary)
        self.save_external_connection_state(source, "multica-cli", state)

    def redacted(self) -> dict[str, dict[str, bool]]:
        return {
            source: {"configured": bool(self.connection_records(source))}
            for source in _SOURCES
            if self.connection_records(source)
        }

    def _write(self, data: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if os.name == "posix":
            os.chmod(self.path.parent, 0o700)
        fd, tmp_name = tempfile.mkstemp(prefix=f".{self.path.name}.", dir=self.path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(data, handle, indent=2, sort_keys=True)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            if os.name == "posix":
                os.chmod(tmp_name, 0o600)
            os.replace(tmp_name, self.path)
            if os.name == "posix":
                os.chmod(self.path, 0o600)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
