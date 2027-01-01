"""Chấm file ghi âm theo mức dùng được để tái tạo giọng nhân viên sale."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from control_plane.call_close import fold
from control_plane.customers import collapse
from control_plane.pc_audio_metrics import decode_pcm, voice_timbre_metrics

FILLERS = (" a ", " u ", " o ", " thi ", " kieu ", " ay ", " da ")
TONE_MARKS = {
    "ngang": "aeiouy",
    "sac": "áéíóúýắấếốớứ",
    "huyen": "àèìòùỳằầềồờừ",
    "hoi": "ảẻỉỏủỷẳẩểổởử",
    "nga": "ãẽĩõũỹẵẫễỗỡữ",
    "nang": "ạẹịọụỵặậệộợự",
}


def _agent_text(report: dict[str, Any]) -> str:
    parts: list[str] = []
    for turn in report.get("turns") or []:
        if isinstance(turn, dict) and turn.get("role") == "agent":
            parts.append(collapse(turn.get("text") or ""))
    if not parts:
        for clip in report.get("clips") or []:
            if isinstance(clip, dict):
                parts.append(collapse(clip.get("text") or ""))
    return " ".join(part for part in parts if part)


def _tone_coverage(text: str) -> dict[str, int]:
    lowered = text.lower()
    found = {name: 0 for name in TONE_MARKS}
    for char in lowered:
        for name, marks in TONE_MARKS.items():
            if char in marks:
                found[name] += 1
                break
    return found


def _filler_rate(text: str) -> float:
    folded = " " + fold(text) + " "
    words = max(1, len(fold(text).split()))
    hits = sum(folded.count(token) for token in FILLERS)
    return round(hits / words, 3)


def _pause_after_agent(report: dict[str, Any]) -> float:
    turns = [turn for turn in (report.get("turns") or []) if isinstance(turn, dict)]
    gaps: list[float] = []
    for index, turn in enumerate(turns[:-1]):
        if turn.get("role") != "agent":
            continue
        end = turn.get("end")
        nxt = turns[index + 1].get("start")
        if end is None or nxt is None:
            continue
        gap = float(nxt) - float(end)
        if 0 <= gap <= 8:
            gaps.append(gap)
    if not gaps:
        return 0.0
    gaps.sort()
    return round(gaps[len(gaps) // 2], 3)


def clone_profile(report: dict[str, Any], audio_path: Path | None = None) -> dict[str, Any]:
    audio = report.get("audio") if isinstance(report.get("audio"), dict) else {}
    clips = [clip for clip in (report.get("clips") or []) if isinstance(clip, dict)]
    clean_sec = round(sum(float(clip.get("duration") or 0) for clip in clips), 2)
    agent_turns = [
        turn
        for turn in (report.get("turns") or [])
        if isinstance(turn, dict) and turn.get("role") == "agent"
    ]
    agent_sec = 0.0
    for turn in agent_turns:
        if turn.get("start") is not None and turn.get("end") is not None:
            agent_sec += max(0.0, float(turn["end"]) - float(turn["start"]))
    if agent_sec <= 0:
        agent_sec = clean_sec
    timbre: dict[str, float] = {}
    if audio_path is not None and audio_path.is_file():
        samples = decode_pcm(audio_path)
        segments = []
        for turn in report.get("turns") or []:
            if isinstance(turn, dict) and turn.get("start") is not None and turn.get("end") is not None:
                segments.append((float(turn["start"]), float(turn["end"])))
        timbre = voice_timbre_metrics(samples, segments)
    text = _agent_text(report)
    tones = _tone_coverage(text)
    tone_kinds = sum(1 for count in tones.values() if count > 0)
    snr = float(audio.get("snrDb") or 0)
    clipping = float(audio.get("clippingRatio") or 0)
    jitter = float(audio.get("jitter") or 0)
    hnr = float(timbre.get("hnrDb") or audio.get("hnrDb") or 0)
    overlap = float((report.get("diarization") or {}).get("overlapSec") or 0)
    best = max(clips, key=lambda item: int(item.get("quality") or 0), default={})
    rms_values = [float(clip.get("rms") or 0) for clip in clips if clip.get("rms")]
    loudness_spread = 0.0
    if len(rms_values) >= 2:
        loudness_spread = round(float(np.std(np.array(rms_values, dtype=np.float64))), 4)
    score = 0
    blockers: list[str] = []
    if snr >= 12:
        score += 18
    elif snr >= 8:
        score += 10
    else:
        blockers.append("SNR thấp")
    if hnr >= 12:
        score += 14
    elif hnr >= 7:
        score += 8
    elif hnr > 0:
        blockers.append("giọng còn rè")
    if clipping <= 0.01:
        score += 8
    else:
        blockers.append("méo tiếng")
    if jitter and jitter <= 0.03:
        score += 8
    elif jitter > 0.06:
        blockers.append("cao độ rung")
    if clean_sec >= 15:
        score += 16
    elif clean_sec >= 3:
        score += 10
    else:
        blockers.append("chưa đủ 3 giây giọng nhân viên sạch")
    if len(clips) >= 2:
        score += 8
    if tone_kinds >= 4:
        score += 8
    elif text:
        blockers.append("thiếu thanh điệu trong câu nhân viên")
    if overlap <= 1.5:
        score += 6
    else:
        blockers.append("chồng tiếng nhiều")
    if float(timbre.get("reverbTailSec") or 0) <= 0.35:
        score += 6
    elif timbre:
        blockers.append("đuôi vang dài")
    if report.get("hasTranscript"):
        score += 8
    else:
        blockers.append("chưa có lời thoại nhân viên")
    score = max(0, min(100, score))
    if clean_sec >= 300 and score >= 70:
        tier = "studio"
    elif clean_sec >= 3 and score >= 55:
        tier = "instant"
    else:
        tier = "chua_du"
    ready = tier in {"instant", "studio"} and snr >= 8 and clean_sec >= 3
    return {
        "score": score,
        "ready": ready,
        "tier": tier,
        "cleanAgentSec": clean_sec,
        "agentSpeechSec": round(agent_sec, 2),
        "clipCount": len(clips),
        "bestClipText": collapse(best.get("text") or "")[:160],
        "bestClipQuality": int(best.get("quality") or 0),
        "hnrDb": hnr,
        "formantF1Hz": float(timbre.get("formantF1Hz") or 0),
        "formantF2Hz": float(timbre.get("formantF2Hz") or 0),
        "pitchMinHz": float(timbre.get("pitchMinHz") or 0),
        "pitchMaxHz": float(timbre.get("pitchMaxHz") or 0),
        "pitchRangeHz": float(timbre.get("pitchRangeHz") or 0),
        "spectralTiltDb": float(timbre.get("spectralTiltDb") or 0),
        "usableBandwidthHz": float(timbre.get("usableBandwidthHz") or 0),
        "telephonyBand": bool(timbre.get("telephonyBand")),
        "reverbTailSec": float(timbre.get("reverbTailSec") or 0),
        "fillerRate": _filler_rate(text),
        "pauseAfterAgentSec": _pause_after_agent(report),
        "loudnessSpread": loudness_spread,
        "toneKinds": tone_kinds,
        "tones": tones,
        "blockers": blockers[:6],
        "measured": bool(timbre),
    }
