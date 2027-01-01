"""Tách người nói và gán vai NV/khách: stereo, pyannote nếu có, hoặc xen kẽ."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from control_plane.pc_audio_metrics import SAMPLE_RATE, decode_pcm, energy_vad, stereo_profile


def diarize_available() -> dict[str, Any]:
    try:
        import pyannote.audio  # noqa: F401

        return {"available": True, "engine": "pyannote"}
    except Exception:
        return {"available": False, "engine": "local-vad"}


def _overlap(a: tuple[float, float], b: tuple[float, float]) -> float:
    return max(0.0, min(a[1], b[1]) - max(a[0], b[0]))


def diarize_stereo(path: Path) -> dict[str, Any] | None:
    profile = stereo_profile(path)
    if not profile.get("stereo"):
        return None
    stereo = decode_pcm(path, sample_rate=SAMPLE_RATE, channels=2)
    if stereo.ndim != 2:
        return None
    left = energy_vad(stereo[:, 0])
    right = energy_vad(stereo[:, 1])
    # Kênh nói nhiều hơn ở đầu file thường là NV gọi ra.
    left_first = left[0][0] if left else 1e9
    right_first = right[0][0] if right else 1e9
    agent_ch = "left" if left_first <= right_first else "right"
    segments: list[dict[str, Any]] = []
    for start, end in left:
        segments.append({"start": start, "end": end, "speaker": "left", "role": "agent" if agent_ch == "left" else "customer"})
    for start, end in right:
        segments.append({"start": start, "end": end, "speaker": "right", "role": "agent" if agent_ch == "right" else "customer"})
    segments.sort(key=lambda item: (item["start"], item["end"]))
    overlap = 0.0
    for ls, le in left:
        for rs, re in right:
            overlap += _overlap((ls, le), (rs, re))
    return {
        "engine": "stereo",
        "agentChannel": agent_ch,
        "segments": segments,
        "overlapSec": round(overlap, 3),
        "bargeInCount": sum(1 for ls, le in left for rs, re in right if _overlap((ls, le), (rs, re)) >= 0.18),
    }


def diarize_pyannote(path: Path) -> dict[str, Any] | None:
    try:
        from pyannote.audio import Pipeline  # type: ignore
    except Exception:
        return None
    pipeline = None
    for model_id in (
        "pyannote/speaker-diarization-community-1",
        "pyannote/speaker-diarization-3.1",
    ):
        try:
            pipeline = Pipeline.from_pretrained(model_id)
            break
        except Exception:
            pipeline = None
    if pipeline is None:
        return None
    try:
        annotation = pipeline(str(path))
    except Exception:
        return None
    segments: list[dict[str, Any]] = []
    speakers: list[str] = []
    for turn, _, speaker in annotation.itertracks(yield_label=True):
        label = str(speaker)
        if label not in speakers:
            speakers.append(label)
        segments.append({"start": float(turn.start), "end": float(turn.end), "speaker": label, "role": ""})
    if not segments:
        return None
    first = segments[0]["speaker"]
    for item in segments:
        item["role"] = "agent" if item["speaker"] == first else "customer"
    overlap = 0.0
    barge = 0
    for i, left in enumerate(segments):
        for right in segments[i + 1 :]:
            if right["start"] >= left["end"]:
                break
            hit = _overlap((left["start"], left["end"]), (right["start"], right["end"]))
            if hit >= 0.18 and left["speaker"] != right["speaker"]:
                overlap += hit
                barge += 1
    return {
        "engine": "pyannote",
        "agentChannel": first,
        "segments": segments,
        "overlapSec": round(overlap, 3),
        "bargeInCount": barge,
    }


def diarize_mono_vad(path: Path) -> dict[str, Any]:
    samples = decode_pcm(path, channels=1)
    vad = energy_vad(samples)
    segments = []
    for index, (start, end) in enumerate(vad):
        segments.append(
            {
                "start": start,
                "end": end,
                "speaker": "spk0" if index % 2 == 0 else "spk1",
                "role": "agent" if index % 2 == 0 else "customer",
                "roleGuessed": True,
            }
        )
    return {
        "engine": "vad-alternate",
        "agentChannel": "spk0",
        "segments": segments,
        "overlapSec": 0.0,
        "bargeInCount": 0,
    }


def diarize_sortformer(path: Path) -> dict[str, Any] | None:
    try:
        from nemo.collections.asr.models import SortformerEncLabelModel  # type: ignore
    except Exception:
        return None
    try:
        model = SortformerEncLabelModel.from_pretrained("nvidia/diar_streaming_sortformer_4spk-v2.1")
        predicted = model.diarize(audio=[str(path)], batch_size=1)
    except Exception:
        return None
    segments: list[dict[str, Any]] = []
    rows = predicted[0] if predicted else []
    for item in rows:
        if isinstance(item, (list, tuple)) and len(item) >= 3:
            start, end, speaker = float(item[0]), float(item[1]), str(item[2])
        elif isinstance(item, dict):
            start, end, speaker = float(item.get("start") or 0), float(item.get("end") or 0), str(item.get("speaker") or "spk0")
        else:
            continue
        segments.append({"start": start, "end": end, "speaker": speaker, "role": ""})
    if not segments:
        return None
    first = segments[0]["speaker"]
    for item in segments:
        item["role"] = "agent" if item["speaker"] == first else "customer"
    return {
        "engine": "sortformer",
        "agentChannel": first,
        "segments": segments,
        "overlapSec": 0.0,
        "bargeInCount": 0,
    }


def diarize_file(path: Path, *, prefer_pyannote: bool = True) -> dict[str, Any]:
    if prefer_pyannote:
        found = diarize_pyannote(path)
        if found:
            found["needsReview"] = False
            return found
        streamed = diarize_sortformer(path)
        if streamed:
            streamed["needsReview"] = False
            return streamed
    stereo = diarize_stereo(path)
    if stereo:
        stereo["needsReview"] = False
        return stereo
    guessed = diarize_mono_vad(path)
    guessed["needsReview"] = True
    return guessed


def assign_roles_from_diarization(turns: list[dict[str, Any]], diarization: dict[str, Any]) -> list[dict[str, Any]]:
    segments = list(diarization.get("segments") or [])
    if not turns or not segments:
        return turns
    labeled = [dict(turn) for turn in turns]
    known = [turn for turn in labeled if turn.get("role") in {"agent", "customer"} and not turn.get("roleGuessed")]
    if len(known) >= max(1, len(labeled) // 2):
        return labeled
    for turn in labeled:
        start = turn.get("start")
        end = turn.get("end")
        if start is None or end is None:
            continue
        best = None
        best_hit = 0.0
        for seg in segments:
            hit = _overlap((float(start), float(end)), (float(seg["start"]), float(seg["end"])))
            if hit > best_hit:
                best_hit = hit
                best = seg
        if best and best.get("role") in {"agent", "customer"} and best_hit >= 0.12:
            turn["role"] = best["role"]
            turn["speaker"] = best.get("speaker")
            turn["roleGuessed"] = bool(best.get("roleGuessed"))
    return labeled
