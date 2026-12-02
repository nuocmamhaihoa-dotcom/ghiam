from __future__ import annotations

import asyncio
import os
import time
from dataclasses import dataclass

from playwright.async_api import Browser, BrowserContext, Page, Playwright, async_playwright

from fb_poller.config import Settings
from fb_poller.stability import (
    browser_limit_bytes,
    chrome_under,
    ram_bytes,
    running_as_root,
    should_recycle_browser,
    should_recycle_context,
)
from fb_poller.workers.proxy_manager import ProxyConfig

BLOCKED_RESOURCE_TYPES = {"image", "media", "font", "stylesheet"}
_RELAUNCH_COOLDOWN_SEC = 60


@dataclass
class WorkerBrowser:
    slot: int
    proxy: ProxyConfig | None
    context: BrowserContext | None
    page: Page | None
    jobs_done: int = 0
    opened_at: float = 0.0


class BrowserPool:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._pw: Playwright | None = None
        self._browser: Browser | None = None
        self.workers: list[WorkerBrowser] = []
        self.ceiling = 0
        self.active_limit = 0
        self._lock = asyncio.Lock()
        self._busy: set[int] = set()
        self._pending_browser = False
        self._started_at = time.monotonic()
        self._last_relaunch = 0.0

    async def start(self, proxies: list[ProxyConfig | None], count: int, *, active: int | None = None) -> None:
        self.ceiling = max(1, count)
        self.active_limit = self.ceiling if active is None else max(1, min(self.ceiling, active))
        self._pw = await async_playwright().start()
        await self._launch()
        self._started_at = time.monotonic()
        self._last_relaunch = self._started_at
        for i in range(self.ceiling):
            proxy = proxies[i] if i < len(proxies) else None
            worker = WorkerBrowser(slot=i, proxy=proxy, context=None, page=None)
            self.workers.append(worker)
            if i < self.active_limit:
                await self._open_worker(worker)

    async def enter(self, slot: int) -> None:
        async with self._lock:
            self._busy.add(slot)

    async def ensure_page(self, worker: WorkerBrowser) -> bool:
        async with self._lock:
            if worker.slot >= self.active_limit:
                return False
            if not self.connected():
                others = self._busy - {worker.slot}
                if others:
                    self._pending_browser = True
                    return False
                await self._relaunch_all()
            if worker.page is None:
                await self._open_worker(worker)
            return worker.page is not None

    async def retarget(self, worker: WorkerBrowser, proxy) -> None:
        async with self._lock:
            if worker.slot in self._busy:
                return
            current = worker.proxy
            if current is proxy:
                return
            if (
                current is not None
                and proxy is not None
                and current.server == proxy.server
                and current.username == proxy.username
            ):
                return
            worker.proxy = proxy
            await self._replace_context(worker)

    async def drop_page(self, worker: WorkerBrowser) -> None:
        async with self._lock:
            await self._close_page(worker)

    async def finish_job(self, worker: WorkerBrowser, *, dead: bool, ran: bool = True) -> None:
        """Đóng trang của bài vừa xong. Tái tạo context hoặc cả browser khi cần."""
        async with self._lock:
            self._busy.discard(worker.slot)
            await self._close_page(worker)
            if not ran:
                if dead or not self.connected():
                    self._pending_browser = True
                elif worker.slot < self.active_limit:
                    await self._open_worker(worker)
                await self._maybe_relaunch(dead=dead or not self.connected())
                return
            if worker.slot >= self.active_limit:
                await self._close_context(worker)
                if dead or not self.connected():
                    self._pending_browser = True
                await self._maybe_relaunch(dead=dead or not self.connected())
                return
            if dead or not self.connected():
                self._pending_browser = True
            else:
                worker.jobs_done += 1
                age = time.monotonic() - (worker.opened_at or time.monotonic())
                browser_age = time.monotonic() - self._started_at
                tree_bytes, process_count = self._tree_stats()
                limit = browser_limit_bytes(ram_bytes()[0], int(self.settings.browser_rss_limit_mb))
                if should_recycle_browser(
                    tree_bytes=tree_bytes,
                    process_count=process_count,
                    age_sec=browser_age,
                    limit_bytes=limit,
                    max_age_sec=int(self.settings.browser_max_age_sec),
                ):
                    self._pending_browser = True
                elif should_recycle_context(
                    jobs_done=worker.jobs_done,
                    age_sec=age,
                    every_jobs=int(self.settings.browser_restart_every_jobs),
                    max_age_sec=int(self.settings.browser_max_age_sec),
                ):
                    await self._replace_context(worker)
                else:
                    await self._open_page(worker)
            await self._maybe_relaunch(dead=dead or not self.connected())

    async def set_active(self, limit: int) -> None:
        limit = max(1, min(self.ceiling or 1, limit))
        async with self._lock:
            if limit == self.active_limit:
                return
            self.active_limit = limit
            for worker in self.workers:
                if worker.slot >= limit and worker.slot not in self._busy:
                    await self._close_context(worker)
                elif worker.slot < limit and worker.context is None and worker.slot not in self._busy:
                    await self._open_worker(worker)

    def connected(self) -> bool:
        browser = self._browser
        if browser is None:
            return False
        try:
            return bool(browser.is_connected())
        except Exception:
            return False

    async def close(self) -> None:
        async with self._lock:
            await self._shutdown_browser()
            if self._pw:
                try:
                    await self._pw.stop()
                except Exception:
                    pass
            self._pw = None
            self.workers.clear()

    def _tree_stats(self) -> tuple[int, int]:
        return chrome_under(os.getpid())

    async def _maybe_relaunch(self, *, dead: bool) -> None:
        if not self._pending_browser or self._busy:
            return
        cooled = time.monotonic() - self._last_relaunch < _RELAUNCH_COOLDOWN_SEC
        if cooled and not dead and self._last_relaunch:
            return
        self._pending_browser = False
        await self._relaunch_all()

    async def _relaunch_all(self) -> None:
        proxies = [worker.proxy for worker in self.workers]
        slots = [worker.slot for worker in self.workers]
        await self._shutdown_browser()
        try:
            await self._launch()
        except Exception:
            self._browser = None
            for worker in self.workers:
                worker.context = None
                worker.page = None
            self._last_relaunch = time.monotonic()
            return
        self._started_at = time.monotonic()
        self._last_relaunch = self._started_at
        for slot, proxy in zip(slots, proxies):
            worker = next(item for item in self.workers if item.slot == slot)
            worker.proxy = proxy
            worker.jobs_done = 0
            worker.context = None
            worker.page = None
            if slot < self.active_limit:
                await self._open_worker(worker)

    async def _launch(self) -> None:
        assert self._pw is not None
        prefer_sandbox = not running_as_root()
        try:
            self._browser = await self._start_browser(no_sandbox=not prefer_sandbox)
        except Exception:
            if not prefer_sandbox:
                raise
            self._browser = await self._start_browser(no_sandbox=True)

    async def _start_browser(self, *, no_sandbox: bool) -> Browser:
        assert self._pw is not None
        args = [
            "--disable-blink-features=AutomationControlled",
            "--disable-dev-shm-usage",
        ]
        if no_sandbox:
            args.append("--no-sandbox")
        return await self._pw.chromium.launch(headless=self.settings.headless, args=args)

    async def _new_context(self, proxy: ProxyConfig | None) -> BrowserContext:
        assert self._browser is not None
        kwargs: dict = {
            "viewport": {"width": 1280, "height": 720},
            "locale": "en-US",
            "user_agent": (
                "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36"
            ),
        }
        if proxy and proxy.as_playwright():
            kwargs["proxy"] = proxy.as_playwright()
        context = await self._browser.new_context(**kwargs)

        async def _route(route, request):
            if request.resource_type in BLOCKED_RESOURCE_TYPES:
                await route.abort()
            else:
                await route.continue_()

        await context.route("**/*", _route)
        return context

    async def _open_worker(self, worker: WorkerBrowser) -> None:
        if not self.connected():
            return
        if worker.context is None:
            worker.context = await self._new_context(worker.proxy)
            worker.opened_at = time.monotonic()
            worker.jobs_done = 0
        await self._open_page(worker)

    async def _open_page(self, worker: WorkerBrowser) -> None:
        if worker.context is None:
            await self._open_worker(worker)
            return
        page = await worker.context.new_page()
        page.set_default_timeout(self.settings.hot_job_timeout_ms)
        page.set_default_navigation_timeout(self.settings.navigation_timeout_ms)
        worker.page = page

    async def _replace_context(self, worker: WorkerBrowser) -> None:
        await self._close_context(worker)
        await self._open_worker(worker)

    async def _close_page(self, worker: WorkerBrowser) -> None:
        page = worker.page
        worker.page = None
        if page is None:
            return
        try:
            await page.close()
        except Exception:
            pass

    async def _close_context(self, worker: WorkerBrowser) -> None:
        await self._close_page(worker)
        context = worker.context
        worker.context = None
        if context is None:
            return
        try:
            await context.close()
        except Exception:
            pass

    async def _shutdown_browser(self) -> None:
        for worker in self.workers:
            await self._close_context(worker)
        browser = self._browser
        self._browser = None
        if browser is None:
            return
        try:
            await browser.close()
        except Exception:
            pass

    async def maybe_recycle(self, worker: WorkerBrowser) -> None:
        """Giữ tên cũ. Việc tái tạo nằm ở finish_job."""
        del worker
