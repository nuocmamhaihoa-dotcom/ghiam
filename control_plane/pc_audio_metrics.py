"""Đo tín hiệu ghi âm cuộc gọi: VAD, phổ, cao độ, stereo, SNR clip."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import numpy as np

SAMPLE_RATE = 16000


def probe_channels(path: Path) -> int:
    if shutil.which("ffprobe") is None or not path.is_file():
        return 0
    done = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "a:0",
            "-show_entries",
            "stream=channels",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    try:
        payload = json.loads(done.stdout or "{}")
        stream = (payload.get("streams") or [{}])[0]
        return int(stream.get("channels") or 0)
    except (TypeError, ValueError, json.JSONDecodeError):
        return 0


def decode_pcm(path: Path, *, sample_rate: int = SAMPLE_RATE, channels: int = 1) -> np.ndarray:
    if shutil.which("ffmpeg") is None or not path.is_file():
        return np.zeros(0, dtype=np.float32)
    done = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(path),
            "-ac",
            str(max(1, channels)),
            "-ar",
            str(sample_rate),
            "-f",
            "s16le",
            "-",
        ],
        capture_output=True,
        timeout=90,
        check=False,
    )
    if done.returncode != 0 or not done.stdout:
        return np.zeros(0, dtype=np.float32)
    samples = np.frombuffer(done.stdout, dtype=np.int16).astype(np.float32) / 32768.0
    if channels > 1:
        usable = (samples.size // channels) * channels
        samples = samples[:usable].reshape(-1, channels)
    return samples


def mono_mix(samples: np.ndarray) -> np.ndarray:
    if samples.ndim == 1:
        return samples
    if samples.size == 0:
        return np.zeros(0, dtype=np.float32)
    return np.mean(samples, axis=1).astype(np.float32)


def frame_rms(samples: np.ndarray, sample_rate: int = SAMPLE_RATE, frame_ms: int = 30, hop_ms: int = 10) -> np.ndarray:
    if samples.size == 0:
        return np.zeros(0, dtype=np.float32)
    frame = max(1, int(sample_rate * frame_ms / 1000))
    hop = max(1, int(sample_rate * hop_ms / 1000))
    if samples.size < frame:
        return np.array([float(np.sqrt(np.mean(np.square(samples))))], dtype=np.float32)
    count = 1 + (samples.size - frame) // hop
    out = np.empty(count, dtype=np.float32)
    for index in range(count):
        start = index * hop
        window = samples[start : start + frame]
        out[index] = float(np.sqrt(np.mean(np.square(window))))
    return out


def energy_vad(
    samples: np.ndarray,
    sample_rate: int = SAMPLE_RATE,
    *,
    frame_ms: int = 30,
    hop_ms: int = 10,
    min_speech: float = 0.25,
    merge_gap: float = 0.20,
) -> list[tuple[float, float]]:
    mono = mono_mix(samples)
    rms = frame_rms(mono, sample_rate, frame_ms, hop_ms)
    if rms.size == 0:
        return []
    noise = float(np.percentile(rms, 20))
    thresh = max(noise * 3.2, 0.012)
    hop = hop_ms / 1000.0
    voiced = rms >= thresh
    segments: list[tuple[float, float]] = []
    start: float | None = None
    for index, flag in enumerate(voiced):
        t = index * hop
        if flag and start is None:
            start = t
        elif not flag and start is not None:
            segments.append((start, t + frame_ms / 1000.0))
            start = None
    if start is not None:
        duration = mono.size / float(sample_rate)
        segments.append((start, duration))
    merged: list[tuple[float, float]] = []
    for start_t, end_t in segments:
        if not merged:
            merged.append((start_t, end_t))
            continue
        prev_start, prev_end = merged[-1]
        if start_t - prev_end <= merge_gap:
            merged[-1] = (prev_start, end_t)
        else:
            merged.append((start_t, end_t))
    return [(start, end) for start, end in merged if end - start >= min_speech]


def merge_segments(*groups: list[tuple[float, float]]) -> list[tuple[float, float]]:
    items = [pair for group in groups for pair in group]
    if not items:
        return []
    items.sort()
    merged = [items[0]]
    for start, end in items[1:]:
        prev_start, prev_end = merged[-1]
        if start <= prev_end + 0.12:
            merged[-1] = (prev_start, max(prev_end, end))
        else:
            merged.append((start, end))
    return merged


def pcm_metrics(samples: np.ndarray) -> dict[str, float]:
    mono = mono_mix(samples)
    if mono.size == 0:
        return {
            "rms": 0.0,
            "peak": 0.0,
            "crestFactor": 0.0,
            "clippingRatio": 0.0,
            "dcOffset": 0.0,
            "loudnessDb": -120.0,
            "zeroCrossingRate": 0.0,
        }
    peak = float(np.max(np.abs(mono)))
    rms = float(np.sqrt(np.mean(np.square(mono))))
    clipping = float(np.mean(np.abs(mono) > 0.98))
    zcr = float(np.mean(np.abs(np.diff(np.signbit(mono).astype(np.int8))))) if mono.size > 1 else 0.0
    loudness = 20.0 * float(np.log10(rms + 1e-9))
    return {
        "rms": round(rms, 5),
        "peak": round(peak, 5),
        "crestFactor": round(peak / rms, 3) if rms > 1e-8 else 0.0,
        "clippingRatio": round(clipping, 5),
        "dcOffset": round(float(np.mean(mono)), 6),
        "loudnessDb": round(loudness, 2),
        "zeroCrossingRate": round(zcr, 5),
    }


def estimate_snr_db(samples: np.ndarray, segments: list[tuple[float, float]], sample_rate: int = SAMPLE_RATE) -> float:
    mono = mono_mix(samples)
    if mono.size == 0 or not segments:
        return 0.0
    mask = np.zeros(mono.size, dtype=bool)
    speech_bits: list[np.ndarray] = []
    for start, end in segments:
        a = max(0, int(start * sample_rate))
        b = min(mono.size, int(end * sample_rate))
        if b > a:
            speech_bits.append(mono[a:b])
            mask[a:b] = True
    noise = mono[~mask]
    if not speech_bits or noise.size < sample_rate // 20:
        return 0.0
    speech = np.concatenate(speech_bits)
    speech_rms = float(np.sqrt(np.mean(np.square(speech)))) + 1e-9
    noise_rms = float(np.sqrt(np.mean(np.square(noise)))) + 1e-9
    return round(20.0 * float(np.log10(speech_rms / noise_rms)), 2)


def noise_floor_rms(samples: np.ndarray, segments: list[tuple[float, float]], sample_rate: int = SAMPLE_RATE) -> float:
    mono = mono_mix(samples)
    if mono.size == 0:
        return 0.0
    mask = np.zeros(mono.size, dtype=bool)
    for start, end in segments:
        a = max(0, int(start * sample_rate))
        b = min(mono.size, int(end * sample_rate))
        if b > a:
            mask[a:b] = True
    noise = mono[~mask]
    if noise.size < sample_rate // 20:
        rms = frame_rms(mono, sample_rate)
        if rms.size == 0:
            return 0.0
        return float(np.percentile(rms, 15))
    return float(np.sqrt(np.mean(np.square(noise))))


def snr_vs_floor(speech: np.ndarray, noise_rms: float) -> float:
    mono = mono_mix(speech)
    if mono.size == 0:
        return 0.0
    speech_rms = float(np.sqrt(np.mean(np.square(mono)))) + 1e-9
    floor = max(float(noise_rms), 1e-6)
    return round(20.0 * float(np.log10(speech_rms / floor)), 2)


def clip_snr_db(
    samples: np.ndarray,
    start: float,
    end: float,
    sample_rate: int = SAMPLE_RATE,
    pad: float = 0.18,
) -> float:
    mono = mono_mix(samples)
    if mono.size == 0 or end <= start:
        return 0.0
    a = max(0, int(start * sample_rate))
    b = min(mono.size, int(end * sample_rate))
    speech = mono[a:b]
    if speech.size < sample_rate // 20:
        return 0.0
    noise_parts: list[np.ndarray] = []
    left_a = max(0, int((start - pad) * sample_rate))
    if a > left_a:
        noise_parts.append(mono[left_a:a])
    right_b = min(mono.size, int((end + pad) * sample_rate))
    if right_b > b:
        noise_parts.append(mono[b:right_b])
    if not noise_parts:
        # Clip sát mép file: lấy 15% khung yên nhất trong clip làm nền.
        rms = frame_rms(speech, sample_rate)
        if rms.size == 0:
            return 0.0
        floor = float(np.percentile(rms, 15)) + 1e-9
        speech_rms = float(np.sqrt(np.mean(np.square(speech)))) + 1e-9
        return round(20.0 * float(np.log10(speech_rms / floor)), 2)
    noise = np.concatenate(noise_parts)
    speech_rms = float(np.sqrt(np.mean(np.square(speech)))) + 1e-9
    noise_rms = float(np.sqrt(np.mean(np.square(noise)))) + 1e-9
    return round(20.0 * float(np.log10(speech_rms / noise_rms)), 2)


def _parabolic_lag(corr: np.ndarray, lag: int) -> float:
    if lag <= 0 or lag >= corr.size - 1:
        return float(lag)
    left, center, right = float(corr[lag - 1]), float(corr[lag]), float(corr[lag + 1])
    denom = left - 2 * center + right
    if abs(denom) < 1e-12:
        return float(lag)
    return float(lag) + 0.5 * (left - right) / denom


def pitch_track(samples: np.ndarray, sample_rate: int = SAMPLE_RATE) -> list[float]:
    mono = mono_mix(samples)
    if mono.size < sample_rate // 5:
        return []
    frame = int(0.04 * sample_rate)
    hop = int(0.02 * sample_rate)
    min_lag = max(2, int(sample_rate / 400))
    max_lag = min(frame - 2, int(sample_rate / 70))
    pitches: list[float] = []
    for start in range(0, max(1, mono.size - frame), hop):
        window = mono[start : start + frame]
        if window.size < frame:
            break
        if float(np.sqrt(np.mean(np.square(window)))) < 0.02:
            continue
        window = window - float(np.mean(window))
        corr = np.correlate(window, window, mode="full")[frame - 1 :]
        if corr[0] <= 1e-9:
            continue
        region = corr[min_lag:max_lag]
        if region.size == 0:
            continue
        lag = int(np.argmax(region)) + min_lag
        if corr[lag] / corr[0] < 0.32:
            continue
        refined = _parabolic_lag(corr, lag)
        if refined <= 1:
            continue
        hz = sample_rate / refined
        if pitches:
            prev = pitches[-1]
            if hz > prev * 1.8:
                hz /= 2.0
            elif hz < prev * 0.55:
                hz *= 2.0
        if 70 <= hz <= 400:
            pitches.append(float(hz))
    return pitches


def pitch_stats(samples: np.ndarray, sample_rate: int = SAMPLE_RATE) -> dict[str, float]:
    track = pitch_track(samples, sample_rate)
    hop = 0.02
    frames = max(1, int((mono_mix(samples).size / sample_rate) / hop))
    if not track:
        return {
            "pitchHz": 0.0,
            "pitchStdHz": 0.0,
            "voicedRatio": 0.0,
            "jitter": 0.0,
        }
    arr = np.array(track, dtype=np.float64)
    periods = 1.0 / arr
    jitter = 0.0
    if periods.size > 1:
        jitter = float(np.mean(np.abs(np.diff(periods))) / (np.mean(periods) + 1e-9))
    return {
        "pitchHz": round(float(np.median(arr)), 1),
        "pitchStdHz": round(float(np.std(arr)), 2),
        "voicedRatio": round(min(1.0, len(track) / frames), 3),
        "jitter": round(jitter, 4),
    }


def shimmer(samples: np.ndarray, sample_rate: int = SAMPLE_RATE) -> float:
    mono = mono_mix(samples)
    rms = frame_rms(mono, sample_rate, 30, 15)
    voiced = rms[rms >= 0.02]
    if voiced.size < 3:
        return 0.0
    return round(float(np.mean(np.abs(np.diff(voiced))) / (np.mean(voiced) + 1e-9)), 4)


def spectral_stats(samples: np.ndarray, sample_rate: int = SAMPLE_RATE) -> dict[str, float]:
    mono = mono_mix(samples)
    if mono.size < 512:
        return {"spectralCentroidHz": 0.0, "spectralBandwidthHz": 0.0, "spectralRolloffHz": 0.0}
    frame = 512
    hop = 256
    centroids: list[float] = []
    bandwidths: list[float] = []
    rolloffs: list[float] = []
    window = np.hanning(frame)
    freqs = np.fft.rfftfreq(frame, 1.0 / sample_rate)
    for start in range(0, mono.size - frame, hop):
        chunk = mono[start : start + frame] * window
        if float(np.sqrt(np.mean(np.square(chunk)))) < 0.015:
            continue
        mag = np.abs(np.fft.rfft(chunk))
        total = float(np.sum(mag)) + 1e-9
        centroid = float(np.sum(freqs * mag) / total)
        bandwidth = float(np.sqrt(np.sum(((freqs - centroid) ** 2) * mag) / total))
        cumsum = np.cumsum(mag)
        idx = int(np.searchsorted(cumsum, 0.85 * cumsum[-1]))
        rolloff = float(freqs[min(idx, freqs.size - 1)])
        centroids.append(centroid)
        bandwidths.append(bandwidth)
        rolloffs.append(rolloff)
    if not centroids:
        return {"spectralCentroidHz": 0.0, "spectralBandwidthHz": 0.0, "spectralRolloffHz": 0.0}
    return {
        "spectralCentroidHz": round(float(np.median(centroids)), 1),
        "spectralBandwidthHz": round(float(np.median(bandwidths)), 1),
        "spectralRolloffHz": round(float(np.median(rolloffs)), 1),
    }


def stereo_profile(path: Path, sample_rate: int = SAMPLE_RATE) -> dict[str, Any]:
    channels = probe_channels(path)
    profile: dict[str, Any] = {
        "channels": channels,
        "stereo": channels >= 2,
        "leftRms": 0.0,
        "rightRms": 0.0,
        "channelSeparationDb": 0.0,
        "dominantChannel": "",
        "overlapSec": 0.0,
        "leftSpeechSec": 0.0,
        "rightSpeechSec": 0.0,
    }
    if channels < 2:
        return profile
    stereo = decode_pcm(path, sample_rate=sample_rate, channels=2)
    if stereo.ndim != 2 or stereo.shape[0] == 0:
        return profile
    left = stereo[:, 0]
    right = stereo[:, 1]
    left_rms = float(np.sqrt(np.mean(np.square(left)))) + 1e-9
    right_rms = float(np.sqrt(np.mean(np.square(right)))) + 1e-9
    left_vad = energy_vad(left, sample_rate)
    right_vad = energy_vad(right, sample_rate)
    left_speech = sum(end - start for start, end in left_vad)
    right_speech = sum(end - start for start, end in right_vad)
    overlap = 0.0
    for ls, le in left_vad:
        for rs, re in right_vad:
            overlap += max(0.0, min(le, re) - max(ls, rs))
    sep = 20.0 * float(np.log10(max(left_rms, right_rms) / min(left_rms, right_rms)))
    profile.update(
        {
            "leftRms": round(left_rms, 5),
            "rightRms": round(right_rms, 5),
            "channelSeparationDb": round(sep, 2),
            "dominantChannel": "left" if left_rms >= right_rms else "right",
            "overlapSec": round(overlap, 3),
            "leftSpeechSec": round(left_speech, 3),
            "rightSpeechSec": round(right_speech, 3),
        }
    )
    return profile


def clip_quality(metrics: dict[str, Any], duration: float, text: str) -> int:
    score = 0
    if 0.55 <= duration <= 8.5:
        score += 20
    elif 0.4 <= duration <= 12:
        score += 10
    snr = float(metrics.get("snrDb") or 0)
    if snr >= 12:
        score += 25
    elif snr >= 6:
        score += 15
    elif snr >= 3:
        score += 6
    if float(metrics.get("clippingRatio") or 0) <= 0.005:
        score += 15
    elif float(metrics.get("clippingRatio") or 0) <= 0.02:
        score += 6
    if float(metrics.get("pitchHz") or 0) >= 70:
        score += 15
    rms = float(metrics.get("rms") or 0)
    if 0.03 <= rms <= 0.35:
        score += 10
    if len((text or "").strip()) >= 8:
        score += 10
    if float(metrics.get("voicedRatio") or 0) >= 0.35:
        score += 5
    return min(100, score)


def transcribe_local(path: Path, *, model_name: str = "small", use_gpu: bool = True) -> dict[str, Any] | None:
    """STT local nếu máy đã cài faster-whisper hoặc openai-whisper. Không tải model trong hàm này nếu import thất bại."""
    try:
        from faster_whisper import WhisperModel  # type: ignore
    except Exception:
        WhisperModel = None  # type: ignore
    if WhisperModel is not None:
        device = "cuda" if use_gpu else "cpu"
        compute = "float16" if device == "cuda" else "int8"
        try:
            model = WhisperModel(model_name, device=device, compute_type=compute)
        except Exception:
            model = WhisperModel(model_name, device="cpu", compute_type="int8")
        segments, info = model.transcribe(str(path), language="vi", vad_filter=True, word_timestamps=True)
        lines: list[str] = []
        timed: list[str] = ["WEBVTT", ""]
        conf: list[float] = []
        words: list[dict[str, Any]] = []
        for segment in segments:
            text = (segment.text or "").strip()
            if not text:
                continue
            lines.append(text)
            start = _vtt_stamp(float(segment.start or 0))
            end = _vtt_stamp(float(segment.end or 0))
            timed.append(f"{start} --> {end}")
            timed.append(text)
            timed.append("")
            if getattr(segment, "avg_logprob", None) is not None:
                conf.append(float(segment.avg_logprob))
            for word in getattr(segment, "words", None) or []:
                token = str(getattr(word, "word", "") or "").strip()
                if not token:
                    continue
                prob = float(getattr(word, "probability", 0) or 0)
                words.append(
                    {
                        "word": token,
                        "start": float(getattr(word, "start", 0) or 0),
                        "end": float(getattr(word, "end", 0) or 0),
                        "confidence": round(prob, 3),
                    }
                )
        if not lines:
            return None
        confidence = 0.0
        if conf:
            confidence = max(0.0, min(1.0, 1.0 + (sum(conf) / len(conf))))
        return {
            "engine": "faster-whisper",
            "language": getattr(info, "language", "vi"),
            "text": "\n".join(lines),
            "vtt": "\n".join(timed),
            "confidence": round(confidence, 3),
            "words": words,
        }
    try:
        import whisper  # type: ignore
    except Exception:
        return None
    model = whisper.load_model(model_name)
    result = model.transcribe(str(path), language="vi")
    text = str(result.get("text") or "").strip()
    if not text:
        return None
    return {"engine": "whisper", "language": "vi", "text": text, "vtt": "", "confidence": 0.0}


def _vtt_stamp(seconds: float) -> str:
    total_ms = max(0, int(round(seconds * 1000)))
    hours, rem = divmod(total_ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}.{ms:03d}"
