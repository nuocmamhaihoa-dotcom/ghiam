"""Tái tạo cuộc gọi và âm thanh từ file ghi âm đã lưu trên PC."""

from __future__ import annotations

import hashlib
import shutil
import subprocess
from pathlib import Path
from typing import Any

from control_plane.call_learn import cut_clip
from control_plane.customers import collapse
from control_plane.pc_file_research import find_report
from control_plane.voice_recreate import concat_wavs

METHODS = (
    {
        "id": "goc",
        "name": "Phát lại nguyên file ghi âm",
        "detail": "Giữ nguyên cuộc gọi đã lưu, không cắt.",
    },
    {
        "id": "cuoc_goi",
        "name": "Tái tạo cuộc gọi theo từng lượt",
        "detail": "Cắt từng lượt nhân viên và khách theo mốc thời gian, rồi ghép lại đúng thứ tự và khoảng nghỉ.",
    },
    {
        "id": "nhan_vien",
        "name": "Tái tạo phần nhân viên",
        "detail": "Chỉ ghép các lượt nhân viên đã lưu để nghe lại cách sale nói.",
    },
    {
        "id": "khach",
        "name": "Tái tạo phần khách",
        "detail": "Chỉ ghép các lượt khách để đối chiếu. Không đưa giọng khách vào kho gọi đi.",
    },
    {
        "id": "lam_sach",
        "name": "Làm sạch và chuẩn hóa âm thanh",
        "detail": "Lọc nhiễu điện thoại, cân âm lượng, xuất lại file nghe rõ hơn.",
    },
    {
        "id": "cau",
        "name": "Tái tạo một câu bằng giọng nhân viên",
        "detail": "Ghép clip đã cắt. Nếu câu chưa có trong ghi âm thì phát câu nhân viên gần nhất.",
    },
)


def method_catalog() -> list[dict[str, str]]:
    return [dict(item) for item in METHODS]


def _safe_name(name: str) -> str:
    return Path(str(name or "")).name


def _source_file(recordings_dir: Path, name: str) -> Path | None:
    safe = _safe_name(name)
    if not safe:
        return None
    path = recordings_dir / safe
    try:
        root = recordings_dir.resolve()
        resolved = path.resolve()
    except OSError:
        return None
    if resolved.is_file() and resolved.is_relative_to(root):
        return resolved
    return None


def _render_name(file_name: str, mode: str) -> str:
    digest = hashlib.sha256(f"{file_name}|{mode}".encode("utf-8")).hexdigest()[:16]
    return f"call-{mode}-{digest}.wav"


def _ok(dest: Path, *, mode: str, file_name: str, detail: str, turns: int = 0) -> dict[str, Any]:
    return {
        "ok": dest.is_file() and dest.stat().st_size > 80,
        "mode": mode,
        "fileName": file_name,
        "turns": turns,
        "detail": detail,
        "renderName": dest.name,
        "audioUrl": f"/v1/pc/voice/renders/{dest.name}",
    }


def _clean_audio(source: Path, dest: Path) -> bool:
    if shutil.which("ffmpeg") is None:
        return False
    dest.parent.mkdir(parents=True, exist_ok=True)
    done = subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-i",
            str(source),
            "-af",
            "highpass=f=80,lowpass=f=3800,loudnorm=I=-16:TP=-1.5:LRA=11",
            "-ac",
            "1",
            "-ar",
            "16000",
            str(dest),
        ],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    return done.returncode == 0 and dest.is_file() and dest.stat().st_size > 80


def _silence(dest: Path, seconds: float) -> bool:
    duration = max(0.04, min(2.5, float(seconds)))
    done = subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"anullsrc=r=16000:cl=mono:d={duration:.3f}",
            str(dest),
        ],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    return done.returncode == 0 and dest.is_file()


def _turns(report: dict[str, Any] | None, role: str = "") -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for turn in (report or {}).get("turns") or []:
        if not isinstance(turn, dict):
            continue
        if turn.get("start") is None or turn.get("end") is None:
            continue
        if role and str(turn.get("role") or "") != role:
            continue
        start = float(turn["start"])
        end = float(turn["end"])
        if end - start < 0.25:
            continue
        rows.append({"role": turn.get("role") or "", "start": start, "end": end, "text": turn.get("text") or ""})
    rows.sort(key=lambda item: item["start"])
    return rows


def rebuild_call(
    recordings_dir: Path,
    output_dir: Path,
    file_name: str,
    mode: str,
) -> dict[str, Any]:
    wanted = _safe_name(file_name)
    source = _source_file(recordings_dir, wanted)
    if source is None:
        return {"ok": False, "reason": "Không thấy file ghi âm đã lưu.", "fileName": wanted, "mode": mode}
    render_dir = output_dir / "renders"
    render_dir.mkdir(parents=True, exist_ok=True)
    dest = render_dir / _render_name(wanted, mode)
    if mode == "goc":
        shutil.copy2(source, dest)
        return _ok(dest, mode=mode, file_name=wanted, detail="Đã lấy nguyên file ghi âm đã lưu.")
    if mode == "lam_sach":
        if not _clean_audio(source, dest):
            return {"ok": False, "reason": "Chưa làm sạch được âm thanh. Cần ffmpeg.", "fileName": wanted, "mode": mode}
        return _ok(dest, mode=mode, file_name=wanted, detail="Đã lọc nhiễu và cân âm lượng.")
    report = find_report(output_dir, wanted)
    role = {"nhan_vien": "agent", "khach": "customer"}.get(mode, "")
    turns = _turns(report, role=role)
    if mode not in {"cuoc_goi", "nhan_vien", "khach"}:
        return {"ok": False, "reason": "Chưa có cách tái tạo này.", "fileName": wanted, "mode": mode}
    if not turns:
        return {
            "ok": False,
            "reason": "File này chưa có mốc từng lượt nói. Hãy phân tích lại file rồi tái tạo cuộc gọi.",
            "fileName": wanted,
            "mode": mode,
        }
    work = render_dir / f"work-{dest.stem}"
    if work.exists():
        shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True, exist_ok=True)
    pieces: list[Path] = []
    previous_end = turns[0]["start"]
    try:
        for index, turn in enumerate(turns):
            gap = float(turn["start"]) - float(previous_end)
            if mode == "cuoc_goi" and gap >= 0.12:
                silence = work / f"{index:03d}-gap.wav"
                if _silence(silence, gap):
                    pieces.append(silence)
            piece = work / f"{index:03d}.wav"
            if cut_clip(source, piece, float(turn["start"]), float(turn["end"])):
                pieces.append(piece)
            previous_end = float(turn["end"])
        if not pieces or not concat_wavs(pieces, dest, pause_sec=0.0):
            return {"ok": False, "reason": "Chưa ghép được các lượt nói từ file ghi âm.", "fileName": wanted, "mode": mode}
    finally:
        shutil.rmtree(work, ignore_errors=True)
    labels = {
        "cuoc_goi": "Đã tái tạo cuộc gọi theo từng lượt đã lưu.",
        "nhan_vien": "Đã tái tạo phần nhân viên từ file ghi âm.",
        "khach": "Đã tái tạo phần khách để đối chiếu.",
    }
    return _ok(dest, mode=mode, file_name=wanted, detail=labels.get(mode, "Đã tái tạo."), turns=len(turns))
