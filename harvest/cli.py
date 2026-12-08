"""Command line entry point: ``python -m harvest capture.har``."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from .har import build_model, load_har
from .report import render_json, render_markdown


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="harvest",
        description="Map the endpoints in a HAR capture. Values are never included.",
    )
    parser.add_argument("capture", help="path to a .har file")
    parser.add_argument("--md", help="write the Markdown report to this path")
    parser.add_argument("--json", dest="json_path", help="write the endpoint model as JSON")
    parser.add_argument(
        "--host",
        action="append",
        default=[],
        metavar="HOST",
        help="only include this host (repeatable)",
    )
    parser.add_argument(
        "--min-calls",
        type=int,
        default=1,
        metavar="N",
        help="hide endpoints seen fewer than N times (default: 1)",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)

    try:
        entries = load_har(args.capture)
    except ValueError as exc:
        parser.exit(2, f"harvest: {exc}\n")

    hosts = {host.lower() for host in args.host} or None
    endpoints = build_model(entries, keep_hosts=hosts)
    if args.min_calls > 1:
        endpoints = [item for item in endpoints if item.calls >= args.min_calls]

    markdown = render_markdown(endpoints, source=Path(args.capture).name, request_count=len(entries))
    if args.md:
        Path(args.md).write_text(markdown, encoding="utf-8")
        destination = args.md
    else:
        sys.stdout.write(markdown)
        destination = "stdout"

    if args.json_path:
        payload = render_json(endpoints, source=Path(args.capture).name, request_count=len(entries))
        Path(args.json_path).write_text(
            json.dumps(payload, indent=2, sort_keys=False) + "\n",
            encoding="utf-8",
        )

    writes = sum(1 for item in endpoints if item.method not in {"GET", "HEAD"})
    print(
        f"harvest: {len(entries)} requests → {len(endpoints)} endpoints "
        f"({writes} write) → {destination}",
        file=sys.stderr if destination == "stdout" else sys.stdout,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
