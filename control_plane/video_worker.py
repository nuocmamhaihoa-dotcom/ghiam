"""Đọc video trong hàng đợi. Đóng trình duyệt không dừng việc này.

Một nhóm tiến trình đọc khung dùng chung cho mọi video, mỗi tiến trình một
nhân, chừa một nhân cho trang web. Vài luồng nhận video và tách khung; khung
của video nào vào trước thì được đọc trước. Chỉ có một video thì cả nhóm
cùng đọc video đó, nên một video dài không còn nằm trên một nhân.
"""

from __future__ import annotations

import functools
import hashlib
import multiprocessing
import os
import shutil
import tempfile
import threading
import time
from concurrent.futures import BrokenExecutor, ProcessPoolExecutor
from pathlib import Path

from doc_video.frame import FrameRead
from doc_video.pipeline import read_video
from doc_video.video import SECOND_EXTRA_PHASE, catchup_phase, disk_full, extract_gap_stills

from control_plane.results_out import webhook_loop
from control_plane.self_heal import heal_once
from control_plane.screen_table import Review, Row, Table, Unopened, merge_tables
from control_plane.settings import settings
from control_plane.video_shrink import DEFAULT_CRF, drop_stale_temps, shrink
from control_plane.video_store import (
    adopt_shrunk,
    backfill_video_counts,
    PASS_SECOND,
    PASS_THIRD,
    abandon_third_pass,
    catchup_slot_due,
    claim,
    confirm_open_profiles,
    gap_times,
    offer_second_retry,
    offer_catchup_retry,
    offer_third_retry,
    offer_second_pass,
    offer_third_pass,
    park_third_pass,
    drop_orphan_small,
    guard_disk,
    defer_for_disk,
    fail,
    feeder_count,
    finish,
    fresh_video_waiting,
    note_reader_build,
    get_meta,
    init_db,
    merge_close_results,
    next_to_shrink,
    prune_old_videos,
    report_progress,
    abandon_second_pass,
    reader_is_busy,
    reader_sources_newer,
    requeue,
    requeue_running,
    shrink_failed,
    touch_heartbeat,
    worker_count,
)


def scan_paths(
    paths: list[Path],
    submit=None,
    work_dir: Path | None = None,
    progress=None,
    make_room=None,
    phase: float = 0.0,
    also_phase: float = 0.0,
    clocks: dict[str, float] | None = None,
    hold=None,
) -> tuple[Table, list[FrameRead]]:
    """Đọc bằng doc_video rồi đổi sang dạng bảng mà kho kết quả đang lưu."""
    extra: dict[str, object] = {}
    if progress is not None:
        extra["progress"] = progress
    if make_room is not None:
        extra["make_room"] = make_room
    if phase:
        extra["phase"] = phase
    if also_phase:
        extra["also_phase"] = also_phase
    if clocks:
        extra["clocks"] = clocks
    if hold is not None:
        extra["hold"] = hold
    result, frames = read_video(paths, submit=submit, work_dir=work_dir, **extra)
    table = Table(
        rows=[Row(row.phone, row.name, row.handle) for row in result.rows],
        review=[Review(item.phone, item.list_name, item.profile_name, item.handle, item.reason) for item in result.review],
        unopened=[Unopened(phone, name) for phone, name in result.unopened],
    )
    return table, frames


def _drop_old_parts(folder: Path) -> None:
    """File tạm của lần tải bị đứt hơn 30 phút. Bản thu nhỏ đang ghi sống hết hạn ffmpeg."""
    drop_stale_temps(folder)


def keep_newest_videos(db_path: Path) -> None:
    """Giữ video mới. Khi ổ đĩa vượt mức, xóa bản tải dở đã cũ và video đã đọc xong."""
    try:
        guard_disk(db_path, settings.video_dir, percent=settings.video_disk_percent)
        prune_old_videos(
            db_path,
            settings.video_dir,
            percent=settings.video_disk_percent,
            protect_newest=True,
        )
    except OSError as exc:
        print(f"Chưa dọn được video cũ: {exc}", flush=True)


def heartbeat_path() -> Path:
    return settings.data_dir / "video-worker.heartbeat"


# Chỗ trống cần có trước mỗi lần đọc, đủ cho video dài và thư mục khung giữa.
FRAME_ROOM = 8 * 1024 * 1024 * 1024
# Chung cho mọi luồng đọc: video vừa hết chỗ không bị nhận lại ngay.
_disk_pause: dict[int, float] = {}
_disk_pause_lock = threading.Lock()


def _paused_for_disk(video_id: int) -> bool:
    with _disk_pause_lock:
        return _disk_pause.get(video_id, 0) > time.time()


def _pause_for_disk(video_id: int) -> None:
    with _disk_pause_lock:
        _disk_pause[video_id] = time.time() + 60


def _clear_disk_pause(video_id: int) -> None:
    with _disk_pause_lock:
        _disk_pause.pop(video_id, None)


def _free_for_frames(db_path: Path, need: int) -> None:
    """Xóa video đã đọc xong cho đến khi còn đủ chỗ cắt khung. Video đang chờ không bị xóa."""
    try:
        guard_disk(
            db_path,
            settings.video_dir,
            percent=settings.video_disk_percent,
            floor=max(int(need), 2 * 1024 * 1024 * 1024),
        )
    except Exception as exc:
        print(f"Chưa giải phóng được chỗ cắt khung: {type(exc).__name__}", flush=True)


# Công tắc trong video.db, mặc định tắt. Chỉ bật khi cổng chống lùi đạt với đúng mức nén này.
SHRINK_KEY = "video_shrink"
SHRINK_CRF_KEY = "video_shrink_crf"


def shrink_setting(db_path: Path) -> tuple[bool, int]:
    enabled = get_meta(db_path, SHRINK_KEY, "off") == "on"
    try:
        crf = int(get_meta(db_path, SHRINK_CRF_KEY, str(DEFAULT_CRF)))
    except ValueError:
        crf = DEFAULT_CRF
    return enabled, max(0, min(30, crf))


def _file_sha256(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def shrink_next(db_path: Path, crf: int, shrinker=shrink) -> bool:
    """Thu nhỏ một video đang chờ. Trả về False khi không còn video nào cần thu nhỏ."""
    job = next_to_shrink(db_path)
    if job is None:
        return False
    video_id = int(job["id"])
    source = Path(str(job["path"]))
    if not source.is_file():
        shrink_failed(db_path, video_id)
        return True
    temporary = source.with_name(f"up-shrink-{video_id}.mp4")
    started = time.monotonic()
    if not shrinker(source, temporary, crf=crf):
        shrink_failed(db_path, video_id)
        print(f"Video {video_id} chưa thu nhỏ được. Giữ file gốc.", flush=True)
        return True
    before = int(job["bytes"])
    after = temporary.stat().st_size
    if adopt_shrunk(db_path, video_id, str(source), temporary, _file_sha256(temporary)):
        print(
            f"Video {video_id} thu nhỏ từ {before // 1048576} MB còn {after // 1048576} MB "
            f"trong {time.monotonic() - started:.0f} giây.",
            flush=True,
        )
    return True


def _shrink_loop(db_path: Path, stop: threading.Event) -> None:
    while not stop.is_set():
        worked = False
        try:
            enabled, crf = shrink_setting(db_path)
            worked = enabled and shrink_next(db_path, crf)
        except Exception as exc:
            print(f"Chưa thu nhỏ được video: {type(exc).__name__}: {str(exc)[:200]}", flush=True)
        stop.wait(1.0 if worked else 20.0)


class ProgressWriter:
    """Ghi tiến độ vào cơ sở dữ liệu tối đa mỗi vài giây, và mỗi khi đổi bước. Ghi hỏng thì bỏ qua."""

    def __init__(self, db_path: Path, video_id: int, every: float = 5.0, lease: str = "") -> None:
        self.db_path = db_path
        self.video_id = video_id
        self.every = every
        self.lease = lease
        self.stage = ""
        self.at = 0.0

    def __call__(self, stage: str, done: int, total: int) -> None:
        now = time.monotonic()
        if stage == self.stage and now - self.at < self.every and done < total:
            return
        self.stage = stage
        self.at = now
        try:
            report_progress(self.db_path, self.video_id, stage, done, total, self.lease or None)
        except Exception as exc:
            print(
                f"Chưa ghi được tiến độ video {self.video_id}: {type(exc).__name__}",
                flush=True,
            )


def _uses_reader(scan) -> bool:
    return scan is scan_paths or (isinstance(scan, functools.partial) and scan.func is scan_paths)


class YieldToFresh(Exception):
    """Video hướng 1 đang chờ. Trả hướng đang đọc về hàng, không tính là lỗi."""


def _hold_for(db_path: Path):
    def hold() -> None:
        if fresh_video_waiting(db_path):
            raise YieldToFresh()

    return hold


def _read_one(scan, path, progress, make_room, phase: float, also_phase: float = 0.0, clocks=None, hold=None):
    if _uses_reader(scan):
        return scan(
            [path] if isinstance(path, Path) else path,
            progress=progress,
            make_room=make_room,
            phase=phase,
            also_phase=also_phase,
            clocks=clocks,
            hold=hold,
        )
    return scan([path] if isinstance(path, Path) else path)


def _direction_three(db_path: Path, scan, path: Path, table: Table, frames: list, progress, make_room, video_id: int):
    """Đọc lại số còn thiếu tên hoặc @id, đúng mốc hướng 1 và hai mốc kề.

    Ảnh giữ đúng giây. Video hướng 1 đang chờ thì nhường trước khi tách khung.
    """
    extra_table = None
    extra_frames: list = []
    try:
        if fresh_video_waiting(db_path):
            raise YieldToFresh()
        moments = gap_times(db_path, video_id)
        if not moments:
            return table, frames
        anchor = settings.data_dir / "frames"
        anchor.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="gap-", dir=anchor) as folder:
            stills = extract_gap_stills(path, Path(folder), moments, hold=_hold_for(db_path))
            if not stills:
                return table, frames
            ordered = sorted(stills, key=lambda item: item[1])
            clocks = {str(still): at for still, at in ordered}
            extra_table, extra_frames = _read_one(
                scan,
                [still for still, _at in ordered],
                progress,
                make_room,
                0.0,
                clocks=clocks,
            )
    except YieldToFresh:
        raise
    except BrokenExecutor:
        raise
    except Exception as exc:
        if disk_full(exc):
            raise
        print(
            f"Video {video_id} hướng 3 chưa xong vì khung thiếu ô lỗi: {type(exc).__name__}",
            flush=True,
        )
        raise
    if extra_table is None:
        return table, frames
    return merge_tables(table, extra_table), list(frames) + list(extra_frames)


def run_job(db_path: Path, job: dict[str, object], scan=scan_paths) -> str | None:
    video_id = int(job["id"])
    path = Path(str(job["path"]))
    lease = str(job.get("lease") or "") or None
    started = time.monotonic()
    check = int(job.get("check") or 0)
    try:
        _free_for_frames(db_path, FRAME_ROOM)
        progress = ProgressWriter(db_path, video_id, lease=lease or "")
        make_room = lambda need: _free_for_frames(db_path, need)
        phase = catchup_phase(check)
        hold = _hold_for(db_path) if check in (PASS_SECOND, PASS_THIRD) else None
        if hold is not None:
            hold()
        if check == PASS_SECOND and _uses_reader(scan):
            table, frames = _read_one(
                scan, path, progress, make_room, phase, also_phase=SECOND_EXTRA_PHASE, hold=hold
            )
        else:
            table, frames = _read_one(scan, path, progress, make_room, phase, hold=hold)
        if check == PASS_THIRD and _uses_reader(scan):
            table, frames = _direction_three(db_path, scan, path, table, frames, progress, make_room, video_id)
        if not finish(db_path, video_id, table, lease=lease, frames=frames if _uses_reader(scan) else None):
            print(f"Video {video_id} không còn thuộc lượt đọc này. Không ghi đè kết quả.", flush=True)
            return None
    except YieldToFresh:
        requeue(db_path, video_id, lease)
        print(f"Video {video_id} nhường video mới. Sẽ đọc tiếp khi tới lượt.", flush=True)
        return "yield"
    except BrokenExecutor:
        requeue(db_path, video_id, lease)
        raise
    except Exception as exc:
        if disk_full(exc):
            _pause_for_disk(video_id)
            _free_for_frames(db_path, FRAME_ROOM)
            if defer_for_disk(db_path, video_id, lease):
                print(f"Video {video_id} tạm nhường chỗ vì đĩa chặt. Sẽ đọc lại.", flush=True)
                return "disk"
            _clear_disk_pause(video_id)
            print(
                f"Video {video_id} hết chỗ ở lượt đọc cũ sau {time.monotonic() - started:.0f} giây, "
                "video đã sang lượt khác nên không hoãn.",
                flush=True,
            )
            return None
        message = str(exc) or "Không đọc được video."
        if check == PASS_THIRD:
            if abandon_third_pass(db_path, video_id, lease):
                print(
                    f"Video {video_id} hướng 3 bỏ qua sau {time.monotonic() - started:.0f} giây. "
                    "Kết quả đã lưu giữ nguyên.",
                    flush=True,
                )
            return None
        if check == PASS_SECOND:
            if abandon_second_pass(db_path, video_id, lease):
                print(
                    f"Video {video_id} hướng 2 bỏ qua sau {time.monotonic() - started:.0f} giây. "
                    "Kết quả hướng 1 giữ nguyên.",
                    flush=True,
                )
            return None
        if fail(db_path, video_id, message, lease):
            print(f"Video {video_id} lỗi sau {time.monotonic() - started:.0f} giây: {message[:300]}", flush=True)
        else:
            print(
                f"Video {video_id} lỗi ở lượt đọc cũ sau {time.monotonic() - started:.0f} giây, "
                f"video đã sang lượt khác nên không đánh lỗi: {message[:300]}",
                flush=True,
            )
        keep_newest_videos(db_path)
        return None
    keep_newest_videos(db_path)
    if check == PASS_THIRD:
        print(
            f"Video {video_id} hướng 3 xong trong {time.monotonic() - started:.0f} giây, {len(frames)} khung.",
            flush=True,
        )
        return None
    if check == PASS_SECOND:
        print(
            f"Video {video_id} hướng 2 xong trong {time.monotonic() - started:.0f} giây, {len(frames)} khung.",
            flush=True,
        )
        return None
    if check:
        print(
            f"Video {video_id} kiểm xong trong {time.monotonic() - started:.0f} giây, {len(frames)} khung.",
            flush=True,
        )
        return None
    print(
        f"Video {video_id} xong trong {time.monotonic() - started:.0f} giây, {len(frames)} khung: "
        f"{len(table.rows)} hàng đủ, {len(table.review)} cần xem, {len(table.unopened)} chưa mở hồ sơ.",
        flush=True,
    )
    return None


def _feed(db_path: Path, pool: ProcessPoolExecutor, work_dir: Path, stop: threading.Event, broken: threading.Event) -> None:
    scan = functools.partial(
        scan_paths,
        submit=pool.submit,
        work_dir=work_dir,
        make_room=lambda need: _free_for_frames(db_path, need),
    )
    current: dict[str, object] | None = None
    try:
        while not stop.is_set():
            touch_heartbeat(heartbeat_path())
            try:
                park_third_pass(db_path)
                if catchup_slot_due(db_path):
                    offer_second_pass(db_path, force=True)
            except Exception as exc:
                print(f"Chưa nhường được hướng 3: {type(exc).__name__}", flush=True)
            current = claim(db_path, os.getpid())
            if current is None:
                try:
                    if (
                        offer_second_pass(db_path) is None
                        and offer_second_retry(db_path) is None
                        and offer_third_pass(db_path) is None
                        and offer_third_retry(db_path) is None
                    ):
                        offer_catchup_retry(db_path)
                except Exception as exc:
                    print(f"Chưa xếp được lượt đọc sau: {type(exc).__name__}", flush=True)
                stop.wait(1.0)
                continue
            video_id = int(current["id"])
            if _paused_for_disk(video_id):
                requeue(db_path, video_id, str(current.get("lease") or "") or None)
                current = None
                stop.wait(5)
                continue
            try:
                outcome = run_job(db_path, current, scan)
            except BrokenExecutor:
                # run_job đã đưa video về hàng đợi.
                current = None
                broken.set()
                return
            if outcome == "disk":
                _pause_for_disk(video_id)
            current = None
    finally:
        # Luồng nhận video chết giữa chừng mà tiến trình vẫn sống thì recover_dead không cứu được.
        if current is not None:
            requeue(db_path, int(current["id"]), str(current.get("lease") or "") or None)


def main() -> None:
    db_path = settings.video_db_path
    init_db(db_path)
    note_reader_build(db_path)
    booted = time.time()
    merge_close_results(db_path)
    requeue_running(db_path, os.getpid())
    work_dir = settings.data_dir / "frames"
    shutil.rmtree(work_dir, ignore_errors=True)
    work_dir.mkdir(parents=True, exist_ok=True)
    drop_orphan_small(db_path, settings.video_dir)
    count = worker_count()
    feeders = feeder_count()
    if feeders == 1:
        print(f"Đọc từng video một, bằng {count} tiến trình. Video còn lại nằm trong hàng chờ.", flush=True)
    else:
        print(f"Đọc {feeders} video cùng lúc, bằng {count} tiến trình.", flush=True)
    stop = threading.Event()
    broken = threading.Event()
    restart = False
    last_sweep = 0.0
    context = multiprocessing.get_context("spawn")
    # Không dùng max_tasks_per_child: khi mọi tiến trình đọc cùng hết lượt, nhóm không mở tiến trình mới
    # và lần đọc treo mãi (đã gặp trên VPS với Python 3.12).
    with ProcessPoolExecutor(max_workers=count, mp_context=context) as pool:
        threads: list[threading.Thread] = []

        def start_feeder() -> threading.Thread:
            thread = threading.Thread(target=_feed, args=(db_path, pool, work_dir, stop, broken), daemon=True)
            thread.start()
            return thread

        threads = [start_feeder() for _ in range(feeders)]
        threading.Thread(target=_shrink_loop, args=(db_path, stop), daemon=True).start()
        threading.Thread(target=webhook_loop, args=(db_path, stop), daemon=True).start()
        while not broken.is_set():
            touch_heartbeat(heartbeat_path())
            now = time.monotonic()
            if now - last_sweep >= 60:
                last_sweep = now
                try:
                    for line in heal_once(
                        db_path,
                        settings.video_dir,
                        heartbeat_path(),
                        frames_dir=settings.data_dir / "frames",
                    ):
                        print(line, flush=True)
                except Exception as exc:
                    print(f"Chưa tự sửa được: {type(exc).__name__}", flush=True)
                _drop_old_parts(settings.video_dir)
                keep_newest_videos(db_path)
                backfill_video_counts(db_path)
                confirm_open_profiles(db_path)
                if reader_sources_newer(booted) and not reader_is_busy(db_path, os.getpid()):
                    print("Có bản đọc mới và không có video đang đọc. Khởi động lại bộ đọc.", flush=True)
                    restart = True
                    stop.set()
                    break
            for index, thread in enumerate(threads):
                if not thread.is_alive() and not broken.is_set():
                    threads[index] = start_feeder()
            time.sleep(2)
        stop.set()
        for thread in threads:
            thread.join(timeout=30)
    if restart:
        raise SystemExit(0)
    # Một tiến trình đọc chết giữa chừng làm hỏng cả nhóm. Thoát để systemd khởi động lại sạch sẽ.
    raise SystemExit(1)


if __name__ == "__main__":
    main()
