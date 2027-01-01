from __future__ import annotations

import asyncio
import json
import logging
import random
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx

from meta_public.settings import MetaGraphSettings

logger = logging.getLogger(__name__)


class GraphAPIError(Exception):
    def __init__(self, message: str, *, code: int | None = None, subcode: int | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.subcode = subcode

    def user_message(self) -> str:
        hints = {
            190: "Token hết hạn hoặc không hợp lệ. Tạo lại System User token.",
            102: "Phiên đăng nhập API không hợp lệ.",
            10: "App chưa có quyền đọc Page này. Cần PPCA hoặc quyền pages_read_* trên Page bạn quản lý.",
            200: "Thiếu quyền. Với Page bên thứ ba cần Page Public Content Access đã được duyệt.",
            283: "Cần pages_read_engagement / pages_read_user_content hoặc PPCA.",
            4: "App đang bị giới hạn tần suất. Thử lại sau.",
            17: "User đang bị giới hạn tần suất. Thử lại sau.",
            32: "Page đang bị giới hạn tần suất. Thử lại sau.",
            613: "Vượt rate limit Graph API. Giãn chu kỳ sync.",
            80001: "Page bị giới hạn số lần gọi. Chờ rồi thử lại.",
            368: "Meta tạm chặn hành động này.",
        }
        hint = hints.get(self.code or -1)
        base = str(self)
        if self.code is not None:
            base = f"[{self.code}] {base}"
        return f"{base}. {hint}" if hint else base


def _parse_graph_error(body: dict[str, Any]) -> GraphAPIError:
    err = body.get("error") or {}
    if not isinstance(err, dict):
        return GraphAPIError(str(body))
    return GraphAPIError(
        str(err.get("message") or body),
        code=err.get("code"),
        subcode=err.get("error_subcode"),
    )


def is_transient(error: GraphAPIError) -> bool:
    if error.code in {1, 2, 4, 17, 32, 613, 80001, 80004}:
        return True
    if error.subcode in {2446079}:
        return True
    return False


async def sleep_backoff(attempt: int, base: float) -> None:
    delay = base * (2**attempt) + random.uniform(0, 0.5)
    await asyncio.sleep(min(delay, 120.0))


def _redact_url(url: str) -> str:
    parts = urlsplit(url)
    query = []
    for key, value in parse_qsl(parts.query, keep_blank_values=True):
        if key == "access_token":
            query.append((key, "REDACTED"))
        else:
            query.append((key, value))
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


async def _maybe_pause_for_usage(headers: httpx.Headers) -> None:
    raw = headers.get("x-app-usage") or headers.get("x-page-usage")
    if not raw:
        return
    try:
        usage = json.loads(raw)
    except json.JSONDecodeError:
        return
    if not isinstance(usage, dict):
        return
    peak = 0
    for key in ("call_count", "total_cputime", "total_time"):
        try:
            peak = max(peak, int(usage.get(key) or 0))
        except (TypeError, ValueError):
            continue
    if peak >= 90:
        logger.warning("Graph usage cao (%s%%) — tạm dừng 30s", peak)
        await asyncio.sleep(30)
    elif peak >= 75:
        await asyncio.sleep(5)


async def graph_request(
    client: httpx.AsyncClient,
    settings: MetaGraphSettings,
    *,
    path: str | None = None,
    url: str | None = None,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    token = settings.resolved_token
    if not token:
        raise GraphAPIError(
            "Chưa có token. Đặt META_GRAPH_ACCESS_TOKEN hoặc META_GRAPH_APP_ID + META_GRAPH_APP_SECRET"
        )

    if url:
        request_url = url
        query = None
    else:
        if not path:
            raise GraphAPIError("Thiếu path Graph API")
        request_url = f"https://graph.facebook.com/{settings.api_version}/{path.lstrip('/')}"
        query = dict(params or {})
        query["access_token"] = token

    last_err: Exception | None = None
    for attempt in range(settings.max_retries):
        try:
            resp = await client.get(request_url, params=query)
            try:
                data = resp.json()
            except json.JSONDecodeError as exc:
                raise GraphAPIError(f"Graph trả về không phải JSON ({resp.status_code})") from exc
            if resp.status_code >= 400 or (isinstance(data, dict) and "error" in data):
                err = _parse_graph_error(data if isinstance(data, dict) else {"error": data})
                if is_transient(err) and attempt < settings.max_retries - 1:
                    logger.warning("Graph transient error on %s: %s", _redact_url(str(resp.url)), err)
                    await sleep_backoff(attempt, settings.backoff_base_sec)
                    continue
                raise err
            await _maybe_pause_for_usage(resp.headers)
            if not isinstance(data, dict):
                raise GraphAPIError("Graph trả về payload không phải object")
            return data
        except GraphAPIError:
            raise
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            last_err = exc
            if attempt < settings.max_retries - 1:
                await sleep_backoff(attempt, settings.backoff_base_sec)
                continue
            raise GraphAPIError(f"Lỗi mạng khi gọi Graph API: {exc}") from exc
    raise last_err or GraphAPIError("Graph request failed")


async def graph_get(
    client: httpx.AsyncClient,
    settings: MetaGraphSettings,
    path: str,
    *,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return await graph_request(client, settings, path=path, params=params)
