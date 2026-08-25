"""Read-only Buzz inbox connector backed by the native Buzz CLI."""

from __future__ import annotations

import asyncio
import json
import math
import os
import re
import shutil
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable
from urllib.parse import urlencode, urlparse

from hermes_constants import get_hermes_home

from .base import InboxConnector
from ..models import EntityRef, NormalizedInboxItem, PersonRef

_EVENT_ID = re.compile(r"^[0-9a-f]{64}$")
_CHANNEL_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_ALLOWED_EVENTS = frozenset({"mention", "reply"})


class BuzzConnector(InboxConnector):
    id = "buzz"
    name = "Buzz"
    supports_context = True
    supports_mark_read = True
    read_scope = "native"
    archive_scope = "local"
    snooze_scope = "local"
    supports_archive = False
    supports_snooze = False

    def __init__(
        self,
        store: Any,
        *,
        binary: Path | None = None,
        env_path: Path | None = None,
        runner: Callable[[list[str]], Awaitable[Any]] | None = None,
        state_path: Path | None = None,
    ):
        self.store = store
        configured_binary = os.environ.get("MISSION_CONTROL_BUZZ_CLI")
        discovered_binary = shutil.which("buzz")
        self.binary = binary or (
            Path(configured_binary).expanduser()
            if configured_binary
            else Path(discovered_binary) if discovered_binary else Path.home() / ".local" / "bin" / "buzz"
        )
        configured_env = os.environ.get("MISSION_CONTROL_BUZZ_ENV_FILE")
        self.env_path = env_path or (Path(configured_env).expanduser() if configured_env else None)
        self.runner = runner
        connection_id = str(getattr(store, "connection_id", "buzz"))
        self.state_path = state_path if state_path is not None else (
            None if runner is not None else get_hermes_home() / "mission-control" / "inbox-state" / f"{connection_id}.json"
        )
        self._memory_state: dict[str, dict[str, float]] = {"archived": {}, "native_read": {}, "snoozed_until": {}}

    def _config(self, override: dict[str, Any] | None = None) -> dict[str, Any]:
        return dict(override if override is not None else self.store.connector(self.id))

    @staticmethod
    def _validated_config(config: dict[str, Any]) -> tuple[list[str], set[str]]:
        channel_ids = config.get("channel_ids")
        event_types = config.get("event_types")
        if not isinstance(channel_ids, list) or not channel_ids:
            raise ValueError("Select at least one Buzz channel")
        if not isinstance(event_types, list) or not event_types:
            raise ValueError("Select at least one Buzz event type")
        if any(not isinstance(value, str) or not _CHANNEL_ID.fullmatch(value) for value in channel_ids):
            raise ValueError("Buzz channel selection is invalid")
        if len(set(channel_ids)) != len(channel_ids):
            raise ValueError("Buzz channel selection contains duplicates")
        selected_events = set(event_types)
        if len(selected_events) != len(event_types) or not selected_events.issubset(_ALLOWED_EVENTS):
            raise ValueError("Buzz event selection supports only mentions and direct replies")
        return list(channel_ids), selected_events

    def is_configured(self) -> bool:
        try:
            self._validated_config(self._config())
            return True
        except ValueError:
            return False

    def _load_env(self) -> dict[str, str]:
        if not self.binary.exists():
            raise RuntimeError("Buzz CLI is not installed")
        env = os.environ.copy()
        if self.env_path is not None:
            try:
                lines = self.env_path.read_text(encoding="utf-8").splitlines()
            except OSError as exc:
                raise RuntimeError("Buzz CLI authentication file is unavailable") from exc
            for raw in lines:
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                value = value.strip()
                if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
                    value = value[1:-1]
                key = key.strip()
                if key.startswith("BUZZ_"):
                    env[key] = value
        if not env.get("BUZZ_PRIVATE_KEY") or not env.get("BUZZ_RELAY_URL"):
            raise RuntimeError("Buzz CLI authentication is incomplete")
        return env

    async def _run_cli(self, args: list[str]) -> Any:
        if self.runner is not None:
            return await self.runner(args)
        proc = await asyncio.create_subprocess_exec(
            str(self.binary),
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=self._load_env(),
        )
        try:
            stdout, _stderr = await asyncio.wait_for(proc.communicate(), timeout=25)
        except asyncio.TimeoutError as exc:
            proc.kill()
            await proc.communicate()
            raise RuntimeError("Buzz request timed out") from exc
        if proc.returncode != 0:
            raise RuntimeError("Buzz request failed")
        try:
            return json.loads(stdout.decode("utf-8"))
        except json.JSONDecodeError as exc:
            raise RuntimeError("Buzz returned invalid JSON") from exc

    @staticmethod
    def _items(payload: Any) -> list[dict[str, Any]]:
        if isinstance(payload, dict):
            return [payload]
        return [item for item in payload if isinstance(item, dict)] if isinstance(payload, list) else []

    async def _identity(self) -> dict[str, str]:
        rows = self._items(await self._run_cli(["users", "get"]))
        if not rows:
            raise RuntimeError("Buzz identity could not be resolved")
        row = rows[0]
        pubkey = str(row.get("pubkey") or "")
        if not _EVENT_ID.fullmatch(pubkey):
            raise RuntimeError("Buzz identity returned an invalid public key")
        return {"id": pubkey, "name": str(row.get("display_name") or row.get("name") or pubkey[:8])}

    async def _channels(self) -> list[dict[str, str]]:
        rows = self._items(await self._run_cli(["channels", "list", "--member"]))
        channels = []
        for row in rows:
            channel_id = str(row.get("channel_id") or "")
            if not channel_id or not _CHANNEL_ID.fullmatch(channel_id):
                continue
            channels.append({"id": channel_id, "name": str(row.get("name") or channel_id)[:200]})
        return channels

    def _relay_url(self) -> str:
        if self.runner is not None:
            return "https://buzz.example"
        relay = self._load_env()["BUZZ_RELAY_URL"].rstrip("/")
        parsed = urlparse(relay)
        if parsed.scheme != "https" and not (parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1", "::1"}):
            raise RuntimeError("Buzz relay URL must use HTTPS or loopback HTTP")
        return relay

    async def discover(self) -> dict[str, Any]:
        identity, channels = await asyncio.gather(self._identity(), self._channels())
        relay = self._relay_url()
        return {
            "identity": identity,
            "workspace": {"id": relay, "name": urlparse(relay).netloc or relay},
            "channels": channels,
        }

    async def health(self, config_override: dict[str, Any] | None = None) -> dict[str, Any]:
        channel_ids, event_types = self._validated_config(self._config(config_override))
        discovery = await self.discover()
        by_id = {item["id"]: item for item in discovery["channels"]}
        missing = [channel_id for channel_id in channel_ids if channel_id not in by_id]
        if missing:
            raise ValueError("One or more selected Buzz channels are not accessible")
        return {
            "ok": True,
            "identity": discovery["identity"],
            "workspace": discovery["workspace"],
            "config_summary": {
                "channel_ids": channel_ids,
                "channels": [by_id[channel_id] for channel_id in channel_ids],
                "event_types": sorted(event_types),
            },
        }

    def config_summary(self) -> dict[str, Any] | None:
        try:
            channel_ids, event_types = self._validated_config(self._config())
        except ValueError:
            return None
        return {"channel_ids": channel_ids, "event_types": sorted(event_types)}

    @staticmethod
    def _tags(event: dict[str, Any], name: str) -> list[list[Any]]:
        return [tag for tag in event.get("tags", []) if isinstance(tag, list) and len(tag) >= 2 and tag[0] == name]

    @classmethod
    def _channel_id(cls, event: dict[str, Any]) -> str:
        tags = cls._tags(event, "h")
        return str(tags[0][1]) if tags else ""

    @classmethod
    def _root_id(cls, event: dict[str, Any]) -> str:
        tags = cls._tags(event, "e")
        root = next((tag for tag in tags if len(tag) >= 4 and tag[3] == "root"), None)
        if root:
            return str(root[1])
        reply = next((tag for tag in tags if len(tag) < 4 or tag[3] == "reply"), None)
        return str(reply[1]) if reply else str(event.get("id") or "")

    @classmethod
    def _kind(cls, event: dict[str, Any], identity_id: str) -> str | None:
        if int(event.get("kind") or 0) != 9 or str(event.get("pubkey") or "") == identity_id:
            return None
        mentioned = {str(tag[1]) for tag in cls._tags(event, "p")}
        if identity_id not in mentioned:
            return None
        return "reply" if cls._tags(event, "e") else "mention"

    async def _profiles(self, pubkeys: set[str]) -> dict[str, dict[str, Any]]:
        clean = sorted(value for value in pubkeys if _EVENT_ID.fullmatch(value))
        if not clean:
            return {}
        args = ["users", "get"]
        for pubkey in clean:
            args.extend(["--pubkey", pubkey])
        rows = self._items(await self._run_cli(args))
        return {
            str(row.get("pubkey")): {
                "name": str(row.get("display_name") or row.get("name") or str(row.get("pubkey") or "")[:8]),
                "avatar_url": row.get("picture") or row.get("avatar_url"),
            }
            for row in rows
            if _EVENT_ID.fullmatch(str(row.get("pubkey") or ""))
        }

    def _source_url(self, channel_id: str, event_id: str, root_id: str) -> str:
        query = {"channel": channel_id, "id": event_id}
        if root_id != event_id:
            query["thread"] = root_id
        return f"buzz://message?{urlencode(query)}"

    def _load_state(self) -> dict[str, dict[str, float]]:
        if self.state_path is None:
            return {key: dict(value) for key, value in self._memory_state.items()}
        try:
            payload = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (FileNotFoundError, OSError, json.JSONDecodeError):
            return {"archived": {}, "native_read": {}, "snoozed_until": {}}
        def timestamps(value: Any) -> dict[str, float]:
            if not isinstance(value, dict):
                return {}
            result = {}
            for item_id, timestamp in value.items():
                if not _EVENT_ID.fullmatch(str(item_id)) or isinstance(timestamp, bool) or not isinstance(timestamp, (int, float)):
                    continue
                numeric = float(timestamp)
                if math.isfinite(numeric):
                    result[str(item_id)] = numeric
            return result

        return {
            "archived": timestamps(payload.get("archived")),
            "native_read": timestamps(payload.get("native_read")),
            "snoozed_until": timestamps(payload.get("snoozed_until")),
        }

    def _write_state(self, state: dict[str, dict[str, float]]) -> None:
        if self.state_path is None:
            self._memory_state = {key: dict(value) for key, value in state.items()}
            return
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
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

    @staticmethod
    def _validated_event_id(item_id: str) -> str:
        if not _EVENT_ID.fullmatch(item_id):
            raise ValueError("Invalid Buzz event id")
        return item_id

    def archive_local(self, item_id: str) -> dict[str, Any]:
        item_id = self._validated_event_id(item_id)
        state = self._load_state()
        state["archived"][item_id] = time.time()
        state["snoozed_until"].pop(item_id, None)
        self._write_state(state)
        return {"ok": True, "id": item_id, "state": "archived", "scope": "mission-control-local"}

    def snooze_local(self, item_id: str, *, minutes: int = 60) -> dict[str, Any]:
        item_id = self._validated_event_id(item_id)
        if minutes < 1 or minutes > 10080:
            raise ValueError("Snooze must be between 1 minute and 7 days")
        state = self._load_state()
        until = time.time() + minutes * 60
        state["snoozed_until"][item_id] = until
        self._write_state(state)
        return {"ok": True, "id": item_id, "state": "snoozed", "until": until, "scope": "mission-control-local"}

    async def mark_read(self, item_id: str, *, unread: bool) -> dict[str, Any]:
        item_id = self._validated_event_id(item_id)
        if unread:
            raise ValueError("Buzz CLI supports marking messages read, not unread")
        result = await self._run_cli(["messages", "mark-read", "--event", item_id])
        if (
            not isinstance(result, dict)
            or result.get("accepted") is not True
            or result.get("id") != item_id
            or result.get("state") != "read"
            or result.get("scope") != "buzz-native"
        ):
            raise RuntimeError("Buzz did not confirm native read state")
        state = self._load_state()
        state["native_read"][item_id] = time.time()
        state["snoozed_until"].pop(item_id, None)
        self._write_state(state)
        return result

    async def list_inbox(self, limit: int = 100) -> list[NormalizedInboxItem]:
        channel_ids, event_types = self._validated_config(self._config())
        identity, channels, payload, read_state = await asyncio.gather(
            self._identity(),
            self._channels(),
            self._run_cli(["feed", "get", "--types", "mentions", "--limit", str(min(max(limit, 1), 50))]),
            self._run_cli(["messages", "read-state"]),
        )
        channel_names = {item["id"]: item["name"] for item in channels}
        selected_channels = set(channel_ids)
        state = self._load_state()
        read_contexts = read_state.get("contexts", {}) if isinstance(read_state, dict) else {}
        if not isinstance(read_contexts, dict):
            raise RuntimeError("Buzz read-state response is invalid")
        now = time.time()
        candidates: list[tuple[dict[str, Any], str]] = []
        for event in self._items(payload):
            event_id = str(event.get("id") or "")
            channel_id = self._channel_id(event)
            kind = self._kind(event, identity["id"])
            if not _EVENT_ID.fullmatch(event_id) or channel_id not in selected_channels or kind not in event_types:
                continue
            created_at = int(event.get("created_at") or 0)
            read_at = max(
                int(read_contexts.get(f"msg:{event_id}") or 0),
                int(read_contexts.get(channel_id) or 0),
            )
            if (
                event_id in state["archived"]
                or event_id in state["native_read"]
                or float(state["snoozed_until"].get(event_id, 0)) > now
                or read_at >= created_at
            ):
                continue
            candidates.append((event, kind))
        profiles = await self._profiles({str(event.get("pubkey") or "") for event, _kind in candidates})
        items = []
        for event, kind in candidates:
            event_id = str(event["id"])
            channel_id = self._channel_id(event)
            root_id = self._root_id(event)
            pubkey = str(event.get("pubkey") or "")
            profile = profiles.get(pubkey, {})
            actor_name = str(profile.get("name") or pubkey[:8] or "Unknown")
            items.append(NormalizedInboxItem(
                source="buzz",
                id=event_id,
                kind=kind,
                title=f"{'Reply' if kind == 'reply' else 'Mention'} from {actor_name}",
                preview=str(event.get("content") or "")[:2000] or None,
                actor=PersonRef(id=pubkey, name=actor_name, avatar_url=profile.get("avatar_url")),
                container=EntityRef(id=channel_id, name=channel_names.get(channel_id, channel_id)),
                created_at=datetime.fromtimestamp(int(event.get("created_at") or 0), tz=timezone.utc),
                unread=True,
                source_url=self._source_url(channel_id, event_id, root_id),
                context_capability="attach",
            ))
        items.sort(key=lambda item: item.created_at, reverse=True)
        return items[:limit]

    async def get_inbox_context(self, item_id: str) -> Any:
        if not _EVENT_ID.fullmatch(item_id):
            raise ValueError("Invalid Buzz event id")
        events = self._items(await self._run_cli(["feed", "get", "--types", "mentions", "--limit", "50"]))
        event = next((value for value in events if str(value.get("id") or "") == item_id), None)
        if event is None:
            raise ValueError("Buzz event is no longer in the recent feed")
        channel_id = self._channel_id(event)
        root_id = self._root_id(event)
        messages = self._items(await self._run_cli(["messages", "thread", "--channel", channel_id, "--event", root_id]))
        return {"event": event, "messages": messages or [event], "source_url": self._source_url(channel_id, item_id, root_id)}
