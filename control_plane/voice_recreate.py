"""Tái tạo câu nói gần giọng nhân viên thật: chọn đơn vị clip, ghép, chỉnh cao độ."""

from __future__ import annotations

import hashlib
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from control_plane.customers import collapse
from control_plane.vi_normalize import normalize_for_match, normalize_for_speech
from control_plane.voice_bank import build_agent_profiles, normalize_clip, select_clip
from control_plane.voice_enroll import clone_agent_voice, consent_allows_clone
from control_plane.voice_market import gate_reference
from control_plane.voice_match import semantic_score
from control_plane.voice_tts import pause_after_question, synthesize, tts_available

SAMPLE_RATE = 16000
MIN_UNIT_TOKENS = 3
CLIP_MATCH = 0.82
TTS_PITCH_HZ = 185.0


def plan_recreation(
    text: str,
    clips: list[dict[str, Any]],
    *,
    agent_id: str = "",
    phase: str = "",
) -> dict[str, Any]:
    spoken = normalize_for_speech(text)
    tokens = normalize_for_match(spoken).split()
    pool = _agent_pool(clips, agent_id=agent_id, phase=phase)
    exact = select_clip(pool, text, agent_id=agent_id, phase=phase) if text else None
    units = cover_units(spoken, pool) if tokens else []
    covered = sum(len(unit.get("tokens") or []) for unit in units if unit.get("kind") == "clip")
    coverage = round(covered / max(len(tokens), 1), 3)
    profiles = build_agent_profiles(pool)
    agent = collapse(agent_id) or "nv-chung"
    profile = profiles.get(agent) or profiles.get("nv-chung") or {}
    return {
        "text": spoken,
        "textNorm": " ".join(tokens),
        "agentId": agent,
        "exactClipId": str((exact or {}).get("id") or ""),
        "units": units,
        "coverage": coverage,
        "gapCount": sum(1 for unit in units if unit.get("kind") == "gap"),
        "clipCount": sum(1 for unit in units if unit.get("kind") == "clip"),
        "medianPitchHz": float(profile.get("medianPitchHz") or 0),
        "voiceRate": float(profile.get("voiceRate") or 1),
        "pauseSec": pause_after_question(spoken),
        "engineHint": _engine_hint(exact, coverage, units),
    }


def cover_units(text: str, clips: list[dict[str, Any]], *, min_span: int = MIN_UNIT_TOKENS) -> list[dict[str, Any]]:
    tokens = normalize_for_match(text).split()
    if not tokens:
        return []
    units: list[dict[str, Any]] = []
    index = 0
    while index < len(tokens):
        best: dict[str, Any] | None = None
        best_end = index
        best_score = 0.0
        for end in range(len(tokens), index, -1):
            span_len = end - index
            if span_len < min_span and end < len(tokens) and span_len != len(tokens) - index:
                continue
            span = " ".join(tokens[index:end])
            for clip in clips:
                sample = normalize_for_match(str(clip.get("text") or ""))
                if not sample:
                    continue
                if span == sample:
                    score = 1.2
                elif span in sample:
                    score = 0.96 + min(span_len, 8) / 100.0
                else:
                    score = semantic_score(span, sample)
                score += int(clip.get("quality") or 0) / 2000.0
                if score >= CLIP_MATCH and score > best_score:
                    best = clip
                    best_end = end
                    best_score = score
            if best is not None and best_score >= 1.05:
                break
        if best is not None and best_end > index:
            units.append(
                {
                    "kind": "clip",
                    "clipId": str(best.get("id") or ""),
                    "storedName": str(best.get("storedName") or ""),
                    "text": str(best.get("text") or ""),
                    "tokens": tokens[index:best_end],
                    "score": round(best_score, 3),
                    "pitchHz": float(best.get("pitchHz") or 0),
                }
            )
            index = best_end
            continue
        units.append({"kind": "gap", "tokens": [tokens[index]], "text": tokens[index]})
        index += 1
    return _merge_gaps(units)


def recreate_line(
    text: str,
    clips: list[dict[str, Any]],
    voice_dir: Path,
    dest: Path,
    *,
    agent_id: str = "",
    phase: str = "",
    consent: dict[str, Any] | None = None,
    allow_clone: bool = False,
    lexicon: dict[str, str] | None = None,
) -> dict[str, Any]:
    plan = plan_recreation(text, clips, agent_id=agent_id, phase=phase)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if plan.get("exactClipId"):
        clip = next((item for item in clips if str(item.get("id") or "") == plan["exactClipId"]), None)
        src = _clip_path(voice_dir, clip)
        if src is not None and normalize_clip(src, dest):
            return _result(plan, dest, engine="clip", coverage=1.0)
    built = _render_units(plan, clips, voice_dir, dest, lexicon=lexicon)
    if built.get("ok"):
        return built
    if allow_clone and consent_allows_clone(consent):
        reference = _best_reference(clips, voice_dir, agent_id=agent_id)
        if reference is not None:
            cloned = clone_agent_voice(plan["text"], dest, reference=reference, consent=consent)
            if cloned.get("ok") and dest.is_file():
                _finish_wav(dest, dest, pause=float(plan.get("pauseSec") or 0))
                return _result(plan, dest, engine="clone", coverage=1.0, extra={"clone": cloned})
    tts = synthesize(plan["text"], dest, rate=float(plan.get("voiceRate") or 1), lexicon=lexicon)
    if tts.get("ok") and dest.is_file():
        shifted = dest.with_name(dest.stem + "-pitched.wav")
        factor = pitch_factor(TTS_PITCH_HZ, float(plan.get("medianPitchHz") or 0))
        if abs(factor - 1.0) >= 0.02:
            if _pitch_shift(dest, shifted, factor) and shifted.is_file():
                shutil.move(str(shifted), str(dest))
        _finish_wav(dest, dest, pause=float(plan.get("pauseSec") or 0))
        return _result(plan, dest, engine=str(tts.get("engine") or "tts"), coverage=0.0)
    return _result(plan, dest, engine="", coverage=float(plan.get("coverage") or 0), ok=False)


def render_from_plan(
    plan: dict[str, Any],
    clips: list[dict[str, Any]],
    voice_dir: Path,
    dest: Path,
    *,
    lexicon: dict[str, str] | None = None,
) -> dict[str, Any]:
    return _render_units(plan, clips, voice_dir, dest, lexicon=lexicon)


def pre_render_agent_lines(
    lines: list[str],
    clips: list[dict[str, Any]],
    voice_dir: Path,
    renders_dir: Path,
    *,
    agent_id: str = "",
    consent: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    renders_dir.mkdir(parents=True, exist_ok=True)
    saved: list[dict[str, Any]] = []
    seen: set[str] = set()
    for line in lines:
        spoken = collapse(line)
        if not spoken:
            continue
        key = render_key(spoken, agent_id)
        if key in seen:
            continue
        seen.add(key)
        dest = renders_dir / f"{key}.wav"
        built = recreate_line(
            spoken,
            clips,
            voice_dir,
            dest,
            agent_id=agent_id,
            consent=consent,
            allow_clone=False,
        )
        if built.get("ok"):
            built["text"] = spoken
            saved.append(built)
    return saved


def render_key(text: str, agent_id: str = "") -> str:
    blob = f"{normalize_for_match(text)}|{collapse(agent_id)}"
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:24]


def pitch_factor(source_hz: float, target_hz: float) -> float:
    if source_hz < 60 or target_hz < 60:
        return 1.0
    return max(0.88, min(1.15, float(target_hz) / float(source_hz)))


def concat_wavs(paths: list[Path], dest: Path, *, pause_sec: float = 0.0) -> bool:
    existing = [path for path in paths if path.is_file() and path.stat().st_size > 80]
    if not existing:
        return False
    dest.parent.mkdir(parents=True, exist_ok=True)
    if len(existing) == 1 and pause_sec <= 0.02:
        return _finish_wav(existing[0], dest, pause=0.0)
    if shutil.which("ffmpeg") is None:
        return False
    with tempfile.TemporaryDirectory(prefix="ghiam-concat-") as tmp:
        folder = Path(tmp)
        prepared: list[Path] = []
        for index, path in enumerate(existing):
            pcm = folder / f"{index:03d}.wav"
            if not _to_pcm16(path, pcm):
                continue
            prepared.append(pcm)
            if pause_sec > 0.04 and index < len(existing) - 1:
                silence = folder / f"{index:03d}-gap.wav"
                if _silence_wav(silence, pause_sec):
                    prepared.append(silence)
        if not prepared:
            return False
        if len(prepared) == 1:
            return _finish_wav(prepared[0], dest, pause=0.0)
        listing = folder / "list.txt"
        listing.write_text("".join(f"file '{item}'\n" for item in prepared), encoding="utf-8")
        joined = folder / "joined.wav"
        done = subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(listing),
                "-ac",
                "1",
                "-ar",
                str(SAMPLE_RATE),
                str(joined),
            ],
            capture_output=True,
            text=True,
            timeout=40,
            check=False,
        )
        if done.returncode != 0 or not joined.is_file():
            return False
        return _finish_wav(joined, dest, pause=0.0)


def _render_units(
    plan: dict[str, Any],
    clips: list[dict[str, Any]],
    voice_dir: Path,
    dest: Path,
    *,
    lexicon: dict[str, str] | None = None,
) -> dict[str, Any]:
    units = list(plan.get("units") or [])
    if not units:
        return _result(plan, dest, engine="", coverage=0.0, ok=False)
    clip_lookup = {str(item.get("id") or ""): item for item in clips}
    with tempfile.TemporaryDirectory(prefix="ghiam-units-") as tmp:
        folder = Path(tmp)
        pieces: list[Path] = []
        used_clips: list[str] = []
        for index, unit in enumerate(units):
            piece = folder / f"{index:03d}.wav"
            if unit.get("kind") == "clip":
                clip = clip_lookup.get(str(unit.get("clipId") or ""))
                src = _clip_path(voice_dir, clip) if clip else voice_dir / str(unit.get("storedName") or "")
                if src is None or not src.is_file():
                    continue
                if not normalize_clip(src, piece):
                    continue
                pieces.append(piece)
                if unit.get("clipId"):
                    used_clips.append(str(unit.get("clipId")))
                continue
            gap_text = " ".join(unit.get("tokens") or [])
            if not gap_text:
                continue
            spoken = normalize_for_speech(gap_text, lexicon)
            tts = synthesize(spoken, piece, rate=float(plan.get("voiceRate") or 1), lexicon=lexicon)
            if not tts.get("ok") or not piece.is_file():
                continue
            factor = pitch_factor(TTS_PITCH_HZ, float(plan.get("medianPitchHz") or 0))
            if abs(factor - 1.0) >= 0.02:
                shifted = folder / f"{index:03d}-p.wav"
                if _pitch_shift(piece, shifted, factor):
                    piece = shifted
            pieces.append(piece)
        if not pieces:
            return _result(plan, dest, engine="", coverage=float(plan.get("coverage") or 0), ok=False)
        pause = 0.04
        if float(plan.get("pauseSec") or 0) >= 0.3:
            pause = 0.12
        ok = concat_wavs(pieces, dest, pause_sec=pause)
        engine = "unit-select" if not any(unit.get("kind") == "gap" for unit in units) else "unit-select+tts"
        return _result(plan, dest, engine=engine, coverage=float(plan.get("coverage") or 0), ok=ok, extra={"clipIds": used_clips})


def _agent_pool(clips: list[dict[str, Any]], *, agent_id: str, phase: str) -> list[dict[str, Any]]:
    pool = [clip for clip in clips if str(clip.get("role") or "agent") == "agent"]
    if agent_id:
        same = [clip for clip in pool if collapse(str(clip.get("agentId") or "")) == collapse(agent_id)]
        if same:
            pool = same
    if phase:
        phased = [clip for clip in pool if collapse(str(clip.get("phase") or "")) == collapse(phase)]
        if phased:
            pool = phased
    return pool


def _merge_gaps(units: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    for unit in units:
        if merged and unit.get("kind") == "gap" and merged[-1].get("kind") == "gap":
            merged[-1]["tokens"] = list(merged[-1].get("tokens") or []) + list(unit.get("tokens") or [])
            merged[-1]["text"] = " ".join(merged[-1]["tokens"])
            continue
        if unit.get("kind") == "gap":
            unit = dict(unit)
            unit["text"] = " ".join(unit.get("tokens") or [])
        merged.append(unit)
    return merged


def _engine_hint(exact: dict[str, Any] | None, coverage: float, units: list[dict[str, Any]]) -> str:
    if exact:
        return "clip"
    if coverage >= 0.99 and units and all(unit.get("kind") == "clip" for unit in units):
        return "unit-select"
    if coverage >= 0.45:
        return "unit-select+tts"
    if tts_available().get("available"):
        return "tts-local"
    return "tts"


def _clip_path(voice_dir: Path, clip: dict[str, Any] | None) -> Path | None:
    if not clip:
        return None
    name = str(clip.get("storedName") or "")
    if not name:
        return None
    path = voice_dir / Path(name).name
    if path.is_file() and path.parent == voice_dir:
        return path
    return None


def _best_reference(clips: list[dict[str, Any]], voice_dir: Path, *, agent_id: str) -> Path | None:
    ranked = sorted(
        _agent_pool(clips, agent_id=agent_id, phase=""),
        key=lambda item: int(item.get("quality") or 0),
        reverse=True,
    )
    for clip in ranked:
        if str(clip.get("role") or "agent") == "customer":
            continue
        gate = gate_reference(
            duration_sec=float(clip.get("duration") or 0),
            snr_db=float(clip.get("snrDb") or 0),
            overlap=bool(clip.get("overlap")),
            role=str(clip.get("role") or "agent"),
            quality=int(clip.get("quality") or 0),
        )
        reasons = set(gate.get("reasons") or [])
        if reasons & {"customer_voice_forbidden", "overlap"}:
            continue
        path = _clip_path(voice_dir, clip)
        if path is not None:
            return path
    return None


def _to_pcm16(src: Path, dest: Path) -> bool:
    done = subprocess.run(
        ["ffmpeg", "-y", "-i", str(src), "-ac", "1", "-ar", str(SAMPLE_RATE), str(dest)],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    return done.returncode == 0 and dest.is_file() and dest.stat().st_size > 80


def _silence_wav(dest: Path, seconds: float) -> bool:
    duration = max(0.04, min(0.45, float(seconds)))
    done = subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"anullsrc=r={SAMPLE_RATE}:cl=mono:d={duration:.3f}",
            str(dest),
        ],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    return done.returncode == 0 and dest.is_file()


def _pitch_shift(src: Path, dest: Path, factor: float) -> bool:
    factor = max(0.88, min(1.15, float(factor)))
    if abs(factor - 1.0) < 0.02:
        shutil.copyfile(src, dest)
        return dest.is_file()
    new_rate = int(SAMPLE_RATE * factor)
    tempo = 1.0 / factor
    done = subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-i",
            str(src),
            "-af",
            f"asetrate={new_rate},aresample={SAMPLE_RATE},atempo={tempo:.4f}",
            "-ac",
            "1",
            str(dest),
        ],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    return done.returncode == 0 and dest.is_file() and dest.stat().st_size > 80


def _finish_wav(src: Path, dest: Path, *, pause: float) -> bool:
    if shutil.which("ffmpeg") is None:
        if src != dest:
            shutil.copyfile(src, dest)
        return dest.is_file()
    fade = "loudnorm=I=-16:LRA=11:TP=-1.5,afade=t=in:st=0:d=0.025,areverse,afade=t=in:st=0:d=0.025,areverse"
    if pause >= 0.2:
        with tempfile.TemporaryDirectory(prefix="ghiam-pause-") as tmp:
            body = Path(tmp) / "body.wav"
            tail = Path(tmp) / "tail.wav"
            if not _to_pcm16(src, body):
                return False
            if not _silence_wav(tail, pause):
                return normalize_clip(src, dest) if src != dest else dest.is_file()
            return concat_wavs([body, tail], dest, pause_sec=0.0)
    done = subprocess.run(
        ["ffmpeg", "-y", "-i", str(src), "-af", fade, "-ac", "1", "-ar", str(SAMPLE_RATE), str(dest)],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    return done.returncode == 0 and dest.is_file() and dest.stat().st_size > 80


def _result(
    plan: dict[str, Any],
    dest: Path,
    *,
    engine: str,
    coverage: float,
    ok: bool | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    exists = dest.is_file() and dest.stat().st_size > 80
    payload = {
        "ok": exists if ok is None else bool(ok and exists),
        "engine": engine,
        "path": str(dest) if exists else "",
        "storedName": dest.name if exists else "",
        "coverage": coverage,
        "textNorm": str(plan.get("textNorm") or ""),
        "agentId": str(plan.get("agentId") or ""),
        "clipIds": [unit.get("clipId") for unit in plan.get("units") or [] if unit.get("kind") == "clip"],
        "gapCount": int(plan.get("gapCount") or 0),
        "medianPitchHz": float(plan.get("medianPitchHz") or 0),
        "voiceRate": float(plan.get("voiceRate") or 1),
    }
    if extra:
        payload.update(extra)
    return payload
