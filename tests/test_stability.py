from __future__ import annotations

import asyncio
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from fb_poller.stability import (
    browser_closed,
    browser_limit_bytes,
    chrome_under,
    last_browser_sample,
    poller_chrome_stats,
    record_browser_sample,
    should_recycle_browser,
    should_recycle_context,
    workers_for_memory,
)
from fb_poller.workers.browser_pool import BrowserPool, WorkerBrowser
from fb_poller.workers.proxy_manager import ProxyManager


class StabilityPolicyTests(unittest.TestCase):
    def test_memory_budget_and_recycle_rules(self) -> None:
        self.assertEqual(
            workers_for_memory(requested=14, total_bytes=32 * 2**30, available_bytes=400 * 2**20),
            1,
        )
        self.assertEqual(
            workers_for_memory(requested=14, total_bytes=32 * 2**30, available_bytes=8 * 2**30),
            14,
        )
        self.assertTrue(should_recycle_context(jobs_done=80, age_sec=1, every_jobs=80, max_age_sec=900))
        self.assertFalse(should_recycle_context(jobs_done=3, age_sec=10, every_jobs=80, max_age_sec=900))
        self.assertTrue(should_recycle_context(jobs_done=1, age_sec=900, every_jobs=80, max_age_sec=900))
        self.assertTrue(
            should_recycle_browser(
                tree_bytes=500,
                process_count=2,
                age_sec=1,
                limit_bytes=400,
                max_age_sec=900,
            )
        )
        self.assertFalse(
            should_recycle_browser(tree_bytes=0, process_count=0, age_sec=1, limit_bytes=400, max_age_sec=900)
        )
        self.assertGreaterEqual(browser_limit_bytes(None, 0), 384 * 1024 * 1024)
        self.assertEqual(browser_limit_bytes(None, 700), 700 * 1024 * 1024)
        self.assertTrue(browser_closed("Target page, context or browser has been closed"))
        self.assertFalse(browser_closed("http_404"))

    def test_chrome_stats_count_only_poller_children(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            proc = Path(raw)
            _pid(proc, 10, 1, "fb-poller\x00run\x00", "fb-poller", pss_kb=10)
            _pid(proc, 11, 10, "/usr/lib/chromium/chrome\x00--type=gpu", "chrome", pss_kb=2048)
            _pid(proc, 12, 11, "/usr/lib/chromium/chrome\x00--type=renderer", "chrome", pss_kb=1024)
            _pid(proc, 20, 1, "/usr/bin/chrome\x00", "chrome", pss_kb=99999)
            own_bytes, own_count = chrome_under(10, proc=proc)
            self.assertEqual(own_count, 2)
            self.assertEqual(own_bytes, 3072 * 1024)
            polled_bytes, polled_count = poller_chrome_stats(proc=proc)
            self.assertEqual(polled_count, 2)
            self.assertEqual(polled_bytes, 3072 * 1024)
            record_browser_sample(proc / "data", proc=proc)
            sample = last_browser_sample(proc / "data")
            self.assertIsNotNone(sample)
            assert sample is not None
            self.assertEqual(sample["chrome_processes"], 2)

    def test_proxy_rests_after_three_failures(self) -> None:
        now = {"t": 0.0}
        manager = ProxyManager(SimpleNamespace(), clock=lambda: now["t"], rest_seconds=10, fail_limit=3)
        self.assertFalse(manager.note_failure(7))
        self.assertFalse(manager.note_failure(7))
        self.assertFalse(manager.resting(7))
        self.assertTrue(manager.note_failure(7))
        self.assertTrue(manager.resting(7))
        manager.note_success(7)
        self.assertTrue(manager.resting(7))
        now["t"] = 10
        self.assertFalse(manager.resting(7))
        self.assertFalse(manager.note_failure(7))


class BrowserPoolPolicyTests(unittest.TestCase):
    def test_each_job_closes_its_page_and_extra_slot_can_park(self) -> None:
        settings = SimpleNamespace(
            browser_restart_every_jobs=2,
            browser_max_age_sec=3600,
            browser_rss_limit_mb=99999,
            hot_job_timeout_ms=1000,
            navigation_timeout_ms=1000,
            headless=True,
        )
        pool = _Harness(settings)
        first = WorkerBrowser(slot=0, proxy=None, context=object(), page=object(), opened_at=time.monotonic())
        second = WorkerBrowser(slot=1, proxy=None, context=object(), page=object(), opened_at=time.monotonic())
        pool.workers = [first, second]
        pool.ceiling = 2
        pool.active_limit = 2
        pool._browser = _Connected()

        asyncio.run(pool.enter(0))
        asyncio.run(pool.finish_job(first, dead=False))
        asyncio.run(pool.enter(0))
        asyncio.run(pool.finish_job(first, dead=False))
        self.assertEqual(pool.events[:4], ["close", "open", "close", "context"])
        self.assertNotIn("browser", pool.events)

        asyncio.run(pool.set_active(1))
        self.assertIsNone(second.context)
        self.assertEqual(pool.active_limit, 1)
        asyncio.run(pool.set_active(2))
        self.assertIsNotNone(second.context)

    def test_dead_browser_waits_until_no_job_is_running(self) -> None:
        settings = SimpleNamespace(
            browser_restart_every_jobs=80,
            browser_max_age_sec=3600,
            browser_rss_limit_mb=99999,
            hot_job_timeout_ms=1000,
            navigation_timeout_ms=1000,
            headless=True,
        )
        pool = _Harness(settings)
        first = WorkerBrowser(slot=0, proxy=None, context=object(), page=object(), opened_at=time.monotonic())
        second = WorkerBrowser(slot=1, proxy=None, context=object(), page=object(), opened_at=time.monotonic())
        pool.workers = [first, second]
        pool.ceiling = 2
        pool.active_limit = 2
        pool._browser = _Connected()
        asyncio.run(pool.enter(0))
        asyncio.run(pool.enter(1))
        asyncio.run(pool.finish_job(first, dead=True))
        self.assertNotIn("browser", pool.events)
        asyncio.run(pool.finish_job(second, dead=False))
        self.assertIn("browser", pool.events)


class ServiceIsolationTests(unittest.TestCase):
    def test_units_cap_memory_and_run_poller_as_its_own_user(self) -> None:
        root = Path(__file__).resolve().parents[1]
        system_unit = (root / "deploy/vps/fb-poller.service").read_text(encoding="utf-8")
        user_script = (root / "scripts/fb-poller-ctl.sh").read_text(encoding="utf-8")
        for text in (system_unit, user_script):
            self.assertIn("MemoryMax=75%", text)
            self.assertIn("MemorySwapMax=0", text)
            self.assertIn("OOMScoreAdjust=500", text)
        self.assertIn("User=fb-poller", system_unit)
        self.assertIn("NoNewPrivileges=true", system_unit)
        installer = (root / "deploy/vps/install-poller-user.sh").read_text(encoding="utf-8")
        self.assertIn("useradd", installer)
        self.assertNotIn("systemctl enable", installer)


def _pid(proc: Path, pid: int, ppid: int, cmdline: str, comm: str, *, pss_kb: int) -> None:
    folder = proc / str(pid)
    folder.mkdir()
    (folder / "cmdline").write_bytes(cmdline.encode())
    (folder / "stat").write_text(f"{pid} ({comm}) S {ppid} {ppid}\n", encoding="utf-8")
    (folder / "smaps_rollup").write_text(f"Pss: {pss_kb} kB\n", encoding="utf-8")


class _Connected:
    def is_connected(self) -> bool:
        return True


class _Harness(BrowserPool):
    def __init__(self, settings: SimpleNamespace):
        super().__init__(settings)  # type: ignore[arg-type]
        self.events: list[str] = []

    def _tree_stats(self) -> tuple[int, int]:
        return 0, 0

    async def _close_page(self, worker: WorkerBrowser) -> None:
        self.events.append("close")
        worker.page = None

    async def _open_page(self, worker: WorkerBrowser) -> None:
        self.events.append("open")
        worker.page = object()

    async def _open_worker(self, worker: WorkerBrowser) -> None:
        self.events.append("open-worker")
        worker.context = object()
        worker.page = object()
        worker.opened_at = time.monotonic()
        worker.jobs_done = 0

    async def _replace_context(self, worker: WorkerBrowser) -> None:
        self.events.append("context")
        worker.context = object()
        worker.page = object()
        worker.opened_at = time.monotonic()
        worker.jobs_done = 0

    async def _close_context(self, worker: WorkerBrowser) -> None:
        self.events.append("close-context")
        worker.context = None
        worker.page = None

    async def _relaunch_all(self) -> None:
        self.events.append("browser")
        self._browser = _Connected()  # type: ignore[assignment]
        self._last_relaunch = time.monotonic()
