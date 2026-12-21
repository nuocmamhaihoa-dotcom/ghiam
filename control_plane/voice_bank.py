"""Kho giọng nhân viên: hồ sơ theo người, chuẩn hóa clip, chọn clip khi gọi."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

from control_plane.call_learn import match_voice_clip, voice_rate
from control_plane.customers import collapse
from control_plane.vi_normalize import normalize_for_match
from control_plane.voice_match import select_clip_semantic


def agent_id_from_meta(meta: dict[str, Any], filename: str = "") -> str:
    for key in ("agentId", "account", "cnam", "agent"):
        value = collapse(str(meta.get(key) or ""))
        if value:
            return value[:80]
    stem = Path(filename).stem
    if stem.upper().startswith("C") and "-" in stem:
        return stem.split("-", 1)[0][:80]
    return "nv-chung"


def normalize_clip(src: Path, dest: Path) -> bool:
    if shutil.which("ffmpeg") is None or not src.is_file():
        return False
    dest.parent.mkdir(parents=True, exist_ok=True)
    done = subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-i",
            str(src),
            "-af",
            "loudnorm=I=-16:LRA=11:TP=-1.5,afade=t=in:st=0:d=0.03,areverse,afade=t=in:st=0:d=0.03,areverse",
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


def build_agent_profiles(clips: list[dict[str, Any]]) -> dict[str, Any]:
    groups: dict[str, list[dict[str, Any]]] = {}
    for clip in clips:
        agent = collapse(str(clip.get("agentId") or "nv-chung")) or "nv-chung"
        groups.setdefault(agent, []).append(clip)
    profiles = {}
    for agent, items in groups.items():
        pitches = sorted(float(item.get("pitchHz") or 0) for item in items if item.get("pitchHz"))
        qualities = [int(item.get("quality") or 0) for item in items]
        profiles[agent] = {
            "agentId": agent,
            "clipCount": len(items),
            "medianPitchHz": pitches[len(pitches) // 2] if pitches else 0.0,
            "avgQuality": round(sum(qualities) / len(qualities), 1) if qualities else 0.0,
            "voiceRate": voice_rate(items),
        }
    return profiles


def select_clip(
    clips: list[dict[str, Any]],
    text: str,
    *,
    agent_id: str = "",
    phase: str = "",
) -> dict[str, Any] | None:
    pool = [clip for clip in clips if clip.get("role") == "agent"]
    if agent_id:
        same = [clip for clip in pool if collapse(str(clip.get("agentId") or "")) == agent_id]
        if same:
            pool = same
    if phase:
        phased = [clip for clip in pool if collapse(str(clip.get("phase") or "")) == phase]
        if phased:
            pool = phased
    ranked = sorted(pool, key=lambda item: int(item.get("quality") or 0), reverse=True)
    wanted = normalize_for_match(text)
    exact = match_voice_clip(ranked, text)
    if exact:
        return exact
    best = None
    best_score = 0.0
    wanted_tokens = set(wanted.split())
    for clip in ranked:
        sample = normalize_for_match(str(clip.get("text") or ""))
        if not sample or not wanted_tokens:
            continue
        sample_tokens = set(sample.split())
        overlap = len(wanted_tokens & sample_tokens) / max(len(wanted_tokens), len(sample_tokens))
        if overlap > best_score:
            best_score = overlap
            best = clip
    if best is not None and best_score >= 0.62:
        return best
    return select_clip_semantic(ranked, text, agent_id=agent_id, phase=phase)


def write_voice_bank(path: Path, clips: list[dict[str, Any]]) -> dict[str, Any]:
    payload = {
        "rate": voice_rate(clips),
        "clipCount": len(clips),
        "agents": build_agent_profiles(clips),
        "clips": clips,
        "customerClips": 0,
        "version": 1,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file():
        stamp = path.with_name(path.stem + "-prev.json")
        shutil.copyfile(path, stamp)
        payload["version"] = 2
        payload["previous"] = str(stamp.name)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return payload


def rollback_voice_bank(path: Path) -> bool:
    prev = path.with_name(path.stem + "-prev.json")
    if not prev.is_file():
        return False
    shutil.copyfile(prev, path)
    return True
