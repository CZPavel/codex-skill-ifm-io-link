#!/usr/bin/env python3
"""Read-only client for the public moneo Platform REST API."""

from __future__ import annotations

import argparse
import json
import os
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from common import EXIT_TRANSPORT, ToolError, emit, envelope, fail

SOURCE_URL = "https://api-docs.moneo.ifm/"


class MoneoClient:
    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        timeout: float = 10.0,
        max_retries: int = 3,
    ):
        parsed = urllib.parse.urlparse(base_url)
        if parsed.scheme != "https" or not parsed.netloc:
            raise ToolError("moneo base URL must be an absolute https:// URL")
        if parsed.username or parsed.password:
            raise ToolError("Do not embed credentials in the moneo URL")
        if not token:
            raise ToolError("moneo PAT is empty")
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.timeout = timeout
        self.max_retries = max_retries
        self._ssl_context = ssl.create_default_context()

    def get(self, path: str, parameters: dict[str, Any]) -> Any:
        query = urllib.parse.urlencode(
            {key: value for key, value in parameters.items() if value is not None}
        )
        url = f"{self.base_url}/{path.lstrip('/')}"
        if query:
            url = f"{url}?{query}"
        request = urllib.request.Request(
            url,
            headers={
                "Accept": "application/json",
                "Authorization": f"Bearer {self.token}",
            },
            method="GET",
        )
        for attempt in range(self.max_retries + 1):
            try:
                with urllib.request.urlopen(
                    request,
                    timeout=self.timeout,
                    context=self._ssl_context,
                ) as response:
                    raw = response.read()
                try:
                    return json.loads(raw.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise ToolError("moneo returned invalid JSON", EXIT_TRANSPORT) from exc
            except urllib.error.HTTPError as exc:
                body = exc.read().decode("utf-8", "replace")
                if exc.code == 429 and attempt < self.max_retries:
                    retry_after = exc.headers.get("Retry-After", "1")
                    try:
                        delay = min(max(float(retry_after), 0.0), 10.0)
                    except ValueError:
                        delay = min(2**attempt, 10)
                    time.sleep(delay)
                    continue
                raise ToolError(
                    f"moneo HTTP {exc.code}: {exc.reason}",
                    EXIT_TRANSPORT,
                    {"response_body": body[:1000]},
                ) from exc
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                raise ToolError(f"moneo transport failure: {exc}", EXIT_TRANSPORT) from exc
        raise ToolError("moneo request exhausted retries", EXIT_TRANSPORT)


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description=__doc__)
    result.add_argument("--base-url", required=True)
    result.add_argument("--token-env", default="MONEO_PAT")
    result.add_argument("--timeout", type=float, default=10.0)
    result.add_argument("--max-retries", type=int, default=3)
    commands = result.add_subparsers(dest="command", required=True)

    nodes = commands.add_parser("nodes")
    nodes.add_argument("--ids")
    nodes.add_argument("--categories")
    nodes.add_argument("--order-by")
    nodes.add_argument("--page-number", type=int, default=1)
    nodes.add_argument("--page-size", type=int, default=500)

    process = commands.add_parser("processdata")
    process.add_argument("device_id")
    process.add_argument("datasource_id")
    process.add_argument("--from-timestamp", type=int)
    process.add_argument("--to-timestamp", type=int)
    process.add_argument("--order-by", choices=("+timestamp", "-timestamp"), default="-timestamp")
    process.add_argument("--page-number", type=int, default=1)
    process.add_argument("--page-size", type=int, default=500)
    return result


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    operation = f"moneo_{args.command}"
    target = {"base_url": args.base_url}
    try:
        token = os.environ.get(args.token_env)
        if not token:
            raise ToolError(f"Set the PAT in environment variable {args.token_env}")
        client = MoneoClient(
            args.base_url,
            token,
            timeout=args.timeout,
            max_retries=args.max_retries,
        )
        if args.command == "nodes":
            path = "/api/platform/v1/nodes"
            parameters = {
                "ids": args.ids,
                "categories": args.categories,
                "orderBy": args.order_by,
                "pageNumber": args.page_number,
                "pageSize": args.page_size,
            }
        else:
            path = (
                f"/api/platform/v1/processdata/device/"
                f"{urllib.parse.quote(args.device_id, safe='')}/datasource/"
                f"{urllib.parse.quote(args.datasource_id, safe='-_')}"
            )
            parameters = {
                "fromTimestamp": args.from_timestamp,
                "toTimestamp": args.to_timestamp,
                "orderBy": args.order_by,
                "pageNumber": args.page_number,
                "pageSize": args.page_size,
            }
        data = client.get(path, parameters)
        emit(
            envelope(
                ok=True,
                operation=operation,
                target=target,
                data=data,
                sources=[SOURCE_URL],
            )
        )
        return 0
    except ToolError as exc:
        return fail(operation, exc, target=target)


if __name__ == "__main__":
    sys.exit(main())
