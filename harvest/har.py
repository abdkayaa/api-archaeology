"""Turn a HAR capture into an endpoint model.

The model keeps shapes, not payloads: header names, query keys, top-level
JSON keys, status codes. Values are discarded while parsing, so a report can
be shared without leaking a session token or a customer record.
"""

from __future__ import annotations

import base64
import json
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import parse_qsl, urlsplit

_UUID = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_HEX = re.compile(r"^[0-9a-fA-F]{16,}$")
_INT = re.compile(r"^\d+$")

SENSITIVE = frozenset(
    {
        "access_token",
        "apikey",
        "api_key",
        "auth",
        "authorization",
        "code",
        "cookie",
        "csrf",
        "csrf_token",
        "id_token",
        "otp",
        "passwd",
        "password",
        "refresh_token",
        "secret",
        "session",
        "sessionid",
        "token",
        "xsrf",
    }
)

_MAX_BODY = 2_000_000


def is_sensitive(name: str) -> bool:
    """True when a header or parameter name usually carries a credential."""
    lowered = name.strip().lower()
    if lowered in SENSITIVE:
        return True
    return any(
        marker in lowered
        for marker in ("token", "secret", "password", "session", "cookie", "apikey")
    )


def template_path(path: str) -> str:
    """Collapse identifiers so one resource maps to one row."""
    path = path or "/"
    if len(path) > 1:
        path = path.rstrip("/")
    parts: list[str] = []
    for segment in path.split("/"):
        if not segment:
            parts.append("")
        elif _UUID.fullmatch(segment):
            parts.append("{uuid}")
        elif _EMAIL.fullmatch(segment):
            parts.append("{email}")
        elif _HEX.fullmatch(segment):
            parts.append("{hash}")
        elif _INT.fullmatch(segment):
            parts.append("{id}")
        else:
            parts.append(segment)
    return "/".join(parts) or "/"


@dataclass
class Endpoint:
    method: str
    host: str
    path: str
    calls: int = 0
    statuses: Counter[int] = field(default_factory=Counter)
    content_types: Counter[str] = field(default_factory=Counter)
    query_keys: set[str] = field(default_factory=set)
    request_headers: set[str] = field(default_factory=set)
    response_headers: set[str] = field(default_factory=set)
    response_keys: set[str] = field(default_factory=set)
    request_keys: set[str] = field(default_factory=set)
    auth: Counter[str] = field(default_factory=Counter)

    @property
    def sensitive_query_keys(self) -> set[str]:
        return {key for key in self.query_keys if is_sensitive(key)}

    def as_dict(self) -> dict[str, Any]:
        return {
            "method": self.method,
            "host": self.host,
            "path": self.path,
            "calls": self.calls,
            "statuses": {str(code): count for code, count in sorted(self.statuses.items())},
            "content_types": dict(self.content_types.most_common()),
            "query_keys": sorted(self.query_keys),
            "request_headers": sorted(self.request_headers),
            "response_headers": sorted(self.response_headers),
            "response_keys": sorted(self.response_keys),
            "request_keys": sorted(self.request_keys),
            "auth": dict(self.auth.most_common()),
        }


def _header_map(items: Iterable[dict[str, Any]]) -> dict[str, str]:
    headers: dict[str, str] = {}
    for item in items:
        name = str(item.get("name") or "").strip().lower()
        if name:
            headers[name] = str(item.get("value") or "")
    return headers


def _content_text(content: dict[str, Any]) -> str | None:
    text = content.get("text")
    if not isinstance(text, str):
        return None
    if str(content.get("encoding") or "").lower() == "base64":
        try:
            return base64.b64decode(text, validate=True).decode("utf-8", "replace")
        except (ValueError, TypeError):
            return None
    return text


def _body_keys(post_data: dict[str, Any] | None) -> set[str]:
    if not post_data:
        return set()
    params = post_data.get("params")
    if isinstance(params, list) and params:
        return {str(p.get("name")) for p in params if p.get("name")}
    text = post_data.get("text")
    if not isinstance(text, str) or len(text) > _MAX_BODY:
        return set()
    try:
        payload = json.loads(text)
    except (ValueError, TypeError):
        return set()
    return set(payload) if isinstance(payload, dict) else set()


def _response_keys(content: dict[str, Any], mime: str) -> set[str]:
    if "json" not in mime.lower():
        return set()
    text = _content_text(content)
    if not text or len(text) > _MAX_BODY:
        return set()
    try:
        payload = json.loads(text)
    except (ValueError, TypeError):
        return set()
    return set(payload) if isinstance(payload, dict) else set()


def _auth_kind(headers: dict[str, str]) -> str:
    authorization = headers.get("authorization")
    if authorization:
        scheme = authorization.strip().split(" ", 1)[0].lower()
        if scheme in {"bearer", "basic", "digest"}:
            return scheme
        return "authorization"
    if "cookie" in headers:
        return "cookie"
    if any(name in headers for name in ("x-api-key", "apikey", "x-auth-token")):
        return "api-key"
    return "none"


def build_model(
    entries: Iterable[dict[str, Any]],
    *,
    keep_hosts: set[str] | None = None,
) -> list[Endpoint]:
    """Group captured requests by method, host and templated path."""
    model: dict[tuple[str, str, str], Endpoint] = {}

    for entry in entries:
        request = entry.get("request") or {}
        url = str(request.get("url") or "")
        parts = urlsplit(url)
        if parts.scheme not in {"http", "https"}:
            continue

        host = (parts.hostname or "").lower()
        if keep_hosts and host not in keep_hosts:
            continue

        method = str(request.get("method") or "GET").upper()
        path = template_path(parts.path)
        key = (method, host, path)
        endpoint = model.setdefault(key, Endpoint(method=method, host=host, path=path))
        endpoint.calls += 1

        response = entry.get("response") or {}
        endpoint.statuses[int(response.get("status") or 0)] += 1

        content = response.get("content") or {}
        mime = str(content.get("mimeType") or "").split(";", 1)[0].strip().lower()
        if mime:
            endpoint.content_types[mime] += 1

        request_headers = _header_map(request.get("headers") or [])
        response_headers = _header_map(response.get("headers") or [])
        endpoint.request_headers.update(request_headers)
        endpoint.response_headers.update(response_headers)
        endpoint.auth[_auth_kind(request_headers)] += 1

        for name, _value in parse_qsl(parts.query, keep_blank_values=True):
            endpoint.query_keys.add(name)
        for item in request.get("queryString") or []:
            name = item.get("name")
            if name:
                endpoint.query_keys.add(str(name))

        endpoint.response_keys.update(_response_keys(content, mime))
        endpoint.request_keys.update(_body_keys(request.get("postData")))

    return sorted(model.values(), key=lambda item: (item.host, item.path, item.method))


def load_har(path: str | Path) -> list[dict[str, Any]]:
    """Read a HAR file and return its entries."""
    try:
        document = json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError as exc:
        raise ValueError(f"cannot read capture: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"capture is not valid JSON: {exc}") from exc

    entries = (document.get("log") or {}).get("entries")
    if not isinstance(entries, list):
        raise ValueError("capture is not a HAR: log.entries is missing")
    return entries
