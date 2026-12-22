"""Hồ sơ giọng NV: enrollment, độ giống, DER, consent. Cấm clone khách."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from control_plane.call_close import fold
from control_plane.customers import collapse
from control_plane.pc_audio_metrics import SAMPLE_RATE, decode_pcm, pitch_stats, pcm_metrics, spectral_stats


def voiceprint_from_samples(samples: np.ndarray) -> dict[str, float]:
    pitch = pitch_stats(samples)
    pcm = pcm_metrics(samples)
    spec = spectral_stats(samples)
    return {
        "pitchHz": float(pitch.get("pitchHz") or 0),
        "rms": float(pcm.get("rms") or 0),
        "centroid": float(spec.get("spectralCentroidHz") or spec.get("centroidHz") or 0),
        "zcr": float(pcm.get("zeroCrossingRate") or pcm.get("zcr") or 0),
    }


def voiceprint_file(path: Path) -> dict[str, float]:
    return voiceprint_from_samples(decode_pcm(path, sample_rate=SAMPLE_RATE))


def similarity(left: dict[str, float], right: dict[str, float]) -> float:
    keys = ("pitchHz", "rms", "centroid", "zcr")
    num = 0.0
    den_l = 0.0
    den_r = 0.0
    for key in keys:
        a = float(left.get(key) or 0)
        b = float(right.get(key) or 0)
        num += a * b
        den_l += a * a
        den_r += b * b
    if den_l <= 0 or den_r <= 0:
        return 0.0
    return round(num / ((den_l ** 0.5) * (den_r ** 0.5)), 3)


def match_enrollment(print_: dict[str, float], bank: list[dict[str, Any]], *, threshold: float = 0.92) -> dict[str, Any] | None:
    best = None
    best_score = 0.0
    for item in bank:
        if str(item.get("role") or "agent") != "agent":
            continue
        score = similarity(print_, item.get("voiceprint") or {})
        if score > best_score:
            best_score = score
            best = item
    if best is None or best_score < threshold:
        return None
    return {**best, "similarity": best_score}


def der_score(predicted: list[dict[str, Any]], gold: list[dict[str, Any]], *, step: float = 0.05) -> float:
    if not gold:
        return 0.0 if not predicted else 1.0
    end = max(float(item.get("end") or 0) for item in gold + predicted) if (gold or predicted) else 0.0
    if end <= 0:
        return 0.0
    miss = 0
    total = 0
    t = 0.0
    while t < end:
        total += 1
        g = next((item.get("role") for item in gold if float(item.get("start") or 0) <= t < float(item.get("end") or 0)), "")
        p = next((item.get("role") for item in predicted if float(item.get("start") or 0) <= t < float(item.get("end") or 0)), "")
        if g and g != p:
            miss += 1
        t += step
    return round(miss / max(total, 1), 3)


def overlap_blocks_clip(start: float, end: float, segments: list[dict[str, Any]]) -> bool:
    for seg in segments:
        if str(seg.get("role") or "") != "customer":
            continue
        hit = max(0.0, min(end, float(seg.get("end") or 0)) - max(start, float(seg.get("start") or 0)))
        if hit >= 0.18:
            return True
    return False


def ivr_or_mailbox(text: str) -> bool:
    folded = fold(text)
    markers = ("hop thu", "de lai loi nhan", "sau tieng bip", "tieng bip", "phim 1", "tong dai", "vui long cho")
    return any(marker in folded for marker in markers)


def consent_allows_clone(consent: dict[str, Any] | None) -> bool:
    if not consent:
        return False
    if str(consent.get("role") or "") != "agent":
        return False
    if not consent.get("agreed"):
        return False
    if consent.get("revoked"):
        return False
    return True


def clone_agent_voice(
    text: str,
    dest: Path,
    *,
    reference: Path,
    consent: dict[str, Any] | None,
    source: str = "",
) -> dict[str, Any]:
    if not consent_allows_clone(consent):
        return {"ok": False, "reason": "need_agent_consent", "engine": ""}
    if str((consent or {}).get("role")) == "customer":
        return {"ok": False, "reason": "customer_clone_forbidden", "engine": ""}
    if not (consent or {}).get("challengeOk"):
        return {"ok": False, "reason": "need_consent_challenge", "engine": ""}
    folded_source = fold(source)
    if any(marker in folded_source for marker in ("fakeyou", "celebrity", "cong dong", "community")):
        return {"ok": False, "reason": "community_voice_forbidden", "engine": ""}
    try:
        from vieneu import Vieneu  # type: ignore
    except Exception:
        return {"ok": False, "reason": "vieneu_not_installed", "engine": "clip-bank"}
    try:
        tts = Vieneu()
        audio = tts.infer(text, ref_audio=str(reference), denoise=True)
        dest.parent.mkdir(parents=True, exist_ok=True)
        tts.save(audio, str(dest))
    except Exception as exc:
        return {"ok": False, "reason": str(exc)[:160], "engine": "vieneu"}
    return {"ok": dest.is_file(), "engine": "vieneu", "path": str(dest)}


def load_enrollments(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return []
    return list(data.get("agents") or data if isinstance(data, list) else [])


def save_enrollments(path: Path, agents: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"agents": agents}, ensure_ascii=False, indent=2), encoding="utf-8")
