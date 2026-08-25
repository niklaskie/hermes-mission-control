"""Connector interface."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from ..models import NormalizedInboxItem, NormalizedTask, TaskContext


class TaskConnector(ABC):
    id: str
    name: str
    supports_status_update = True

    @abstractmethod
    def is_configured(self) -> bool: ...

    @abstractmethod
    async def health(self, config_override: dict[str, Any] | None = None) -> dict[str, Any]: ...

    @abstractmethod
    async def list_tasks(self, limit: int = 100) -> list[NormalizedTask]: ...

    @abstractmethod
    async def get_task_context(self, task_id: str) -> TaskContext: ...

    @abstractmethod
    async def update_status(self, task_id: str, status_id: str) -> NormalizedTask: ...


class InboxConnector(ABC):
    """Provider boundary for inbox reads and provider-native actions."""

    id: str
    name: str
    supports_context = False
    supports_mark_read = False
    supports_archive = False
    supports_snooze = False
    read_scope = "none"
    archive_scope = "none"
    snooze_scope = "none"

    @abstractmethod
    def is_configured(self) -> bool: ...

    @abstractmethod
    async def health(self, config_override: dict[str, Any] | None = None) -> dict[str, Any]: ...

    async def discover(self) -> dict[str, Any]:
        raise NotImplementedError("Inbox discovery is not supported by this connector")

    @abstractmethod
    async def list_inbox(self, limit: int = 100) -> list[NormalizedInboxItem]: ...

    async def get_inbox_context(self, item_id: str) -> Any:
        raise NotImplementedError("Inbox context is not supported by this connector")

    async def mark_read(self, item_id: str, *, unread: bool) -> dict[str, Any]:
        raise NotImplementedError("Read state is not supported by this connector")

    async def archive(self, item_id: str) -> Any:
        raise NotImplementedError("Archive is not supported by this connector")

    async def snooze(self, item_id: str, *, until: Any) -> None:
        raise NotImplementedError("Snooze is not supported by this connector")
