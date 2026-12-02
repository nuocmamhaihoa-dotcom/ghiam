from __future__ import annotations

import asyncio
import json
import os
import signal

import httpx
from rich.console import Console
from rich.table import Table

from fb_poller.config import Settings
from fb_poller.speed import read_worker_cap
from fb_poller.desk import kpi_interval, layout_warning, read_tail_json, saved_interval
from fb_poller.stability import poller_chrome_stats, ram_bytes, record_browser_sample, workers_for_memory
from fb_poller.obs.metrics import Metrics
from fb_poller.orchestrator.scheduler import LocalJobQueue, scheduler_loop
from fb_poller.storage.db import init_db, session_scope
from fb_poller.storage.models import Tier
from fb_poller.storage.repo import PostRepo
from fb_poller.workers.browser_pool import BrowserPool
from fb_poller.workers.job_hot import poll_post
from fb_poller.workers.proxy_manager import ProxyManager

console = Console()


def _apply_interval(settings: Settings) -> None:
    path = settings.data_dir / "metrics" / f"{settings.worker_id}.jsonl"
    rows = read_tail_json(path, limit=200)
    nxt = kpi_interval(rows, current=settings.hot_interval_sec)
    if nxt != settings.hot_interval_sec:
        console.log(f"[runner] chu kỳ Hot {settings.hot_interval_sec}s → {nxt}s")
        settings.hot_interval_sec = nxt
    target = settings.data_dir / "hot-interval.json"
    if target.is_symlink():
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps({"seconds": settings.hot_interval_sec}), encoding="utf-8")


def _write_layout_alert(settings: Settings) -> None:
    path = settings.data_dir / "metrics" / f"{settings.worker_id}.jsonl"
    warning = layout_warning(read_tail_json(path, limit=40))
    target = settings.data_dir / "layout-alert.json"
    if target.is_symlink():
        return
    target.write_text(json.dumps({"message": warning}), encoding="utf-8")


def _write_machine(settings: Settings, pool: BrowserPool, proxy_manager: ProxyManager) -> None:
    chrome_bytes, chrome_processes = poller_chrome_stats()
    resting = 0
    for slot in range(pool.ceiling):
        static = proxy_manager.for_slot(slot)
        if static is not None and static.id is not None and proxy_manager.resting(static.id):
            resting += 1
    payload = {
        "machine_id": settings.worker_id,
        "poller_running": True,
        "workers": pool.active_limit,
        "ceiling": pool.ceiling,
        "hot_interval_sec": settings.hot_interval_sec,
        "chrome_processes": chrome_processes,
        "chrome_bytes": chrome_bytes,
        "proxies_resting": resting,
    }
    target = settings.data_dir / "machine-status.json"
    if target.is_symlink():
        return
    target.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    url = os.environ.get("CONTROL_URL", "").strip()
    token = os.environ.get("CONTROL_TOKEN", "").strip()
    if not url or not token:
        return
    try:
        httpx.post(
            url.rstrip("/") + "/v1/agents/heartbeat",
            json=payload,
            headers={"Authorization": f"Bearer {token}"},
            timeout=3.0,
        )
    except Exception:
        return


async def _worker_loop(
    slot: int,
    settings: Settings,
    queue: LocalJobQueue,
    pool: BrowserPool,
    proxy_manager: ProxyManager,
    stop: asyncio.Event,
    metrics: Metrics,
    warm_cold_sem: asyncio.Semaphore,
) -> None:
    worker = pool.workers[slot]
    console.log(f"[worker-{slot}] ready proxy={worker.proxy.raw if worker.proxy else 'direct'}")
    while not stop.is_set():
        if slot >= pool.active_limit:
            await asyncio.sleep(1)
            continue
        try:
            job = await asyncio.wait_for(queue.get(), timeout=1.0)
        except asyncio.TimeoutError:
            continue
        if slot >= pool.active_limit:
            await queue.put(job)
            await asyncio.sleep(1)
            continue
        chosen = proxy_manager.proxy_for_slot(slot)
        if chosen is None and worker.proxy is not None and proxy_manager.resting(worker.proxy.id):
            await queue.put(job)
            await asyncio.sleep(2)
            continue
        if chosen is not None:
            await pool.retarget(worker, chosen)

        need_sem = job.tier != Tier.hot.value
        if need_sem:
            await warm_cold_sem.acquire()
        await pool.enter(slot)
        outcome = None
        dead = False
        ran = False
        try:
            if not await pool.ensure_page(worker):
                await queue.put(job)
            else:
                ran = True
                outcome = await poll_post(
                    settings=settings,
                    pool=pool,
                    worker=worker,
                    job=job,
                )
                dead = outcome.browser_dead or not pool.connected()
                if outcome.ok and worker.proxy is not None:
                    proxy_manager.note_success(worker.proxy.id)
                elif outcome.blocked and worker.proxy is not None and proxy_manager.note_failure(worker.proxy.id):
                    console.log(f"[worker-{slot}] proxy nghỉ sau vài lần bị chặn")
                metrics.record(
                    ok=outcome.ok,
                    latency_ms=outcome.latency_ms,
                    fetched=outcome.fetched,
                    inserted=outcome.inserted_new,
                    error_code=outcome.error_code,
                    post_id=outcome.post_id,
                    tier=job.tier,
                    worker_slot=slot,
                )
                console.log(
                    f"[worker-{slot}] post={outcome.post_id} tier={job.tier} ok={outcome.ok} "
                    f"new={outcome.inserted_new} fetched={outcome.fetched} "
                    f"ms={outcome.latency_ms} retry={outcome.retries} err={outcome.error_code}"
                )
        except Exception as exc:
            dead = not pool.connected()
            metrics.record(
                ok=False,
                latency_ms=0,
                fetched=0,
                inserted=0,
                error_code="crash",
                post_id=job.id,
                tier=job.tier,
                worker_slot=slot,
            )
            console.log(f"[worker-{slot}] crash: {exc}")
        finally:
            await pool.finish_job(worker, dead=dead, ran=ran)
            if need_sem:
                warm_cold_sem.release()


async def _pace(stop: asyncio.Event, seconds: float) -> bool:
    try:
        await asyncio.wait_for(stop.wait(), timeout=seconds)
    except asyncio.TimeoutError:
        return False
    return True


async def run_poller(settings: Settings) -> None:
    settings.hot_interval_sec = saved_interval(settings.data_dir, settings.hot_interval_sec)
    requested = max(1, settings.workers)
    total, available = ram_bytes()
    ceiling = workers_for_memory(requested=requested, total_bytes=total, available_bytes=available)
    cap = read_worker_cap(settings.data_dir)
    boot = ceiling if cap is None else max(1, min(ceiling, cap))
    if boot < requested:
        console.log(f"[runner] RAM và tải máy cho phép {boot} worker, cấu hình là {requested}")
    await init_db(settings)
    queue = LocalJobQueue()
    stop = asyncio.Event()
    metrics_path = settings.data_dir / "metrics" / f"{settings.worker_id}.jsonl"
    metrics = Metrics(path=metrics_path)

    proxy_manager = ProxyManager(settings)
    assigned = await proxy_manager.load_for_worker(ceiling)
    console.log(
        f"[runner] PA1 workers={boot}/{ceiling} proxies={assigned} "
        f"hot_interval={settings.hot_interval_sec}s hot_size={settings.hot_size}"
    )

    proxies = [proxy_manager.for_slot(i) for i in range(ceiling)]
    pool = BrowserPool(settings)
    await pool.start(proxies, ceiling, active=boot)

    warm_cold_sem = asyncio.Semaphore(settings.warm_cold_max_inflight)
    tasks = [
        asyncio.create_task(scheduler_loop(settings, queue, stop), name="scheduler"),
    ]
    for i in range(ceiling):
        tasks.append(
            asyncio.create_task(
                _worker_loop(i, settings, queue, pool, proxy_manager, stop, metrics, warm_cold_sem),
                name=f"worker-{i}",
            )
        )

    async def _status() -> None:
        while not stop.is_set():
            await asyncio.sleep(15)
            async with session_scope() as session:
                counts = await PostRepo(session, settings).count_by_tier()
            snap = metrics.snapshot()
            table = Table(title="fb-poller PA1 status")
            table.add_column("metric")
            table.add_column("value")
            table.add_row("tiers", str(counts))
            table.add_row("queue", str(queue.qsize()))
            table.add_row("jobs", str(snap["jobs"]))
            table.add_row("success_rate", str(snap["success_rate"]))
            table.add_row("p50/p95_ms", f"{snap['p50_ms']}/{snap['p95_ms']}")
            table.add_row("inserted", str(snap["inserted"]))
            table.add_row("errors", str(snap["errors"]))
            table.add_row("ready_for_30s", str(snap["ready_for_30s"]))
            console.print(table)

    async def _watch_cap() -> None:
        while not stop.is_set():
            if await _pace(stop, 30):
                return
            current = read_worker_cap(settings.data_dir)
            desired = ceiling if current is None else max(1, min(ceiling, current))
            if desired != pool.active_limit:
                console.log(f"[runner] trần worker {pool.active_limit} → {desired}")
                await pool.set_active(desired)
            _apply_interval(settings)
            _write_layout_alert(settings)
            _write_machine(settings, pool, proxy_manager)

    async def _browser_log() -> None:
        while not stop.is_set():
            try:
                record_browser_sample(settings.data_dir)
                _apply_interval(settings)
                _write_layout_alert(settings)
                _write_machine(settings, pool, proxy_manager)
            except OSError:
                pass
            if await _pace(stop, 3600):
                return

    tasks.append(asyncio.create_task(_status(), name="status"))
    tasks.append(asyncio.create_task(_watch_cap(), name="speed-cap"))
    tasks.append(asyncio.create_task(_browser_log(), name="browser-log"))

    loop = asyncio.get_running_loop()

    def _ask_stop() -> None:
        console.log("[runner] shutdown signal")
        stop.set()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, _ask_stop)
        except NotImplementedError:
            pass

    try:
        while not stop.is_set():
            await asyncio.sleep(0.5)
    finally:
        stop.set()
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await pool.close()
        console.print(metrics.snapshot())
