"""Tải ghi âm về đĩa PC và gom chỉ số phân tích để hiện trên phần mềm."""

from __future__ import annotations

import importlib.util
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import httpx

from control_plane.call_close import AUDIO_SUFFIXES
from control_plane.customers import collapse
from control_plane.pc_voice_clone import clone_profile
from control_plane.pc_voice_lab import collect_audio_files, load_saved_reports, load_state

ROOT = Path(__file__).resolve().parents[1]
ProgressCb = Callable[[dict[str, Any]], None]


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def format_bytes(n: int | float) -> str:
    value = float(n or 0)
    if value >= 1024**3:
        return f"{value / 1024**3:.2f} GB"
    if value >= 1024**2:
        return f"{value / 1024**2:.1f} MB"
    if value >= 1024:
        return f"{value / 1024:.0f} KB"
    return f"{int(value)} B"


def format_duration(sec: float) -> str:
    value = float(sec or 0)
    if value >= 3600:
        return f"{value / 3600:.1f} giờ"
    if value >= 60:
        return f"{value / 60:.1f} phút"
    return f"{value:.0f} giây"


def empty_download() -> dict[str, Any]:
    zero = {"listed": 0, "downloaded": 0, "skipped": 0, "failed": 0, "bytes": 0, "reason": ""}
    return {
        "running": False,
        "phase": "idle",
        "source": "",
        "sources": [],
        "listed": 0,
        "downloaded": 0,
        "skipped": 0,
        "failed": 0,
        "bytes": 0,
        "current": "",
        "error": "",
        "at": utcnow(),
        "ity": dict(zero),
        "hub": dict(zero),
    }


def has_ity_credentials() -> bool:
    return bool(_ity_accounts())


def _ity_accounts() -> list[tuple[str, str]]:
    script = ROOT / "scripts" / "import_ity_recordings.py"
    module = _load_ity_module(script)
    if module is None:
        return []
    try:
        return list(module.accounts_from_env() or [])
    except Exception:  # noqa: BLE001
        return []


def _load_ity_module(script: Path) -> Any | None:
    if not script.is_file():
        return None
    spec = importlib.util.spec_from_file_location("import_ity_recordings", script)
    if spec is None or spec.loader is None:
        return None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _avg(values: list[float]) -> float:
    if not values:
        return 0.0
    return round(sum(values) / len(values), 2)


def _median(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return round(ordered[len(ordered) // 2], 2)


def _bump(counter: dict[str, int], key: str, amount: int = 1) -> None:
    label = collapse(key)
    if not label:
        return
    counter[label] = int(counter.get(label) or 0) + amount


def _safe_name(name: str, fallback: str) -> str:
    raw = Path(collapse(name) or fallback).name
    raw = raw.replace("\x00", "").strip() or fallback
    if raw in {".", ".."}:
        return fallback
    return raw


def _index_path(output_dir: Path) -> Path:
    return output_dir / "file-index.json"


def _load_index(output_dir: Path) -> dict[str, Any]:
    path = _index_path(output_dir)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def _save_index(output_dir: Path, index: dict[str, Any]) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    _index_path(output_dir).write_text(json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8")


def inventory_disk(recordings_dir: Path, output_dir: Path, reports: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    files = collect_audio_files(recordings_dir)
    analyzed_hashes = load_state(output_dir / "state.json")
    saved = reports if reports is not None else load_saved_reports(output_dir)
    known_names: set[str] = set()
    known_hashes: set[str] = set(analyzed_hashes)
    for report in saved:
        file_info = report.get("file") if isinstance(report.get("file"), dict) else {}
        name = collapse(file_info.get("originalName") or "")
        if name:
            known_names.add(name)
            known_names.add(Path(name).stem)
        digest = collapse(file_info.get("sha256") or "")
        if digest:
            known_hashes.add(digest)
    index = _load_index(output_dir)
    by_ext: dict[str, int] = {}
    pending = 0
    analyzed_on_disk = 0
    total_bytes = 0
    fresh_index: dict[str, Any] = dict(index)
    disk_files: list[dict[str, Any]] = []
    for path in files:
        suffix = path.suffix.lower()
        by_ext[suffix] = int(by_ext.get(suffix) or 0) + 1
        try:
            stat = path.stat()
        except OSError:
            continue
        total_bytes += int(stat.st_size)
        key = str(path)
        prev = index.get(key) if isinstance(index.get(key), dict) else None
        digest = collapse((prev or {}).get("sha256") or "")
        same = (
            prev
            and int(prev.get("size") or 0) == int(stat.st_size)
            and int(prev.get("mtime") or 0) == int(stat.st_mtime)
        )
        if not same:
            digest = ""
            fresh_index[key] = {"size": int(stat.st_size), "mtime": int(stat.st_mtime), "name": path.name, "sha256": digest}
        matched = path.name in known_names or path.stem in known_names or (digest and digest in known_hashes)
        if matched:
            analyzed_on_disk += 1
        else:
            pending += 1
        disk_files.append(
            {
                "name": path.name,
                "ext": suffix,
                "size": int(stat.st_size),
                "sizeLabel": format_bytes(stat.st_size),
                "mtime": int(stat.st_mtime),
                "analyzed": matched,
                "pending": not matched,
            }
        )
    disk_files.sort(key=lambda item: -int(item.get("mtime") or 0))
    if files:
        _save_index(output_dir, fresh_index)
    return {
        "filesOnDisk": len(files),
        "bytesOnDisk": total_bytes,
        "bytesOnDiskLabel": format_bytes(total_bytes),
        "byExt": by_ext,
        "filesPending": pending,
        "filesAnalyzedOnDisk": analyzed_on_disk,
        "diskFiles": disk_files[:200],
    }


def _what_learned(report: dict[str, Any]) -> str:
    intel = report.get("intel") if isinstance(report.get("intel"), dict) else {}
    parts: list[str] = []
    if report.get("hasTranscript"):
        parts.append("có lời thoại")
    else:
        parts.append("chưa có lời thoại")
    if report.get("aligned"):
        parts.append("đã khớp giờ")
    clips = list(report.get("clips") or [])
    if clips:
        parts.append(f"{len(clips)} clip NV")
    lessons = list(report.get("lessons") or [])
    if lessons:
        kinds = sorted({collapse(item.get("kind") or "") for item in lessons if collapse(item.get("kind") or "")})
        extra = f" ({', '.join(kinds[:4])})" if kinds else ""
        parts.append(f"{len(lessons)} bài học{extra}")
    outcome = collapse(report.get("outcome") or "")
    if outcome:
        parts.append(f"kết quả {outcome}")
    topics = [collapse(item) for item in (intel.get("objectionTopics") or []) if collapse(item)]
    if topics:
        parts.append("phản đối: " + ", ".join(topics[:4]))
    if report.get("discountLeak"):
        parts.append("lộ giảm giá — không học câu đó")
    amd = collapse(intel.get("amdLabel") or "")
    if amd:
        parts.append(amd)
    signals = intel.get("buyingSignals") or []
    if signals:
        parts.append(f"{len(signals)} tín hiệu mua")
    clone = report.get("voiceClone") if isinstance(report.get("voiceClone"), dict) else {}
    if clone:
        parts.append("tái tạo " + str(clone.get("tier") or "chua_du") + " · điểm " + str(clone.get("score") or 0))
    return " · ".join(parts) or "đã đo audio"


def _file_row(report: dict[str, Any]) -> dict[str, Any]:
    file_info = report.get("file") if isinstance(report.get("file"), dict) else {}
    audio = report.get("audio") if isinstance(report.get("audio"), dict) else {}
    silence = report.get("silence") if isinstance(report.get("silence"), dict) else {}
    convo = report.get("conversation") if isinstance(report.get("conversation"), dict) else {}
    intel = report.get("intel") if isinstance(report.get("intel"), dict) else {}
    quality = report.get("quality") if isinstance(report.get("quality"), dict) else {}
    profile = report.get("voiceProfile") if isinstance(report.get("voiceProfile"), dict) else {}
    clone = report.get("voiceClone") if isinstance(report.get("voiceClone"), dict) else {}
    if not clone:
        clone = clone_profile(report)
    lessons = list(report.get("lessons") or [])
    clips = list(report.get("clips") or [])
    duration = float(file_info.get("durationSec") or 0)
    return {
        "name": file_info.get("originalName") or "",
        "recordingId": report.get("recordingId") or "",
        "durationSec": round(duration, 1),
        "durationLabel": format_duration(duration),
        "byteSize": int(file_info.get("byteSize") or 0),
        "snrDb": round(float(audio.get("snrDb") or 0), 1),
        "quality": int(quality.get("score") or 0),
        "callScore": int(intel.get("score") or 0),
        "outcome": report.get("outcome") or "",
        "status": report.get("status") or "",
        "clips": len(clips),
        "lessons": len(lessons),
        "aligned": bool(report.get("aligned")),
        "hasTranscript": bool(report.get("hasTranscript")),
        "discountLeak": bool(report.get("discountLeak")),
        "objections": list(intel.get("objectionTopics") or []),
        "amd": intel.get("amdLabel") or "",
        "pitchHz": round(float(profile.get("medianPitchHz") or audio.get("pitchHz") or 0), 1),
        "speechRatio": round(float(silence.get("speechRatio") or 0), 3),
        "agentTurns": int(convo.get("agentTurns") or 0),
        "customerTurns": int(convo.get("customerTurns") or 0),
        "cloneScore": int(clone.get("score") or 0),
        "cloneTier": clone.get("tier") or "",
        "cloneReady": bool(clone.get("ready")),
        "hnrDb": clone.get("hnrDb") or 0,
        "cleanAgentSec": clone.get("cleanAgentSec") or 0,
        "formantF1Hz": clone.get("formantF1Hz") or 0,
        "formantF2Hz": clone.get("formantF2Hz") or 0,
        "pitchRangeHz": clone.get("pitchRangeHz") or 0,
        "fillerRate": clone.get("fillerRate") or 0,
        "pauseAfterAgentSec": clone.get("pauseAfterAgentSec") or 0,
        "toneKinds": clone.get("toneKinds") or 0,
        "bestClipText": clone.get("bestClipText") or "",
        "cloneBlockers": list(clone.get("blockers") or []),
        "what": _what_learned({**report, "voiceClone": clone}),
    }


def lab_dashboard(
    recordings_dir: Path,
    output_dir: Path,
    *,
    download: dict[str, Any] | None = None,
    recent_limit: int = 200,
) -> dict[str, Any]:
    reports = load_saved_reports(output_dir)
    inventory = inventory_disk(recordings_dir, output_dir, reports=reports)
    summary: dict[str, Any] = {}
    summary_path = output_dir / "summary.json"
    if summary_path.is_file():
        try:
            loaded = json.loads(summary_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                summary = loaded
        except json.JSONDecodeError:
            summary = {}
    quality_scores = [float((report.get("quality") or {}).get("score") or 0) for report in reports]
    call_scores = [float((report.get("intel") or {}).get("score") or 0) for report in reports]
    snrs = [float((report.get("audio") or {}).get("snrDb") or 0) for report in reports]
    volumes = [float((report.get("audio") or {}).get("meanVolumeDb") or 0) for report in reports if (report.get("audio") or {}).get("meanVolumeDb") is not None]
    speech_ratios = [float((report.get("silence") or {}).get("speechRatio") or 0) for report in reports]
    silence_ratios = [float((report.get("silence") or {}).get("silenceRatio") or 0) for report in reports]
    longest_silence = [float((report.get("silence") or {}).get("longestSilenceSec") or 0) for report in reports]
    clipping = [float((report.get("audio") or {}).get("clippingRatio") or 0) for report in reports]
    talk_customer = [float((report.get("conversation") or {}).get("talkRatioCustomer") or 0) for report in reports if (report.get("conversation") or {}).get("talkRatioCustomer") is not None]
    barge = [int((report.get("diarization") or {}).get("bargeInCount") or 0) for report in reports]
    overlap = [float((report.get("diarization") or {}).get("overlapSec") or 0) for report in reports]
    stt_conf = [float((report.get("stt") or {}).get("confidence") or 0) for report in reports if (report.get("stt") or {}).get("confidence")]
    durations = [float((report.get("file") or {}).get("durationSec") or 0) for report in reports]
    talk_agent = [float((report.get("conversation") or {}).get("talkRatioAgent") or 0) for report in reports if (report.get("conversation") or {}).get("talkRatioAgent")]
    pitches = [
        float(item.get("pitchHz") or 0)
        for report in reports
        for item in (report.get("clips") or [])
        if item.get("pitchHz")
    ]
    jitters = [float(item.get("jitter") or 0) for report in reports for item in (report.get("clips") or []) if item.get("jitter")]
    shimmers = [float(item.get("shimmer") or 0) for report in reports for item in (report.get("clips") or []) if item.get("shimmer")]
    outcomes: dict[str, int] = {}
    objections: dict[str, int] = {}
    lesson_kinds: dict[str, int] = {}
    amd_labels: dict[str, int] = {}
    sentiments: dict[str, int] = {}
    sample_lines: list[str] = []
    seen_lines: set[str] = set()
    lessons_total = 0
    clips_kept = 0
    clips_rejected = 0
    aligned = 0
    with_transcript = 0
    leaks = 0
    buying = 0
    unanswered = 0
    ready = 0
    clone_scores: list[float] = []
    hnr_values: list[float] = []
    pitch_ranges: list[float] = []
    clean_agent_sec = 0.0
    clone_ready = 0
    clone_pending = 0
    telephony_files = 0
    clone_tiers: dict[str, int] = {}
    for report in reports:
        if report.get("status") == "ready":
            ready += 1
        if report.get("aligned"):
            aligned += 1
        if report.get("hasTranscript"):
            with_transcript += 1
        if report.get("discountLeak"):
            leaks += 1
        clips_kept += len(report.get("clips") or [])
        clips_rejected += int((report.get("voiceProfile") or {}).get("rejectedClips") or 0)
        _bump(outcomes, str(report.get("outcome") or "chưa_gán"))
        intel = report.get("intel") if isinstance(report.get("intel"), dict) else {}
        _bump(amd_labels, str(intel.get("amdLabel") or ""))
        _bump(sentiments, str(intel.get("sentiment") or ""))
        unanswered += int(intel.get("unansweredQuestions") or 0)
        buying += len(intel.get("buyingSignals") or [])
        for topic in intel.get("objectionTopics") or []:
            _bump(objections, str(topic))
        for lesson in report.get("lessons") or []:
            lessons_total += 1
            _bump(lesson_kinds, str(lesson.get("kind") or ""))
            line = collapse(lesson.get("agentText") or "")
            if line and line not in seen_lines and len(sample_lines) < 8:
                seen_lines.add(line)
                sample_lines.append(line[:180])
        clone = report.get("voiceClone") if isinstance(report.get("voiceClone"), dict) else {}
        if not clone.get("measured"):
            clone_pending += 1
            if not clone:
                clone = clone_profile(report)
        clone_scores.append(float(clone.get("score") or 0))
        if clone.get("hnrDb"):
            hnr_values.append(float(clone.get("hnrDb") or 0))
        if clone.get("pitchRangeHz"):
            pitch_ranges.append(float(clone.get("pitchRangeHz") or 0))
        clean_agent_sec += float(clone.get("cleanAgentSec") or 0)
        if clone.get("ready"):
            clone_ready += 1
        if clone.get("telephonyBand"):
            telephony_files += 1
        _bump(clone_tiers, str(clone.get("tier") or "chua_du"))
    files_analyzed = int(inventory.get("filesAnalyzedOnDisk") or 0)
    files_pending = int(inventory.get("filesPending") or 0)
    reports_count = len(reports)
    duration_total = round(sum(durations), 1)
    download_info = download if isinstance(download, dict) else {}
    dashboard = {
        "at": utcnow(),
        "recordingsDir": str(recordings_dir),
        "filesOnDisk": int(inventory.get("filesOnDisk") or 0),
        "bytesOnDisk": int(inventory.get("bytesOnDisk") or 0),
        "bytesOnDiskLabel": inventory.get("bytesOnDiskLabel") or format_bytes(0),
        "byExt": inventory.get("byExt") or {},
        "filesDownloadedSession": int(download_info.get("downloaded") or 0),
        "filesSkippedSession": int(download_info.get("skipped") or 0),
        "filesFailedSession": int(download_info.get("failed") or 0),
        "bytesDownloadedSession": int(download_info.get("bytes") or 0),
        "filesAnalyzed": files_analyzed,
        "reportsCount": reports_count,
        "filesPending": files_pending,
        "filesReady": ready,
        "filesNeedsReview": max(0, reports_count - ready),
        "avgQuality": float(summary.get("avgQuality") or _avg(quality_scores)),
        "avgCallScore": float(summary.get("avgCallScore") or _avg(call_scores)),
        "medianQuality": _median(quality_scores),
        "medianCallScore": _median(call_scores),
        "avgSnrDb": _avg(snrs),
        "medianSnrDb": _median(snrs),
        "avgMeanVolumeDb": _avg(volumes),
        "avgSpeechRatio": _avg(speech_ratios),
        "avgSilenceRatio": _avg(silence_ratios),
        "avgLongestSilenceSec": _avg(longest_silence),
        "avgClippingRatio": _avg(clipping),
        "avgTalkRatioAgent": _avg(talk_agent),
        "avgTalkRatioCustomer": _avg(talk_customer),
        "bargeInTotal": sum(barge),
        "overlapSecTotal": round(sum(overlap), 1),
        "avgSttConfidence": _avg(stt_conf),
        "durationTotalSec": duration_total,
        "durationTotalLabel": format_duration(duration_total),
        "medianPitchHz": float(summary.get("medianPitchHz") or _median(pitches)),
        "avgJitter": _avg(jitters),
        "avgShimmer": _avg(shimmers),
        "voiceRate": str(summary.get("voiceRate") or ""),
        "clipsKept": int(summary.get("clipsKept") or clips_kept),
        "clipsRejected": int(summary.get("clipsRejected") or clips_rejected),
        "lessons": lessons_total,
        "discountLeaks": int(summary.get("discountLeaks") or leaks),
        "alignedFiles": aligned,
        "transcriptFiles": with_transcript,
        "buyingSignals": buying,
        "unansweredQuestions": unanswered,
        "avgCloneScore": _avg(clone_scores),
        "avgHnrDb": _avg(hnr_values),
        "avgPitchRangeHz": _avg(pitch_ranges),
        "cleanAgentSec": round(clean_agent_sec, 1),
        "cloneReadyFiles": clone_ready,
        "clonePending": clone_pending,
        "telephonyFiles": telephony_files,
        "cloneTiers": dict(sorted(clone_tiers.items(), key=lambda item: (-item[1], item[0]))),
        "outcomes": dict(sorted(outcomes.items(), key=lambda item: (-item[1], item[0]))),
        "objections": dict(sorted(objections.items(), key=lambda item: (-item[1], item[0]))),
        "lessonKinds": dict(sorted(lesson_kinds.items(), key=lambda item: (-item[1], item[0]))),
        "amd": dict(sorted(amd_labels.items(), key=lambda item: (-item[1], item[0]))),
        "sentiment": dict(sorted(sentiments.items(), key=lambda item: (-item[1], item[0]))),
        "learned": {
            "lessons": lessons_total,
            "clipsKept": int(summary.get("clipsKept") or clips_kept),
            "readyFiles": ready,
            "sampleLines": sample_lines,
            "lessonKinds": dict(sorted(lesson_kinds.items(), key=lambda item: (-item[1], item[0]))),
            "objections": dict(sorted(objections.items(), key=lambda item: (-item[1], item[0]))),
            "outcomes": dict(sorted(outcomes.items(), key=lambda item: (-item[1], item[0]))),
        },
        "recent": [_file_row(report) for report in reports[-max(1, int(recent_limit)) :][::-1]] if reports else [],
        "diskFiles": inventory.get("diskFiles") or [],
        "download": {
            "running": bool(download_info.get("running")),
            "phase": download_info.get("phase") or "idle",
            "source": download_info.get("source") or "",
            "listed": int(download_info.get("listed") or 0),
            "current": download_info.get("current") or "",
            "error": download_info.get("error") or "",
        },
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "lab-dashboard.json").write_text(json.dumps(dashboard, ensure_ascii=False, indent=2), encoding="utf-8")
    return dashboard


def resolve_hub_token(hub_url: str, token: str = "") -> str:
    """Lấy mã trang bàn gọi nếu PC chưa lưu hubToken. Mã này đã có trên trang /ban."""
    saved = collapse(token)
    if saved:
        return saved
    hub = collapse(hub_url).rstrip("/")
    if not hub:
        return ""
    try:
        with httpx.Client(timeout=20.0, follow_redirects=True) as client:
            for path in ("/", "/goi", "/ban"):
                try:
                    resp = client.get(f"{hub}{path}")
                    if resp.status_code != 200:
                        continue
                    html = resp.text
                except Exception:  # noqa: BLE001
                    continue
                match = re.search(r'const TOKEN = "([^"]+)"', html) or re.search(
                    r'var serverToken = "([^"]+)"', html
                )
                if match and match.group(1):
                    return match.group(1)
    except Exception:  # noqa: BLE001
        return ""
    return ""


def download_from_hub(
    folder: Path,
    hub_url: str,
    token: str = "",
    *,
    limit: int = 20000,
    progress: ProgressCb | None = None,
) -> dict[str, Any]:
    hub = collapse(hub_url).rstrip("/")
    if not hub:
        return {"ok": False, "reason": "no_hub", "listed": 0, "downloaded": 0, "skipped": 0, "failed": 0, "bytes": 0}
    folder.mkdir(parents=True, exist_ok=True)
    headers = {"Authorization": f"Bearer {token}"} if collapse(token) else {}
    listed = downloaded = skipped = failed = 0
    total_bytes = 0
    error = ""

    def emit(*, current: str = "", phase: str = "downloading") -> None:
        if progress:
            progress(
                {
                    "source": "hub",
                    "phase": phase,
                    "listed": listed,
                    "downloaded": downloaded,
                    "skipped": skipped,
                    "failed": failed,
                    "bytes": total_bytes,
                    "current": current,
                    "error": error,
                }
            )

    timeout = httpx.Timeout(120.0, connect=20.0)
    try:
        with httpx.Client(timeout=timeout, follow_redirects=True) as client:
            cap = max(1, min(int(limit or 20000), 20000))
            page_size = min(500, cap)
            items: list[dict[str, Any]] = []
            seen_ids: set[str] = set()
            offset = 0
            total = 0
            while len(items) < cap:
                resp = client.get(
                    f"{hub}/v1/calls/recordings",
                    params={"limit": page_size, "offset": offset},
                    headers=headers,
                )
                if resp.status_code == 401:
                    raise RuntimeError("VPS từ chối vì thiếu mã hubToken — mở tab Kết nối để dán mã")
                resp.raise_for_status()
                try:
                    payload = resp.json()
                except Exception:  # noqa: BLE001
                    payload = {}
                if not isinstance(payload, dict):
                    payload = {}
                batch = [item for item in list(payload.get("items") or []) if isinstance(item, dict)]
                total = int(payload.get("total") or payload.get("count") or total or 0)
                fresh = []
                for item in batch:
                    rec_id = collapse(item.get("id") or "")
                    if not rec_id or rec_id in seen_ids:
                        continue
                    seen_ids.add(rec_id)
                    fresh.append(item)
                if not fresh:
                    break
                items.extend(fresh)
                if len(batch) < page_size:
                    break
                offset += len(batch)
            listed = total or len(items)
            emit(phase="listing")
            for item in items:
                rec_id = collapse(item.get("id") or "")
                if not rec_id:
                    continue
                if not item.get("hasAudio"):
                    skipped += 1
                    emit(current=rec_id)
                    continue
                original = _safe_name(str(item.get("originalName") or ""), f"{rec_id}.wav")
                suffix = Path(original).suffix.lower()
                if suffix not in AUDIO_SUFFIXES:
                    suffix = ".wav"
                dest = folder / f"{rec_id}{suffix}"
                meta = folder / f"{rec_id}.json"
                if dest.is_file():
                    skipped += 1
                    emit(current=dest.name)
                    continue
                try:
                    audio_resp = client.get(f"{hub}/v1/calls/recordings/{rec_id}/audio", headers=headers)
                    audio_resp.raise_for_status()
                    data = audio_resp.content or b""
                    if len(data) < 100:
                        raise RuntimeError("file ghi âm quá nhỏ")
                    dest.write_bytes(data)
                    total_bytes += len(data)
                    meta.write_text(
                        json.dumps(
                            {
                                "id": rec_id,
                                "originalName": original,
                                "phone": item.get("phone") or "",
                                "outcome": item.get("outcome") or "",
                                "purpose": item.get("purpose") or "",
                                "sha256": item.get("sha256") or "",
                                "source": "hub",
                                "byteSize": len(data),
                            },
                            ensure_ascii=False,
                            indent=2,
                        ),
                        encoding="utf-8",
                    )
                    transcript = collapse(item.get("transcript") or "")
                    if transcript:
                        (folder / f"{rec_id}.txt").write_text(transcript, encoding="utf-8")
                    downloaded += 1
                    emit(current=dest.name)
                except Exception as exc:  # noqa: BLE001
                    failed += 1
                    error = str(exc)[:200]
                    dest.unlink(missing_ok=True)
                    emit(current=rec_id)
    except Exception as exc:  # noqa: BLE001
        error = str(exc)[:200]
        emit(phase="error")
        return {
            "ok": False,
            "reason": error,
            "listed": listed,
            "downloaded": downloaded,
            "skipped": skipped,
            "failed": failed,
            "bytes": total_bytes,
        }
    emit(phase="idle")
    return {
        "ok": failed == 0,
        "reason": error,
        "listed": listed,
        "downloaded": downloaded,
        "skipped": skipped,
        "failed": failed,
        "bytes": total_bytes,
    }


def download_ity_recordings(
    folder: Path,
    cfg: dict[str, Any],
    *,
    progress: ProgressCb | None = None,
) -> dict[str, Any]:
    script = ROOT / "scripts" / "import_ity_recordings.py"
    module = _load_ity_module(script)
    if module is None:
        return {"ok": False, "reason": "script_missing", "listed": 0, "downloaded": 0, "skipped": 0, "failed": 0, "bytes": 0}
    accounts = []
    try:
        accounts = list(module.accounts_from_env() or [])
    except Exception:  # noqa: BLE001
        accounts = []
    if not accounts:
        return {"ok": False, "reason": "missing_ity_env", "listed": 0, "downloaded": 0, "skipped": 0, "failed": 0, "bytes": 0}
    folder.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("ITY_DOWNLOAD_DIR", str(folder))
    direction = str(cfg.get("ityDirection") or "all")
    max_records = int(cfg.get("ityMaxRecords") or 0)
    sleep_ms = int(cfg.get("itySleepMs") or 0)
    workers = int(cfg.get("ityWorkers") or 4)
    page_size = int(cfg.get("ityPageSize") or 200)
    try:
        result = module.download_ity_to_folder(
            folder,
            direction=direction,
            max_records=max_records,
            page_size=page_size,
            sleep_ms=sleep_ms,
            workers=workers,
            progress=progress,
        )
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "reason": str(exc)[:200], "listed": 0, "downloaded": 0, "skipped": 0, "failed": 0, "bytes": 0}
    downloaded = int(result.get("imported") or result.get("downloaded") or 0)
    return {
        "ok": True,
        "skipped": False,
        "reason": "",
        "listed": int(result.get("listed") or result.get("total") or 0),
        "downloaded": downloaded,
        "skipped": int(result.get("skipped") or 0),
        "failed": int(result.get("failed") or 0),
        "bytes": int(result.get("bytes") or 0),
    }


def _merge_source(target: dict[str, Any], incoming: dict[str, Any]) -> None:
    for key in ("listed", "downloaded", "skipped", "failed", "bytes"):
        if key in incoming:
            target[key] = int(incoming.get(key) or 0)
    if incoming.get("reason"):
        target["reason"] = str(incoming.get("reason") or "")
    if incoming.get("current"):
        target["current"] = incoming.get("current")


def software_verdict(
    *,
    lab: dict[str, Any] | None = None,
    download: dict[str, Any] | None = None,
    pc: dict[str, Any] | None = None,
    hub: dict[str, Any] | None = None,
    ity: dict[str, Any] | None = None,
    busy: bool = False,
    watching: bool = False,
) -> dict[str, Any]:
    """Tóm tắt đã tải / đã phân tích chưa, và việc cần làm tiếp."""
    info = lab if isinstance(lab, dict) else {}
    dl = download if isinstance(download, dict) else {}
    machine = pc if isinstance(pc, dict) else {}
    remote = hub if isinstance(hub, dict) else {}
    accounts = ity if isinstance(ity, dict) else {}
    files = int(info.get("filesOnDisk") or 0)
    analyzed = int(info.get("filesAnalyzed") or 0)
    pending = int(info.get("filesPending") or 0)
    downloaded = int(info.get("filesDownloadedSession") or dl.get("downloaded") or 0)
    skipped = int(info.get("filesSkippedSession") or dl.get("skipped") or 0)
    failed = int(info.get("filesFailedSession") or dl.get("failed") or 0)
    ffmpeg = bool(machine.get("ffmpeg"))
    ity_ok = bool(accounts.get("configured"))
    hub_ok = bool(remote.get("ok"))
    next_action = "refresh"
    next_label = "Làm mới"

    if bool(dl.get("running")) and busy:
        current = collapse(dl.get("current") or "")
        source = collapse(dl.get("source") or "")
        detail = "Đang tải và phân tích cùng lúc"
        if source:
            detail += f" · tải từ {source}"
        if current:
            detail += f" · {current}"
        detail += f" · đã phân tích {analyzed} · chờ {pending}"
        return {
            "state": "parallel",
            "tone": "warn",
            "title": "Đang tải và phân tích song song",
            "detail": detail,
            "downloaded": True,
            "analyzed": analyzed > 0,
            "nextAction": "refresh",
            "nextLabel": "Đang chạy liên tục",
        }
    if bool(dl.get("running")):
        current = collapse(dl.get("current") or "")
        source = collapse(dl.get("source") or "")
        detail = "Đang tải về ổ đĩa" + (f" từ {source}" if source else "")
        if current:
            detail += f" · {current}"
        detail += ". Phân tích vẫn chạy với file đã có trên đĩa."
        return {
            "state": "downloading",
            "tone": "warn",
            "title": "Đang tải ghi âm về PC",
            "detail": detail,
            "downloaded": True,
            "analyzed": analyzed > 0,
            "nextAction": "refresh",
            "nextLabel": "Phân tích song song",
        }
    if busy:
        return {
            "state": "analyzing",
            "tone": "warn",
            "title": "Đang phân tích ghi âm",
            "detail": f"Trên đĩa {files} file · đã phân tích {analyzed} · chờ {pending}.",
            "downloaded": files > 0,
            "analyzed": analyzed > 0,
            "nextAction": "wait",
            "nextLabel": "Đợi phân tích",
        }
    if files == 0:
        bits: list[str] = ["Ổ đĩa chưa có file WAV."]
        if not ity_ok:
            bits.append("Chưa lưu tài khoản ITY — mở tab Kết nối để điền.")
            next_action = "ity"
            next_label = "Cần tài khoản ITY"
        if not hub_ok:
            bits.append("VPS chưa cho kéo kho ghi âm (hub cũ hoặc chưa nối).")
        if ity_ok or hub_ok:
            next_action = "download"
            next_label = "Tải ghi âm ngay"
        return {
            "state": "empty",
            "tone": "warn",
            "title": "Chưa tải được ghi âm",
            "detail": " ".join(bits),
            "downloaded": False,
            "analyzed": False,
            "nextAction": next_action,
            "nextLabel": next_label,
        }
    if pending and not ffmpeg:
        return {
            "state": "need_ffmpeg",
            "tone": "bad",
            "title": "Đã tải nhưng chưa phân tích được",
            "detail": f"Có {files} file trên đĩa, còn {pending} chưa phân tích vì chưa có ffmpeg trong PATH.",
            "downloaded": True,
            "analyzed": analyzed > 0,
            "nextAction": "ffmpeg",
            "nextLabel": "Cần cài ffmpeg",
        }
    if pending:
        return {
            "state": "pending",
            "tone": "warn",
            "title": "Đã tải, còn file chưa phân tích",
            "detail": f"{files} file trên đĩa · đã phân tích {analyzed} · chờ {pending}. Bấm Phân tích ngay.",
            "downloaded": True,
            "analyzed": analyzed > 0,
            "nextAction": "analyze",
            "nextLabel": "Phân tích ngay",
        }
    if analyzed:
        extra = f" · phiên này tải mới {downloaded}, đã có {skipped}" if downloaded or skipped else ""
        if failed:
            extra += f", lỗi {failed}"
        watch = " Máy đang theo dõi file mới." if watching else ""
        return {
            "state": "ready",
            "tone": "ok",
            "title": f"Đã tải và phân tích {analyzed} file",
            "detail": f"{files} file trên đĩa, {info.get('bytesOnDiskLabel') or '0 B'}.{extra}{watch}",
            "downloaded": True,
            "analyzed": True,
            "nextAction": "download",
            "nextLabel": "Tải thêm ghi âm",
        }
    return {
        "state": "idle",
        "tone": "",
        "title": "Phần mềm đang chạy",
        "detail": f"{files} file trên đĩa · đã phân tích {analyzed}.",
        "downloaded": files > 0,
        "analyzed": analyzed > 0,
        "nextAction": next_action,
        "nextLabel": next_label,
    }


def ingest_recordings(
    recordings_dir: Path,
    cfg: dict[str, Any],
    *,
    hub_url: str = "",
    token: str = "",
    progress: ProgressCb | None = None,
) -> dict[str, Any]:
    state = empty_download()
    state["running"] = True
    state["phase"] = "listing"
    auto = bool(cfg.get("autoDownload", True))

    def emit() -> None:
        state["listed"] = int(state["ity"].get("listed") or 0) + int(state["hub"].get("listed") or 0)
        state["downloaded"] = int(state["ity"].get("downloaded") or 0) + int(state["hub"].get("downloaded") or 0)
        state["skipped"] = int(state["ity"].get("skipped") or 0) + int(state["hub"].get("skipped") or 0)
        state["failed"] = int(state["ity"].get("failed") or 0) + int(state["hub"].get("failed") or 0)
        state["bytes"] = int(state["ity"].get("bytes") or 0) + int(state["hub"].get("bytes") or 0)
        state["at"] = utcnow()
        if progress:
            progress(dict(state))

    emit()
    if not auto:
        state["ity"]["reason"] = "autoDownload=false"
        state["hub"]["reason"] = "autoDownload=false"
        state["running"] = False
        state["phase"] = "idle"
        emit()
        return state

    if has_ity_credentials():
        state["sources"].append("ity")
        state["source"] = "ity"
        state["phase"] = "downloading"

        def ity_progress(payload: dict[str, Any]) -> None:
            _merge_source(state["ity"], payload)
            state["current"] = str(payload.get("current") or "")
            state["phase"] = str(payload.get("phase") or "downloading")
            emit()

        ity = download_ity_recordings(recordings_dir, cfg, progress=ity_progress)
        _merge_source(state["ity"], ity)
        if not ity.get("ok") and ity.get("reason"):
            state["error"] = str(ity.get("reason") or "")
            state["ity"]["reason"] = state["error"]
        emit()
    else:
        state["ity"]["reason"] = "Chưa lưu tài khoản ITY — mở tab Kết nối để điền"

    hub = collapse(hub_url)
    token = resolve_hub_token(hub, token)
    if hub:
        state["sources"].append("hub")
        state["source"] = "hub"
        state["phase"] = "downloading"

        def hub_progress(payload: dict[str, Any]) -> None:
            _merge_source(state["hub"], payload)
            state["current"] = str(payload.get("current") or "")
            state["phase"] = str(payload.get("phase") or "downloading")
            emit()

        pulled = download_from_hub(
            recordings_dir,
            hub,
            token,
            limit=int(cfg.get("hubPullLimit") or 20000),
            progress=hub_progress,
        )
        _merge_source(state["hub"], pulled)
        if not pulled.get("ok") and pulled.get("reason"):
            if not state["error"]:
                state["error"] = str(pulled.get("reason") or "")
            state["hub"]["reason"] = str(pulled.get("reason") or "")
        emit()
    else:
        state["hub"]["reason"] = "chưa điền hubUrl"

    state["sources"].append("disk")
    state["source"] = "disk"
    state["running"] = False
    state["phase"] = "idle"
    state["current"] = ""
    emit()
    return state
