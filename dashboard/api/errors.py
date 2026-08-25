"""Mission Control error types with safe public messages."""

from __future__ import annotations


class MissionControlError(RuntimeError):
    status_code = 500

    def __init__(self, message: str, *, status_code: int | None = None):
        super().__init__(message)
        if status_code is not None:
            self.status_code = status_code


class ConfigError(MissionControlError):
    status_code = 503


class ProviderError(MissionControlError):
    status_code = 502


class NotConfiguredError(ProviderError):
    status_code = 503


class UnknownConnectorError(MissionControlError):
    status_code = 404


class AmbiguousConnectionError(MissionControlError):
    status_code = 409
