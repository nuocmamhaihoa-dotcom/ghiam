from __future__ import annotations

import asyncio
import json
import logging
import random
from typing import Any

import httpx

from meta_public.settings import MetaGraphSettings

logger = logging.getLogger(__name__)


class GraphAPIError(Exception):
    def __init__(self, message: str, *, code: int | None = None, subcode: int | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.subcode = subcode


def _parse_graph_error(body: dict[str, Any]) -> GraphAPIError:
    err = body.get("error") or {}
    return GraphAPIError(
        str(err.get("message") or body),
        code=err.get("code"),
        subcode=err.get("error_subcode"),
    )


def is_transient(error: GraphAPIError) -> bool:
    if error.code in {1, 2, 4, 17, 32, 613, 80004}:
        return True
    if error.subcode in {2446079, 2494027}:
        return True
    return False


async def sleep_backoff(attempt: int, base: float) -> None:
    delay = base * (2**attempt) + random.uniform(0, 0.5)
    await asyncio.sleep(min(delay, 120.0))


async def graph_get(
    client: httpx.AsyncClient,
    settings: MetaGraphSettings,
    path: str,
    *,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if not settings.access_token:
        raise GraphAPIError("META_GRAPH_ACCESS_TOKEN chưa được cấu hình")

    url = f"https://graph.facebook.com/{settings.api_version}/{path.lstrip('/')}"
    query = dict(params or {})
    query["access_token"] = settings.access_token

    last_err: Exception | None = None
    for attempt in range(settings.max_retries):
        try:
            resp = await client.get(url, params=query)
            data = resp.json()
            if resp.status_code >= 400 or "error" in data:
                err = _parse_graph_error(data if isinstance(data, dict) else {"error": data})
                if is_transient(err) and attempt < settings.max_retries - 1:
                    logger.warning("Graph transient error: %s — retry %s", err, attempt + 1)
                    await sleep_backoff(attempt, settings.backoff_base_sec)
                    continue
                raise err
            if isinstance(data, dict):
                usage = resp.headers.get("x-app-usage") or resp.headers.get("x-business-use-case-usage")
                if usage:
                    try:
                        parsed = json.loads(usage)
                        logger.debug("Graph usage headers: %s", parsed)
                    except json.JSONDecodeError:
                        pass
            return data  # type: ignore[return-value]
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            last_err = exc
            if attempt < settings.max_retries - 1:
                await sleep_backoff(attempt, settings.backoff_base_sec)
                continue
            raise
    raise last_err or GraphAPIError("Graph request failed")