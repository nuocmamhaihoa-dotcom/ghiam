"""Phân tích ghi âm cuộc gọi, lưu bài học chốt đơn, và cắt giọng nhân viên."""

from __future__ import annotations

import re
import shutil
import subprocess
import uuid
from pathlib import Path
from typing import Any

from control_plane.call_close import classify_reply, fold, parse_turns, redact_phones
from control_plane.customers import collapse
from control_plane.script_builder import guess_phase_for_turn, render_script_line

_VTT_TIME = re.compile(
    r"(?:(\d{2}):)?(\d{2}):(\d{2})[.,](\d{3})\s*-->\s*(?:(\d{2}):)?(\d{2}):(\d{2})[.,](\d{3})"
)
_SILENCE_START = re.compile(r"silence_start:\s*([0-9.]+)")
_SILENCE_END = re.compile(r"silence_end:\s*([0-9.]+)")
_DISCOUNT = ("giam gia", "bot gia", "giam cho", "bot cho")
SUCCESS_OUTCOMES = {"interested", "ordered", "confirmed"}
LESSON_KINDS = ("opening", "identity", "offer", "objection", "close", "callback", "decline", "customer")


def _seconds(h: str | None, m: str, s: str, ms: str) -> float:
    hours = int(h or 0)
    return hours * 3600 + int(m) * 60 + int(s) + int(ms) / 1000.0


def parse_timed_transcript(transcript: str) -> list[dict[str, Any]]:
    """Đọc VTT/SRT nếu có mốc giờ; không có thì trả về lượt thoại thường."""
    text = transcript or ""
    if "-->" not in text:
        return [
            {"role": turn["role"], "text": turn["text"], "start": None, "end": None}
            for turn in parse_turns(text)
        ]
    turns: list[dict[str, Any]] = []
    pending: dict[str, Any] | None = None
    buf: list[str] = []

    def flush() -> None:
        nonlocal pending, buf
        if pending is None:
            buf = []
            return
        body = collapse(" ".join(buf))
        buf = []
        if not body:
            pending = None
            return
        parsed = parse_turns(body)
        if parsed:
            pending["role"] = parsed[0]["role"]
            pending["text"] = parsed[0]["text"]
        else:
            pending["role"] = "unknown"
            pending["text"] = body
        turns.append(pending)
        pending = None

    for raw in text.splitlines():
        line = raw.strip()
        match = _VTT_TIME.search(line)
        if match:
            flush()
            pending = {
                "start": _seconds(match.group(1), match.group(2), match.group(3), match.group(4)),
                "end": _seconds(match.group(5), match.group(6), match.group(7), match.group(8)),
                "role": "unknown",
                "text": "",
            }
            continue
        if not line or line.upper().startswith("WEBVTT") or line.isdigit():
            continue
        if pending is not None:
            buf.append(line)
    flush()
    return turns


def infer_roles(turns: list[dict[str, Any]]) -> list[dict[str, Any]]:
    labeled = [dict(turn) for turn in turns]
    known = [turn for turn in labeled if turn.get("role") in {"agent", "customer"}]
    if len(known) >= max(1, len(labeled) // 2):
        return labeled
    for index, turn in enumerate(labeled):
        if turn.get("role") in {"agent", "customer"}:
            continue
        turn["role"] = "agent" if index % 2 == 0 else "customer"
        turn["roleGuessed"] = True
    return labeled


def transcript_quality(turns: list[dict[str, Any]], *, has_audio: bool, aligned: bool, outcome: str) -> dict[str, Any]:
    score = 0
    notes: list[str] = []
    if turns:
        score += 20
    else:
        notes.append("Chưa có lời thoại.")
    labeled = sum(1 for turn in turns if turn.get("role") in {"agent", "customer"} and not turn.get("roleGuessed"))
    if turns and labeled == len(turns):
        score += 25
    elif labeled:
        score += 10
        notes.append("Một số lượt chưa ghi NV hoặc Khách.")
    else:
        notes.append("Chưa tách vai NV và Khách.")
    if outcome:
        score += 15
    else:
        notes.append("Chưa gán kết quả cuộc gọi.")
    if has_audio and aligned:
        score += 25
    elif has_audio:
        score += 8
        notes.append("Chưa khớp được đoạn nói với từng lượt.")
    agent_turns = sum(1 for turn in turns if turn.get("role") == "agent")
    if agent_turns >= 2:
        score += 15
    elif agent_turns:
        score += 6
    return {"score": min(100, score), "notes": notes, "agentTurns": agent_turns, "labeledTurns": labeled}


def _safe_agent_line(text: str) -> bool:
    folded = fold(text)
    return not any(marker in folded for marker in _DISCOUNT)


def extract_lessons(turns: list[dict[str, Any]], *, outcome: str, recording_id: str) -> list[dict[str, Any]]:
    lessons: list[dict[str, Any]] = []
    agent_index = 0
    pending_customer = ""
    for turn in turns:
        role = turn.get("role")
        text = redact_phones(collapse(turn.get("text")))
        if not text:
            continue
        if role == "customer":
            pending_customer = text
            lessons.append(
                {
                    "kind": "customer",
                    "phase": "customer",
                    "customerText": text,
                    "agentText": "",
                    "intent": classify_reply(text),
                    "outcome": outcome,
                    "recordingId": recording_id,
                }
            )
            continue
        if role != "agent":
            continue
        phase = guess_phase_for_turn("agent", text, agent_index)
        agent_index += 1
        kind = phase if phase in LESSON_KINDS else "offer"
        if pending_customer and classify_reply(pending_customer) in {"no", "cancel"}:
            kind = "decline"
        if pending_customer and any(marker in fold(pending_customer) for marker in ("dat qua", "mac qua", "gia cao")):
            kind = "objection"
        if outcome in SUCCESS_OUTCOMES and kind == "offer" and agent_index > 1:
            kind = "close" if classify_reply(pending_customer) == "yes" else kind
        if not _safe_agent_line(text):
            continue
        lessons.append(
            {
                "kind": kind,
                "phase": phase,
                "customerText": pending_customer,
                "agentText": text[:500],
                "intent": classify_reply(pending_customer) if pending_customer else "",
                "outcome": outcome,
                "recordingId": recording_id,
            }
        )
        pending_customer = ""
    return lessons


def lesson_status(quality: dict[str, Any], turns: list[dict[str, Any]]) -> str:
    guessed = any(turn.get("roleGuessed") for turn in turns)
    if quality.get("score", 0) >= 60 and not guessed and quality.get("labeledTurns") == len(turns) and turns:
        return "ready"
    return "needs_review"


def pick_lesson_reply(
    lessons: list[dict[str, Any]],
    *,
    kind: str,
    customer_text: str,
    state: dict[str, Any],
) -> str:
    wanted = fold(customer_text)
    ranked: list[tuple[int, dict[str, Any]]] = []
    for lesson in lessons:
        if lesson.get("status") not in {"ready", "approved"}:
            continue
        if lesson.get("kind") != kind:
            continue
        agent = collapse(lesson.get("agentText"))
        if not agent or not _safe_agent_line(agent):
            continue
        score = int(lesson.get("quality") or 0)
        if lesson.get("outcome") in SUCCESS_OUTCOMES:
            score += 20
        sample = fold(lesson.get("customerText"))
        if wanted and sample and (wanted in sample or sample in wanted):
            score += 30
        ranked.append((score, lesson))
    if not ranked:
        return ""
    ranked.sort(key=lambda item: item[0], reverse=True)
    best = ranked[0][1]
    draft = state.get("draft") or {}
    return render_script_line(
        str(best.get("agentText") or ""),
        shop=str(state.get("shopName") or ""),
        customer=draft,
    )


def match_voice_clip(clips: list[dict[str, Any]], text: str) -> dict[str, Any] | None:
    from control_plane.vi_normalize import normalize_for_match

    wanted = fold(text)
    wanted_norm = normalize_for_match(text)
    if not wanted:
        return None
    best: dict[str, Any] | None = None
    best_score = 0.0
    wanted_tokens = set((wanted_norm or wanted).split())
    ranked = sorted(clips, key=lambda item: int(item.get("quality") or 0), reverse=True)
    for clip in ranked:
        if clip.get("role") != "agent":
            continue
        sample = fold(clip.get("text"))
        sample_norm = normalize_for_match(str(clip.get("text") or ""))
        if not sample:
            continue
        if sample == wanted or (wanted_norm and sample_norm == wanted_norm):
            return clip
        sample_tokens = set((sample_norm or sample).split())
        if not wanted_tokens or not sample_tokens:
            continue
        overlap = len(wanted_tokens & sample_tokens) / max(len(wanted_tokens), len(sample_tokens))
        if overlap > best_score:
            best_score = overlap
            best = clip
    if best is not None and best_score >= 0.62:
        return best
    return None


def voice_rate(clips: list[dict[str, Any]]) -> float:
    rates: list[float] = []
    for clip in clips:
        duration = float(clip.get("duration") or 0)
        chars = len(collapse(clip.get("text")))
        if duration >= 0.4 and chars >= 8:
            rates.append(chars / duration)
    if not rates:
        return 1.0
    rates.sort()
    median = rates[len(rates) // 2]
    # speechSynthesis rate 1 tương đương khoảng 14 ký tự/giây.
    rate = median / 14.0
    return max(0.8, min(1.25, round(rate, 2)))


def probe_duration(path: Path) -> float:
    if shutil.which("ffprobe") is None or not path.is_file():
        return 0.0
    done = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(path),
        ],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    try:
        return max(0.0, float((done.stdout or "").strip() or 0))
    except ValueError:
        return 0.0


def speech_segments(path: Path) -> list[tuple[float, float]]:
    if shutil.which("ffmpeg") is None or not path.is_file():
        return []
    duration = probe_duration(path)
    done = subprocess.run(
        [
            "ffmpeg",
            "-i",
            str(path),
            "-af",
            "silencedetect=noise=-35dB:d=0.35",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    log = done.stderr or ""
    silences: list[tuple[float, float]] = []
    start: float | None = None
    for line in log.splitlines():
        found_start = _SILENCE_START.search(line)
        found_end = _SILENCE_END.search(line)
        if found_start:
            start = float(found_start.group(1))
        if found_end and start is not None:
            silences.append((start, float(found_end.group(1))))
            start = None
    segments: list[tuple[float, float]] = []
    cursor = 0.0
    for silence_start, silence_end in silences:
        if silence_start - cursor >= 0.25:
            segments.append((cursor, silence_start))
        cursor = max(cursor, silence_end)
    if duration and duration - cursor >= 0.25:
        segments.append((cursor, duration))
    return segments


def align_turns(turns: list[dict[str, Any]], segments: list[tuple[float, float]]) -> tuple[list[dict[str, Any]], bool]:
    aligned = [dict(turn) for turn in turns]
    if aligned and all(turn.get("start") is not None and turn.get("end") is not None for turn in aligned):
        return aligned, True
    if not segments or not aligned:
        return aligned, False
    if len(segments) == len(aligned):
        for turn, (start, end) in zip(aligned, segments):
            turn["start"] = start
            turn["end"] = end
        return aligned, True
    if len(segments) > len(aligned):
        # Gộp các đoạn ngắn liền nhau cho đến khi số đoạn bằng số lượt.
        merged = list(segments)
        while len(merged) > len(aligned):
            best = 0
            best_gap = None
            for index in range(len(merged) - 1):
                gap = merged[index + 1][0] - merged[index][1]
                if best_gap is None or gap < best_gap:
                    best_gap = gap
                    best = index
            start = merged[best][0]
            end = merged[best + 1][1]
            merged[best : best + 2] = [(start, end)]
        for turn, (start, end) in zip(aligned, merged):
            turn["start"] = start
            turn["end"] = end
        return aligned, True
    return aligned, False


def cut_clip(source: Path, dest: Path, start: float, end: float) -> bool:
    if shutil.which("ffmpeg") is None or not source.is_file():
        return False
    if end - start < 0.25:
        return False
    dest.parent.mkdir(parents=True, exist_ok=True)
    done = subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-i",
            str(source),
            "-ss",
            f"{start:.3f}",
            "-to",
            f"{end:.3f}",
            "-ac",
            "1",
            "-ar",
            "16000",
            str(dest),
        ],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    return done.returncode == 0 and dest.is_file() and dest.stat().st_size > 0


def new_clip_name() -> str:
    return f"{uuid.uuid4().hex}.wav"


def analyze_turns(transcript: str) -> list[dict[str, Any]]:
    return infer_roles(parse_timed_transcript(transcript))


def build_recording_analysis(
    *,
    recording_id: str,
    transcript: str,
    outcome: str,
    audio_path: Path | None,
    voice_dir: Path,
) -> dict[str, Any]:
    turns = analyze_turns(transcript)
    has_audio = bool(audio_path and audio_path.is_file())
    segments = speech_segments(audio_path) if has_audio and audio_path is not None else []
    turns, aligned = align_turns(turns, segments)
    quality = transcript_quality(turns, has_audio=has_audio, aligned=aligned, outcome=outcome)
    status = lesson_status(quality, turns)
    lessons = extract_lessons(turns, outcome=outcome, recording_id=recording_id)
    for lesson in lessons:
        lesson["quality"] = quality["score"]
        lesson["status"] = status if lesson.get("agentText") else status
    clips: list[dict[str, Any]] = []
    if has_audio and aligned and audio_path is not None:
        for turn in turns:
            if turn.get("role") != "agent":
                continue
            start = turn.get("start")
            end = turn.get("end")
            if start is None or end is None:
                continue
            stored = new_clip_name()
            dest = voice_dir / stored
            if not cut_clip(audio_path, dest, float(start), float(end)):
                continue
            clips.append(
                {
                    "recordingId": recording_id,
                    "role": "agent",
                    "text": redact_phones(collapse(turn.get("text"))),
                    "storedName": stored,
                    "start": float(start),
                    "end": float(end),
                    "duration": max(0.0, float(end) - float(start)),
                    "outcome": outcome,
                }
            )
    if not transcript.strip():
        quality["notes"] = list(quality.get("notes") or []) + [
            "Cần lời thoại để phân tích chính xác. Dán transcript hoặc tải file .txt/.vtt."
        ]
        status = "needs_review"
    return {
        "turns": turns,
        "quality": quality,
        "status": status,
        "aligned": aligned,
        "lessons": lessons,
        "clips": clips,
        "segmentCount": len(segments),
    }
