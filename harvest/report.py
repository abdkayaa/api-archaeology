"""Render an endpoint model as Markdown, JSON-friendly data stays separate."""

from __future__ import annotations

from typing import Any

from .har import Endpoint


def _cell(value: str) -> str:
    return value.replace("|", "\\|")


def _statuses(endpoint: Endpoint) -> str:
    return ", ".join(f"{code}×{count}" for code, count in sorted(endpoint.statuses.items()))


def _keys(endpoint: Endpoint, limit: int = 5) -> str:
    keys = sorted(endpoint.response_keys)
    if not keys:
        return "—"
    shown = ", ".join(f"`{key}`" for key in keys[:limit])
    if len(keys) > limit:
        shown += f" +{len(keys) - limit}"
    return shown


def render_markdown(
    endpoints: list[Endpoint],
    *,
    source: str,
    request_count: int,
) -> str:
    lines = [
        "# Endpoint map",
        "",
        f"- Capture: `{source}`",
        f"- Requests: {request_count}",
        f"- Distinct endpoints: {len(endpoints)}",
        "",
        "| Method | Host | Path | Calls | Status | Auth | Response keys |",
        "| --- | --- | --- | ---: | --- | --- | --- |",
    ]

    for endpoint in endpoints:
        auth = endpoint.auth.most_common(1)[0][0] if endpoint.auth else "none"
        lines.append(
            "| {method} | {host} | `{path}` | {calls} | {status} | {auth} | {keys} |".format(
                method=endpoint.method,
                host=_cell(endpoint.host),
                path=_cell(endpoint.path),
                calls=endpoint.calls,
                status=_cell(_statuses(endpoint)),
                auth=auth,
                keys=_keys(endpoint),
            )
        )

    writes = [item for item in endpoints if item.method not in {"GET", "HEAD"}]
    if writes:
        lines += ["", "## Write endpoints", ""]
        for endpoint in writes:
            lines.append(f"- `{endpoint.method} {endpoint.path}` on `{endpoint.host}`")

    sensitive = [item for item in endpoints if item.sensitive_query_keys]
    if sensitive:
        lines += ["", "## Credentials in query strings", ""]
        for endpoint in sensitive:
            keys = ", ".join(f"`{key}`" for key in sorted(endpoint.sensitive_query_keys))
            lines.append(f"- `{endpoint.method} {endpoint.path}` — {keys}")
        lines += [
            "",
            "> Values were dropped while parsing. Rotate anything that was ever sent this way.",
        ]

    return "\n".join(lines) + "\n"


def render_json(
    endpoints: list[Endpoint],
    *,
    source: str,
    request_count: int,
) -> dict[str, Any]:
    return {
        "source": source,
        "requests": request_count,
        "endpoints": [endpoint.as_dict() for endpoint in endpoints],
    }
