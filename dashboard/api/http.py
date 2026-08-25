"""Small stdlib JSON HTTP client with safe provider errors."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

from .errors import ProviderError


class JsonHttpClient:
    def __init__(self, base_url: str, *, headers: dict[str, str] | None = None, timeout: float = 10):
        self.base_url = base_url.rstrip("/")
        self.headers = dict(headers or {})
        self.timeout = timeout

    def request(self, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        payload = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Accept": "application/json", **self.headers}
        if payload is not None:
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(
            f"{self.base_url}{path}",
            data=payload,
            headers=headers,
            method=method,
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            status = exc.code
            public = {
                401: "Provider authentication failed",
                403: "Provider access was denied",
                404: "Provider resource was not found",
                429: "Provider rate limit reached",
            }.get(status, "Provider request failed" if status < 500 else "Provider is unavailable")
            raise ProviderError(public, status_code=status if status in {401, 403, 404, 429} else 503) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise ProviderError("Provider is not reachable", status_code=503) from exc
        if not raw:
            return None
        try:
            return json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ProviderError("Provider returned invalid JSON", status_code=502) from exc
