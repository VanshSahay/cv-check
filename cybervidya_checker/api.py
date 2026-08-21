"""Thin HTTP client for the CyberVidya API with typed errors."""

from __future__ import annotations

from typing import Any

import requests

API_BASE = "https://kiet.cybervidya.net/api"


class ApiError(Exception):
    """The API returned an error status or an unparseable response."""

    def __init__(self, message: str, status: int | None = None, body: str = ""):
        super().__init__(message)
        self.status = status
        self.body = body


class UnauthorizedError(ApiError):
    """HTTP 401 — the session was revoked by another login (see README)."""


class ApiClient:
    """Small wrapper so endpoints don't repeat header/timeout/error handling."""

    def __init__(self, base_url: str, headers: dict[str, str], timeout: int = 30):
        self.base_url = base_url.rstrip("/")
        self.headers = headers
        self.timeout = timeout

    def get(self, path: str, **kwargs: Any) -> dict:
        return self._request("GET", path, **kwargs)

    def post(self, path: str, json_body: dict[str, Any] | None = None, **kwargs: Any) -> dict:
        return self._request("POST", path, json=json_body, **kwargs)

    def _request(self, method: str, path: str, **kwargs: Any) -> dict:
        kwargs.setdefault("headers", self.headers)
        kwargs.setdefault("timeout", self.timeout)
        try:
            r = requests.request(method, f"{self.base_url}{path}", **kwargs)
        except requests.RequestException as e:  # network-level failures
            raise ApiError(f"{method} {path}: {e}") from e
        if r.status_code == 401:
            raise UnauthorizedError(
                "Session revoked (401) — another login replaced this token", 401, r.text
            )
        if r.status_code >= 400:
            raise ApiError(
                f"{method} {path} -> HTTP {r.status_code}: {r.text[:200]}",
                r.status_code,
                r.text,  # full body — parsers (e.g. OTP rate-limit reason) need it
            )
        return r.json()
