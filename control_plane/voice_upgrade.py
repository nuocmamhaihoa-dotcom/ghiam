"""Ghép 8 lớp nâng cấp vào một lần phân tích file, lưu kho độc lập."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from control_plane.call_close import fold
from control_plane.customers import collapse
from control_plane.pc_call_intel import enrich_intel
from control_plane.voice_amd import amd_from_signal
from control_plane.voice_enroll import ivr_or_mailbox, overlap_blocks_clip, voiceprint_file
from control_plane.voice_itn import apply_hotwords, hallucination_guard, inverse_text_normalize
from control_plane.voice_ops import backup_lab, feature_status, redact_extra


def pick_stt_models(cfg: dict[str, Any], *, live: bool = False) -> dict[str, str]:
    gpu = bool(cfg.get("useGpu", True))
    if live:
        return {"pass": "live", "model": str(cfg.get("sttLiveModel") or "tiny")}
    if gpu:
        return {"pass": "offline", "model": str(cfg.get("sttModel") or "small")}
    return {"pass": "offline", "model": str(cfg.get("sttCpuModel") or cfg.get("sttModel") or "small")}


def postprocess_transcript(text: str, cfg: dict[str, Any], *, speech_ratio: float, duration: float) -> dict[str, Any]:
    lexicon = cfg.get("lexicon") if isinstance(cfg.get("lexicon"), dict) else {}
    hot = list(lexicon.keys()) + list(cfg.get("hotwords") or [])
    guarded = hallucination_guard(text, speech_ratio=speech_ratio, duration=duration)
    cleaned = apply_hotwords(guarded["text"], hot)
    itn = inverse_text_normalize(cleaned)
    return {
        "text": redact_extra(cleaned),
        "hallucination": guarded,
        "itn": itn,
        "needsReview": (not guarded["ok"]) or bool(itn.get("money") is None and "gia" in fold(cleaned)),
    }


def filter_agent_clips(clips: list[dict[str, Any]], diarization: dict[str, Any]) -> tuple[list[dict[str, Any]], int]:
    kept: list[dict[str, Any]] = []
    dropped = 0
    segments = list(diarization.get("segments") or [])
    for clip in clips:
        if clip.get("role") != "agent":
            dropped += 1
            continue
        if ivr_or_mailbox(str(clip.get("text") or "")):
            dropped += 1
            continue
        start = float(clip.get("start") or 0)
        end = float(clip.get("end") or 0)
        if overlap_blocks_clip(start, end, segments):
            dropped += 1
            continue
        kept.append(clip)
    return kept, dropped


def enrich_report(
    report: dict[str, Any],
    *,
    audio_path: Path,
    cfg: dict[str, Any],
    voice_dir: Path,
) -> dict[str, Any]:
    silence = report.get("silence") or {}
    duration = float((report.get("file") or {}).get("durationSec") or 0)
    speech_ratio = float(silence.get("speechRatio") or 0)
    transcript = str(report.get("transcript") or "")
    post = postprocess_transcript(
        transcript,
        cfg,
        speech_ratio=speech_ratio,
        duration=duration,
    )
    amd = amd_from_signal(
        audio_path,
        transcript=post["text"] or transcript,
        duration=duration,
        speech_ratio=speech_ratio,
        leading_silence=float(silence.get("leadingSilenceSec") or 0),
    )
    clips, dropped = filter_agent_clips(list(report.get("clips") or []), report.get("diarization") or {})
    if not amd.get("learnable"):
        clips = []
    prints = []
    for clip in clips:
        path = voice_dir / str(clip.get("storedName") or "")
        if path.is_file():
            prints.append({"agentId": clip.get("agentId"), "voiceprint": voiceprint_file(path), "role": "agent"})
    intel = enrich_intel(report, amd=amd)
    report["clips"] = clips
    report["upgrade"] = {
        "postprocess": post,
        "amd": amd,
        "clipsDropped": dropped,
        "voiceprints": prints,
        "features": feature_status()["count"],
        "independent": True,
    }
    report["intel"] = intel
    if post.get("needsReview"):
        report["status"] = "needs_review"
    return report


def persist_upgrade_index(output_dir: Path, reports: list[dict[str, Any]]) -> dict[str, Any]:
    payload = {
        "features": feature_status(),
        "amd": [((item.get("upgrade") or {}).get("amd") or {}) for item in reports],
        "avgScore": 0.0,
    }
    scores = [int((item.get("intel") or {}).get("score") or 0) for item in reports]
    if scores:
        payload["avgScore"] = round(sum(scores) / len(scores), 1)
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "upgrade-index.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    (output_dir / "features-100.json").write_text(
        json.dumps(feature_status(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    backup_lab(output_dir, output_dir / "backups")
    return payload
