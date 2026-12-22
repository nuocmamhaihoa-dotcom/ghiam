"""AMD từ tín hiệu: beep hộp thư, SIT, im lặng, chuông — không chỉ từ lời."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from control_plane.call_close import detect_line_event, fold
from control_plane.pc_audio_metrics import SAMPLE_RATE, decode_pcm, energy_vad, frame_rms

_CALLGUARD = ("ai day", "alo ai", "xin cho", "vui long cho", "who is calling")
_DISCONNECT = ("khong lien lac duoc", "thue bao", "khong co thuc", "so may khong dung")


def _band_energy(samples: np.ndarray, sample_rate: int, low: float, high: float) -> float:
    if samples.size < 32:
        return 0.0
    spec = np.abs(np.fft.rfft(samples * np.hanning(samples.size)))
    freqs = np.fft.rfftfreq(samples.size, 1.0 / sample_rate)
    mask = (freqs >= low) & (freqs <= high)
    if not np.any(mask):
        return 0.0
    return float(np.mean(spec[mask]))


def detect_beep(samples: np.ndarray, sample_rate: int = SAMPLE_RATE) -> dict[str, Any]:
    if samples.size < sample_rate // 5:
        return {"beep": False, "atSec": 0.0, "hz": 0.0}
    hop = int(sample_rate * 0.05)
    win = int(sample_rate * 0.12)
    best = 0.0
    best_at = 0.0
    best_hz = 0.0
    for start in range(0, max(1, samples.size - win), hop):
        chunk = samples[start : start + win]
        spec = np.abs(np.fft.rfft(chunk * np.hanning(chunk.size)))
        freqs = np.fft.rfftfreq(chunk.size, 1.0 / sample_rate)
        band = (freqs >= 700) & (freqs <= 1800)
        if not np.any(band):
            continue
        peak_idx = int(np.argmax(spec[band]))
        peak = float(spec[band][peak_idx])
        total = float(np.mean(spec) + 1e-9)
        ratio = peak / total
        if ratio > best:
            best = ratio
            best_at = start / sample_rate
            best_hz = float(freqs[band][peak_idx])
    hit = best >= 8.0
    return {"beep": hit, "atSec": round(best_at, 3), "hz": round(best_hz, 1), "ratio": round(best, 2)}


def detect_sit(samples: np.ndarray, sample_rate: int = SAMPLE_RATE) -> bool:
    if samples.size < sample_rate:
        return False
    head = samples[: sample_rate * 2]
    e1 = _band_energy(head, sample_rate, 900, 1000)
    e2 = _band_energy(head, sample_rate, 1350, 1450)
    e3 = _band_energy(head, sample_rate, 1750, 1850)
    speech = _band_energy(head, sample_rate, 200, 700)
    return e1 > speech * 1.8 and e2 > speech * 1.6 and e3 > speech * 1.4


def amd_from_signal(
    path: Path | None,
    *,
    transcript: str = "",
    duration: float = 0.0,
    speech_ratio: float = 0.0,
    leading_silence: float = 0.0,
) -> dict[str, Any]:
    event = detect_line_event(transcript)
    folded = fold(transcript)
    samples = decode_pcm(path) if path is not None else np.zeros(0, dtype=np.float32)
    beep = detect_beep(samples) if samples.size else {"beep": False, "atSec": 0.0, "hz": 0.0}
    sit = detect_sit(samples) if samples.size else False
    vad = energy_vad(samples) if samples.size else []
    rms = frame_rms(samples) if samples.size else np.zeros(0, dtype=np.float32)
    label = "HUMAN"
    cause = "conversation"
    if sit or any(marker in folded for marker in _DISCONNECT):
        label, cause = "MACHINE", "DISCONNECT"
    elif beep.get("beep") or event == "voicemail":
        label, cause = "MACHINE", "MACHINE_BEEP" if beep.get("beep") else "voicemail"
    elif event == "busy":
        label, cause = "MACHINE", "busy"
    elif event == "no_answer" or (duration and duration < 8 and speech_ratio < 0.18):
        label, cause = "MACHINE", "INITIALSILENCE" if leading_silence >= 6 else "no_answer"
    elif any(marker in folded for marker in _CALLGUARD):
        label, cause = "HUMAN", "CALLGUARD_PHRASE"
    elif speech_ratio < 0.08 and (not vad):
        label, cause = "MACHINE", "SILENCE"
    elif float(np.mean(rms) if rms.size else 0) < 0.004 and speech_ratio < 0.12:
        label, cause = "MACHINE", "MACHINE_STATIC"
    elif speech_ratio >= 0.2 or vad:
        label, cause = "HUMAN", "HUMAN"
    else:
        label, cause = "NOTSURE", "unknown"
    drop_ok = cause == "MACHINE_BEEP"
    return {
        "amdStatus": label,
        "amdCause": cause,
        "beep": beep,
        "sit": sit,
        "voicemailDropReady": drop_ok,
        "learnable": label == "HUMAN" and cause in {"HUMAN", "CALLGUARD_PHRASE"},
    }
