"""Normalized provider-neutral task contracts."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Literal
from urllib.parse import parse_qs, urlsplit

from pydantic import AnyUrl, BaseModel, ConfigDict, Field, HttpUrl, field_validator

SourceId = Literal["multica", "linear", "notion"]
InboxSourceId = Literal["buzz", "multica", "linear", "notion", "slack", "discord"]
InboxKind = Literal["mention", "comment", "reply", "notification", "update"]
InboxContextCapability = Literal["none", "attach"]
StatusCategory = Literal["backlog", "unstarted", "started", "completed", "canceled", "unknown"]
_SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,255}$")
_SAFE_CONNECTION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def _is_safe_source_url(value: HttpUrl) -> bool:
    return value.scheme == "https" or (
        value.scheme == "http" and value.host in {"localhost", "127.0.0.1", "::1"}
    )


def _is_safe_inbox_url(value: AnyUrl) -> bool:
    if value.scheme in {"http", "https"}:
        return value.scheme == "https" or (
            value.scheme == "http" and value.host in {"localhost", "127.0.0.1", "::1"}
        )
    if value.scheme != "buzz" or value.host != "message":
        return False
    query = parse_qs(urlsplit(str(value)).query, keep_blank_values=True)
    if set(query) - {"channel", "id", "thread"}:
        return False
    channel = query.get("channel", [])
    item_id = query.get("id", [])
    thread = query.get("thread", [])
    return (
        len(channel) == 1
        and len(item_id) == 1
        and len(thread) <= 1
        and all(_SAFE_ID.fullmatch(item) for item in [*channel, *item_id, *thread])
    )


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class EntityRef(StrictModel):
    id: str
    name: str
    icon: str | None = None


class PersonRef(StrictModel):
    id: str
    name: str
    avatar_url: HttpUrl | None = None


class TaskStatus(StrictModel):
    id: str
    label: str
    category: StatusCategory

    @field_validator("id")
    @classmethod
    def validate_id(cls, value: str) -> str:
        if not value.strip() or len(value) > 255 or any(char in value for char in ("/", "\\", "\x00", "\r", "\n")):
            raise ValueError("invalid status id")
        return value


class TaskPriority(StrictModel):
    id: str
    label: str
    rank: int


class NormalizedTask(StrictModel):
    source: SourceId
    connection_id: str | None = None
    connection_name: str | None = Field(default=None, max_length=200)
    id: str
    key: str | None = None
    url: HttpUrl
    workspace: EntityRef
    container: EntityRef
    title: str = Field(min_length=1, max_length=1000)
    description_preview: str | None = Field(default=None, max_length=2000)
    status: TaskStatus
    status_options: list[TaskStatus]
    priority: TaskPriority | None = None
    due_at: datetime | None = None
    updated_at: datetime
    created_at: datetime | None = None
    creator: PersonRef | None = None
    assignee: PersonRef | None = None

    @field_validator("id")
    @classmethod
    def validate_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not _SAFE_ID.fullmatch(value):
            raise ValueError("invalid task id")
        return value

    @field_validator("connection_id")
    @classmethod
    def validate_connection_id(cls, value: str | None) -> str | None:
        if value is not None and not _SAFE_CONNECTION_ID.fullmatch(value):
            raise ValueError("invalid connection id")
        return value

    @field_validator("title")
    @classmethod
    def nonblank_title(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("title must not be blank")
        return value

    @field_validator("url")
    @classmethod
    def https_url(cls, value: HttpUrl) -> HttpUrl:
        if not _is_safe_source_url(value):
            raise ValueError("task URL must use HTTPS or loopback HTTP")
        return value


class NormalizedInboxItem(StrictModel):
    source: InboxSourceId
    connection_id: str | None = None
    connection_name: str | None = Field(default=None, max_length=200)
    id: str
    kind: InboxKind
    title: str = Field(min_length=1, max_length=1000)
    preview: str | None = Field(default=None, max_length=2000)
    actor: PersonRef | None = None
    container: EntityRef | None = None
    created_at: datetime
    unread: bool
    source_url: AnyUrl
    context_capability: InboxContextCapability = "none"

    @field_validator("id")
    @classmethod
    def validate_id(cls, value: str) -> str:
        if not _SAFE_ID.fullmatch(value):
            raise ValueError("invalid inbox item id")
        return value

    @field_validator("connection_id")
    @classmethod
    def validate_connection_id(cls, value: str | None) -> str | None:
        if value is not None and not _SAFE_CONNECTION_ID.fullmatch(value):
            raise ValueError("invalid connection id")
        return value

    @field_validator("title")
    @classmethod
    def nonblank_title(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("title must not be blank")
        return value

    @field_validator("source_url")
    @classmethod
    def https_source_url(cls, value: AnyUrl) -> AnyUrl:
        if not _is_safe_inbox_url(value):
            raise ValueError("inbox source URL must use HTTPS, loopback HTTP, or a validated Buzz message link")
        return value


class ContextEntry(StrictModel):
    author: str | None = None
    created_at: datetime | None = None
    text: str


class ContextSection(StrictModel):
    title: str
    entries: list[ContextEntry]


class TaskContext(StrictModel):
    task: NormalizedTask
    description: str | None = None
    sections: list[ContextSection] = Field(default_factory=list)
    source_url: HttpUrl
    truncated: bool = False

    @field_validator("source_url")
    @classmethod
    def https_source_url(cls, value: HttpUrl) -> HttpUrl:
        if not _is_safe_source_url(value):
            raise ValueError("source URL must use HTTPS or loopback HTTP")
        return value
