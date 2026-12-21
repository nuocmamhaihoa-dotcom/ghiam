"""Kho nghiên cứu PC trên VPS: báo cáo, cơ chế, hồ sơ giọng — PC chỉ đọc/phân tích."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from control_plane.call_store import (
    add_lesson,
    add_voice_audit,
    count_lessons_for_recording,
    get_recording,
    get_recording_by_sha,
    list_voice_clips,
    save_pc_analysis,
    set_recording_sha,
    upsert_pc_research,
    upsert_voice_render,
    usable_lessons,
)
from control_plane.customers import collapse
from control_plane.voice_enroll import save_enrollments
from control_plane.voice_ops import feature_status
from control_plane.voice_recreate import plan_recreation, pre_render_agent_lines, recreate_line, render_key

MECHANISMS: list[dict[str, Any]] = [
    {
        "id": "pc-only-analyze",
        "name": "PC đọc và phân tích, VPS lưu vĩnh viễn",
        "pc": "STT, diarization, DSP, cắt clip, tái tạo",
        "vps": "SQLite pc_research + file WAV/JSON, không phân tích lại",
    },
    {
        "id": "file-fingerprint",
        "name": "Vân tay sha256",
        "pc": "Hash từng file ghi âm",
        "vps": "Khóa trùng, không nạp lại audio đã có",
    },
    {
        "id": "energy-vad",
        "name": "VAD năng lượng + silencedetect",
        "pc": "Ngưỡng -35 dB / 0.35 s, PCM RMS",
        "vps": "silence[] và speechRatio trong báo cáo",
    },
    {
        "id": "pitch-jitter-shimmer",
        "name": "Cao độ, jitter, shimmer",
        "pc": "Parabolic pitch + octave, clip metrics",
        "vps": "voiceProfile.medianPitchHz, clip.pitchHz",
    },
    {
        "id": "snr-gate",
        "name": "Cổng SNR clip",
        "pc": "max(SNR hàng xóm, noise floor file), min 6 dB",
        "vps": "Chỉ nhận clip PC đã lọc",
    },
    {
        "id": "stt-itn",
        "name": "STT + ITN + hotword",
        "pc": "faster-whisper, số tiền/SĐT/ngày",
        "vps": "transcript và itn JSON",
    },
    {
        "id": "diarize-enroll",
        "name": "Tách vai và enrollment NV",
        "pc": "pyannote / stereo / VAD xen kẽ, voiceprint",
        "vps": "enrollments.json, cấm clip khách",
    },
    {
        "id": "amd",
        "name": "AMD HUMAN/MACHINE/BEEP",
        "pc": "Beep 700–1800 Hz, SIT, transcript hộp thư",
        "vps": "upgrade.amd, không học cuộc máy",
    },
    {
        "id": "intel-scorecard",
        "name": "Điểm cuộc gọi và bài học",
        "pc": "10 mục, chặn giảm giá, objection",
        "vps": "lessons + intel, người duyệt mới vào playbook",
    },
    {
        "id": "unit-select",
        "name": "Chọn đơn vị câu từ clip NV thật",
        "pc": "N-gram + semantic, ưu tiên câu khớp",
        "vps": "Phát clip ghép, không nhái khách",
    },
    {
        "id": "slot-tts-pitch",
        "name": "TTS chỗ trống + chỉnh cao độ theo NV",
        "pc": "Piper/sherpa, asetrate theo medianPitchHz",
        "vps": "WAV đã render trong pc_voice_renders",
    },
    {
        "id": "concat-loudnorm",
        "name": "Ghép crossfade / concat 16 kHz, loudnorm -16 LUFS",
        "pc": "ffmpeg concat + fade hai đầu",
        "vps": "File render dùng khi gọi",
    },
    {
        "id": "clone-consent",
        "name": "Clone VieNeu chỉ khi NV đồng ý",
        "pc": "Reference clip chất lượng cao",
        "vps": "voice_agent_consents; cấm clone khách",
    },
    {
        "id": "pre-render-playbook",
        "name": "Render sẵn câu playbook trên PC",
        "pc": "recreate_line từng bài học ready",
        "vps": "Kho renders, phát lại không cần GPU",
    },
    {
        "id": "close-order-voice-pack",
        "name": "Gắn file tái tạo giọng vào từng câu chốt đơn mới",
        "pc": "Cắt clip NV, render sẵn",
        "vps": "voicePack theo đơn (giá/sản phẩm mới), phát render khi gọi",
    },
]


def mechanism_catalog() -> dict[str, Any]:
    return {
        "count": len(MECHANISMS),
        "pcRole": "read-and-analyze",
        "vpsRole": "permanent-store",
        "items": MECHANISMS,
        "features": feature_status()["count"],
    }


def ingest_payload(
    db_path: Path,
    body: dict[str, Any],
    *,
    source: str = "pc",
) -> dict[str, Any]:
    kind = collapse(str(body.get("kind") or "report"))[:40] or "report"
    key = collapse(str(body.get("key") or body.get("recordingId") or body.get("sha256") or kind))[:180]
    recording_id = str(body.get("recordingId") or "")
    sha256 = collapse(str(body.get("sha256") or ""))[:64]
    payload = body.get("payload")
    if payload is None:
        payload = {name: body[name] for name in body if name not in {"kind", "key", "recordingId", "sha256", "source"}}
    saved = upsert_pc_research(
        db_path,
        kind=kind,
        key=key,
        payload=payload,
        recording_id=recording_id,
        sha256=sha256,
        source=source,
    )
    applied = {}
    if kind == "report" and recording_id:
        applied = apply_pc_report(db_path, recording_id, payload if isinstance(payload, dict) else {}, sha256=sha256)
    add_voice_audit(db_path, "pc-research", f"{kind}:{key}")
    return {"research": saved, "applied": applied}


def ingest_lab_files(db_path: Path, output_dir: Path, *, source: str = "pc") -> dict[str, Any]:
    saved = 0
    catalog = mechanism_catalog()
    upsert_pc_research(db_path, kind="mechanisms", key="catalog", payload=catalog, source=source)
    saved += 1
    mapping = {
        "summary.json": "summary",
        "voice-bank.json": "voice-bank",
        "voice-index.json": "voice-index",
        "upgrade-index.json": "upgrade-index",
        "features-100.json": "features",
        "pc-profile.json": "pc-profile",
        "enrollments.json": "enrollments",
        "lessons-index.json": "lessons-index",
    }
    for name, kind in mapping.items():
        path = output_dir / name
        if not path.is_file():
            continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            continue
        upsert_pc_research(db_path, kind=kind, key=name, payload=payload, source=source)
        saved += 1
    reports_dir = output_dir / "reports"
    if reports_dir.is_dir():
        for path in sorted(reports_dir.glob("*.json")):
            try:
                report = json.loads(path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                continue
            if not isinstance(report, dict):
                continue
            rid = str(report.get("recordingId") or path.stem)
            sha256 = str((report.get("file") or {}).get("sha256") or "")
            ingest_payload(
                db_path,
                {"kind": "report", "key": rid, "recordingId": rid, "sha256": sha256, "payload": report},
                source=source,
            )
            saved += 1
    return {"saved": saved, "mechanisms": catalog["count"]}


def apply_pc_report(
    db_path: Path,
    recording_id: str,
    report: dict[str, Any],
    *,
    sha256: str = "",
) -> dict[str, Any]:
    recording = get_recording(db_path, recording_id)
    if recording is None and sha256:
        recording = get_recording_by_sha(db_path, sha256)
        if recording:
            recording_id = str(recording.get("id") or recording_id)
    if recording is None:
        return {"ok": False, "reason": "missing_recording"}
    if sha256:
        set_recording_sha(db_path, recording_id, sha256)
    quality = report.get("quality") if isinstance(report.get("quality"), dict) else {}
    save_pc_analysis(
        db_path,
        recording_id,
        quality=int(quality.get("score") or report.get("quality") or 0),
        status=str(report.get("status") or "needs_review"),
        outcome=str(report.get("outcome") or recording.get("outcome") or ""),
        aligned=bool(report.get("aligned")),
        notes=list(quality.get("notes") or []),
        turns=list(report.get("turns") or []),
    )
    added = 0
    if count_lessons_for_recording(db_path, recording_id) == 0:
        for lesson in report.get("lessons") or []:
            item = dict(lesson)
            item["recordingId"] = recording_id
            add_lesson(db_path, item)
            added += 1
    return {"ok": True, "recordingId": recording_id, "lessonsAdded": added}


def persist_enrollments_from_reports(output_dir: Path, reports: list[dict[str, Any]]) -> Path:
    agents: dict[str, dict[str, Any]] = {}
    for report in reports:
        for item in (report.get("upgrade") or {}).get("voiceprints") or []:
            agent = collapse(str(item.get("agentId") or "nv-chung")) or "nv-chung"
            agents[agent] = {
                "agentId": agent,
                "role": "agent",
                "voiceprint": item.get("voiceprint") or {},
            }
    path = output_dir / "enrollments.json"
    save_enrollments(path, list(agents.values()))
    return path


def pre_render_from_lab(output_dir: Path, db_path: Path) -> dict[str, Any]:
    clips = list_voice_clips(db_path, limit=20000)
    voice_dir = output_dir / "call-audio" / "voice"
    renders_dir = output_dir / "renders"
    lines = [str(item.get("agentText") or "") for item in usable_lessons(db_path, limit=400)]
    built = pre_render_agent_lines(lines, clips, voice_dir, renders_dir)
    index = [
        {
            "text": item.get("text") or item.get("textNorm"),
            "textNorm": item.get("textNorm"),
            "agentId": item.get("agentId"),
            "storedName": item.get("storedName"),
            "engine": item.get("engine"),
            "coverage": item.get("coverage"),
            "key": render_key(str(item.get("textNorm") or ""), str(item.get("agentId") or "")),
        }
        for item in built
        if item.get("ok")
    ]
    (output_dir / "renders-index.json").write_text(json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"rendered": len(index), "dir": str(renders_dir)}


def recreate_and_store(
    db_path: Path,
    voice_dir: Path,
    renders_dir: Path,
    *,
    text: str,
    clips: list[dict[str, Any]],
    agent_id: str = "",
    phase: str = "",
    consent: dict[str, Any] | None = None,
    allow_clone: bool = False,
    order_key: str = "",
) -> dict[str, Any]:
    key = render_key(text, agent_id)
    dest = renders_dir / f"{key}.wav"
    built = recreate_line(
        text,
        clips,
        voice_dir,
        dest,
        agent_id=agent_id,
        phase=phase,
        consent=consent,
        allow_clone=allow_clone,
    )
    if not built.get("ok"):
        plan = plan_recreation(text, clips, agent_id=agent_id, phase=phase)
        built["plan"] = {k: plan[k] for k in ("coverage", "gapCount", "engineHint", "exactClipId") if k in plan}
        return built
    digest = hashlib.sha256(dest.read_bytes()).hexdigest() if dest.is_file() else ""
    record = upsert_voice_render(
        db_path,
        text_norm=str(built.get("textNorm") or ""),
        agent_id=str(built.get("agentId") or agent_id),
        stored_name=dest.name,
        engine=str(built.get("engine") or ""),
        coverage=float(built.get("coverage") or 0),
        pitch_hz=float(built.get("medianPitchHz") or 0),
        rate=float(built.get("voiceRate") or 1),
        sha256=digest,
        purpose="close_order" if phase in {"opening", "identity", "offer", "objection", "close", "voicemail", "callback"} else "",
        phase=phase,
        order_key=order_key,
    )
    built["render"] = record
    return built
