"""Phân tích sâu ghi âm trên PC, cắt giọng nhân viên, lưu kho dùng khi gọi lại."""

from __future__ import annotations

import hashlib
import json
import os
import time
import shutil
import subprocess
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import httpx
import numpy as np

from control_plane.call_close import AUDIO_SUFFIXES, TEXT_SUFFIXES, fold, redact_phones
from control_plane.call_learn import (
    _DISCOUNT,
    align_turns,
    analyze_turns,
    cut_clip,
    extract_lessons,
    lesson_status,
    new_clip_name,
    probe_duration,
    speech_segments,
    transcript_quality,
    voice_rate,
)
from control_plane.pc_audio_metrics import (
    clip_quality,
    clip_snr_db,
    decode_pcm as decode_pcm_channels,
    energy_vad,
    noise_floor_rms,
    snr_vs_floor,
    estimate_snr_db,
    merge_segments,
    mono_mix,
    pcm_metrics,
    pitch_stats,
    shimmer,
    spectral_stats,
    stereo_profile,
    transcribe_local,
)
from control_plane.pc_call_intel import score_call
from control_plane.pc_report import write_html_report
from control_plane.pc_voice_clone import clone_profile
from control_plane.voice_bank import agent_id_from_meta, normalize_clip, write_voice_bank
from control_plane.voice_clean import clean_audio
from control_plane.voice_diarize import assign_roles_from_diarization, diarize_file
from control_plane.voice_stt import transcribe_file
from control_plane.voice_upgrade import enrich_report, persist_upgrade_index
from control_plane.call_store import (
    add_lesson,
    add_recording,
    add_voice_clip,
    init_db,
    label_recording,
    list_lessons,
    list_recordings,
    list_voice_clips,
    replace_analysis,
    save_transcript,
)
from control_plane.customers import clean_phone, collapse
from control_plane.pc_research import (
    ingest_payload,
    mechanism_catalog,
    persist_enrollments_from_reports,
    pre_render_from_lab,
)

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = ROOT / "pc-call-lab.json"
EXAMPLE_CONFIG = ROOT / "pc-call-lab.example.json"


def load_config(path: Path | None = None) -> dict[str, Any]:
    target = path or DEFAULT_CONFIG
    if not target.is_file() and EXAMPLE_CONFIG.is_file():
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(EXAMPLE_CONFIG, target)
    data: dict[str, Any] = {}
    if target.is_file():
        data = json.loads(target.read_text(encoding="utf-8"))
    example = {}
    if EXAMPLE_CONFIG.is_file():
        example = json.loads(EXAMPLE_CONFIG.read_text(encoding="utf-8"))
    merged = dict(example)
    merged.update(data)
    return merged


def probe_pc() -> dict[str, Any]:
    cpu = os.cpu_count() or 1
    ram_gb = _ram_gb()
    gpu_name = ""
    gpu_mem = 0
    smi = shutil.which("nvidia-smi")
    if smi:
        done = subprocess.run(
            [smi, "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=8,
            check=False,
        )
        line = (done.stdout or "").strip().splitlines()
        if line:
            parts = [item.strip() for item in line[0].split(",")]
            gpu_name = parts[0] if parts else ""
            try:
                gpu_mem = int(float(parts[1])) if len(parts) > 1 else 0
            except ValueError:
                gpu_mem = 0
    workers = max(1, int(cpu * 0.7))
    if ram_gb and ram_gb < 8:
        workers = min(workers, 2)
    return {
        "cpuCount": cpu,
        "ramGb": ram_gb,
        "gpuName": gpu_name,
        "gpuMemMb": gpu_mem,
        "ffmpeg": bool(ffmpeg_executable()),
        "ffprobe": bool(ffprobe_executable()),
        "workers": workers,
        "hostname": _hostname(),
    }


def _hostname() -> str:
    name = os.environ.get("COMPUTERNAME") or os.environ.get("HOSTNAME") or ""
    if name:
        return name
    uname = getattr(os, "uname", None)
    if callable(uname):
        try:
            return str(uname().nodename or "")
        except OSError:
            return ""
    return ""


def _bundled_tool(name: str) -> str:
    exe = f"{name}.exe" if os.name == "nt" else name
    path = ROOT / "runtime" / "ffmpeg" / "bin" / exe
    return str(path) if path.is_file() else ""


def ffmpeg_executable() -> str:
    return shutil.which("ffmpeg") or _bundled_tool("ffmpeg")


def ffprobe_executable() -> str:
    return shutil.which("ffprobe") or _bundled_tool("ffprobe")


def ensure_ffmpeg_on_path() -> str:
    found = ffmpeg_executable()
    if not found:
        return ""
    folder = str(Path(found).resolve().parent)
    current = os.environ.get("PATH") or ""
    parts = current.split(os.pathsep) if current else []
    if folder not in parts:
        os.environ["PATH"] = folder + (os.pathsep + current if current else "")
    return found


def _ram_gb() -> float:
    meminfo = Path("/proc/meminfo")
    if meminfo.is_file():
        for line in meminfo.read_text(encoding="utf-8").splitlines():
            if line.startswith("MemTotal:"):
                kb = float(line.split()[1])
                return round(kb / 1024 / 1024, 1)
    if os.name == "nt":
        try:
            import ctypes

            class MemoryStatus(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            status = MemoryStatus()
            status.dwLength = ctypes.sizeof(MemoryStatus)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))
            return round(status.ullTotalPhys / (1024**3), 1)
        except Exception:
            return 0.0
    return 0.0


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def probe_media(path: Path) -> dict[str, Any]:
    info = {
        "durationSec": probe_duration(path),
        "sampleRate": 0,
        "channels": 0,
        "codec": "",
        "bitrate": 0,
    }
    ffprobe = ffprobe_executable()
    if not ffprobe or not path.is_file():
        return info
    done = subprocess.run(
        [
            ffprobe,
            "-v",
            "error",
            "-select_streams",
            "a:0",
            "-show_entries",
            "stream=codec_name,sample_rate,channels,bit_rate:format=duration,bit_rate",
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
    except json.JSONDecodeError:
        return info
    stream = (payload.get("streams") or [{}])[0]
    fmt = payload.get("format") or {}
    info["codec"] = str(stream.get("codec_name") or "")
    try:
        info["sampleRate"] = int(stream.get("sample_rate") or 0)
    except (TypeError, ValueError):
        info["sampleRate"] = 0
    try:
        info["channels"] = int(stream.get("channels") or 0)
    except (TypeError, ValueError):
        info["channels"] = 0
    bitrate = stream.get("bit_rate") or fmt.get("bit_rate") or 0
    try:
        info["bitrate"] = int(bitrate)
    except (TypeError, ValueError):
        info["bitrate"] = 0
    if not info["durationSec"]:
        try:
            info["durationSec"] = max(0.0, float(fmt.get("duration") or 0))
        except (TypeError, ValueError):
            pass
    return info


def volume_stats(path: Path) -> dict[str, float]:
    stats = {"meanVolumeDb": 0.0, "maxVolumeDb": 0.0}
    ffmpeg = ffmpeg_executable()
    if not ffmpeg or not path.is_file():
        return stats
    done = subprocess.run(
        [ffmpeg, "-i", str(path), "-af", "volumedetect", "-f", "null", "-"],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    log = done.stderr or ""
    for line in log.splitlines():
        if "mean_volume:" in line:
            stats["meanVolumeDb"] = _db_value(line)
        if "max_volume:" in line:
            stats["maxVolumeDb"] = _db_value(line)
    return stats


def _db_value(line: str) -> float:
    try:
        token = line.split(":")[-1].strip().split()[0]
        return float(token)
    except (IndexError, ValueError):
        return 0.0


def decode_pcm(path: Path, sample_rate: int = 16000) -> np.ndarray:
    return mono_mix(decode_pcm_channels(path, sample_rate=sample_rate, channels=1))


def estimate_pitch_hz(samples: np.ndarray, sample_rate: int = 16000) -> float:
    return float(pitch_stats(samples, sample_rate).get("pitchHz") or 0)


def silence_metrics(path: Path, duration: float, segments: list[tuple[float, float]]) -> dict[str, float]:
    speech_total = sum(max(0.0, end - start) for start, end in segments)
    silence_total = max(0.0, duration - speech_total) if duration else 0.0
    leading = segments[0][0] if segments else duration
    trailing = max(0.0, duration - segments[-1][1]) if segments and duration else 0.0
    longest = 0.0
    cursor = 0.0
    gaps = 0
    for start, end in segments:
        gap = max(0.0, start - cursor)
        if gap >= 0.35:
            gaps += 1
            longest = max(longest, gap)
        cursor = max(cursor, end)
    if duration and duration - cursor >= 0.35:
        gaps += 1
        longest = max(longest, duration - cursor)
    return {
        "silenceCount": gaps,
        "silenceTotalSec": round(silence_total, 3),
        "silenceRatio": round(silence_total / duration, 3) if duration else 0.0,
        "longestSilenceSec": round(longest, 3),
        "speechSegmentCount": len(segments),
        "speechTotalSec": round(speech_total, 3),
        "speechRatio": round(speech_total / duration, 3) if duration else 0.0,
        "leadingSilenceSec": round(max(0.0, leading), 3),
        "trailingSilenceSec": round(trailing, 3),
        "firstSpeechAt": round(segments[0][0], 3) if segments else 0.0,
        "lastSpeechAt": round(segments[-1][1], 3) if segments else 0.0,
    }


def conversation_metrics(turns: list[dict[str, Any]]) -> dict[str, Any]:
    agent_durs: list[float] = []
    customer_durs: list[float] = []
    questions = 0
    waits: list[float] = []
    for index, turn in enumerate(turns):
        start = turn.get("start")
        end = turn.get("end")
        dur = 0.0
        if start is not None and end is not None:
            dur = max(0.0, float(end) - float(start))
        role = turn.get("role")
        text = collapse(turn.get("text"))
        if role == "agent":
            agent_durs.append(dur)
            folded = fold(text)
            if "?" in text or " khong a" in f" {folded}" or folded.endswith(" khong") or " duoc khong" in folded:
                questions += 1
                nxt = turns[index + 1] if index + 1 < len(turns) else None
                if nxt and end is not None and nxt.get("start") is not None:
                    waits.append(max(0.0, float(nxt["start"]) - float(end)))
        elif role == "customer":
            customer_durs.append(dur)
    agent_total = sum(agent_durs)
    customer_total = sum(customer_durs)
    spoken = agent_total + customer_total
    return {
        "turnCount": len(turns),
        "agentTurns": sum(1 for turn in turns if turn.get("role") == "agent"),
        "customerTurns": sum(1 for turn in turns if turn.get("role") == "customer"),
        "talkRatioAgent": round(agent_total / spoken, 3) if spoken else 0.0,
        "talkRatioCustomer": round(customer_total / spoken, 3) if spoken else 0.0,
        "avgAgentTurnSec": round(sum(agent_durs) / len(agent_durs), 3) if agent_durs else 0.0,
        "avgCustomerTurnSec": round(sum(customer_durs) / len(customer_durs), 3) if customer_durs else 0.0,
        "longestAgentMonologueSec": round(max(agent_durs), 3) if agent_durs else 0.0,
        "longestCustomerMonologueSec": round(max(customer_durs), 3) if customer_durs else 0.0,
        "questionCountAgent": questions,
        "waitAfterQuestionSec": round(sum(waits) / len(waits), 3) if waits else 0.0,
    }


def sidecar_transcript(audio_path: Path) -> str:
    for suffix in TEXT_SUFFIXES:
        candidate = audio_path.with_suffix(suffix)
        if candidate.is_file():
            return candidate.read_text(encoding="utf-8", errors="replace")
    return ""


def sidecar_meta(audio_path: Path) -> dict[str, str]:
    meta_path = audio_path.with_suffix(".json")
    if not meta_path.is_file():
        return {}
    try:
        data = json.loads(meta_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}
    if not isinstance(data, dict):
        return {}
    return {
        "phone": str(data.get("phone") or data.get("destination") or ""),
        "outcome": str(data.get("outcome") or ""),
        "transcript": str(data.get("transcript") or ""),
        "agentId": str(data.get("agentId") or data.get("account") or data.get("cnam") or ""),
    }


def discount_leak(turns: list[dict[str, Any]]) -> bool:
    for turn in turns:
        if turn.get("role") != "agent":
            continue
        folded = fold(turn.get("text"))
        if any(marker in folded for marker in _DISCOUNT):
            return True
    return False


def clip_keep(metrics: dict[str, Any], duration: float, cfg: dict[str, Any], text: str = "") -> bool:
    if duration < float(cfg.get("minClipSec") or 0.45):
        return False
    if duration > float(cfg.get("maxClipSec") or 12.0):
        return False
    if float(metrics.get("clippingRatio") or 0) > 0.02:
        return False
    snr = float(metrics.get("snrDb") or 0)
    min_snr = float(cfg.get("minClipSnrDb") or 0)
    if min_snr and snr < min_snr:
        return False
    quality = int(metrics.get("quality") or clip_quality(metrics, duration, text))
    min_quality = int(cfg.get("minClipQuality") or 0)
    if min_quality and quality < min_quality:
        return False
    return True


def analyze_one(
    audio_path: Path,
    *,
    recording_id: str,
    transcript: str,
    outcome: str,
    voice_dir: Path,
    cfg: dict[str, Any],
    agent_id: str = "",
) -> dict[str, Any]:
    work_path = audio_path
    cleaned = voice_dir.parent / f"clean-{audio_path.stem}-{uuid.uuid4().hex[:8]}.wav"
    if cfg.get("cleanAudio", True) and clean_audio(audio_path, cleaned):
        work_path = cleaned
    media = probe_media(audio_path)
    duration = float(media.get("durationSec") or 0)
    samples = decode_pcm(audio_path)
    vad = energy_vad(decode_pcm(work_path))
    ffmpeg_segments = speech_segments(audio_path)
    segments = merge_segments(ffmpeg_segments, vad) or ffmpeg_segments or vad
    pcm = pcm_metrics(samples)
    volume = volume_stats(audio_path)
    snr = estimate_snr_db(samples, segments)
    silence = silence_metrics(audio_path, duration, segments)
    stereo = stereo_profile(audio_path)
    spectrum = spectral_stats(samples)
    pitch = pitch_stats(samples)
    stt_info: dict[str, Any] | None = None
    stt_mode = str(cfg.get("stt") or "off")
    if not transcript.strip() and stt_mode in {"auto", "on"}:
        stt_info = transcribe_file(
            work_path,
            model_name=str(cfg.get("sttModel") or "small"),
            use_gpu=bool(cfg.get("useGpu", True)),
            lexicon=cfg.get("lexicon") if isinstance(cfg.get("lexicon"), dict) else None,
        )
        if stt_info:
            transcript = str(stt_info.get("vtt") or stt_info.get("text") or "")
    turns = analyze_turns(transcript)
    turns, aligned = align_turns(turns, segments)
    diarization = diarize_file(work_path, prefer_pyannote=bool(cfg.get("diarize", True)))
    if any(turn.get("roleGuessed") for turn in turns) or not transcript.strip():
        turns = assign_roles_from_diarization(turns, diarization)
    quality = transcript_quality(turns, has_audio=True, aligned=aligned, outcome=outcome)
    status = lesson_status(quality, turns)
    if not transcript.strip():
        quality["notes"] = list(quality.get("notes") or []) + [
            "Cần lời thoại để học câu. Đặt file .txt/.vtt cùng tên, dán transcript, hoặc cài faster-whisper."
        ]
        status = "needs_review"
    convo = conversation_metrics(turns)
    lessons = extract_lessons(turns, outcome=outcome, recording_id=recording_id)
    for lesson in lessons:
        lesson["quality"] = quality["score"]
        lesson["status"] = status if lesson.get("agentText") else status
    clips: list[dict[str, Any]] = []
    rejected = 0
    noise_rms = noise_floor_rms(samples, segments)
    if aligned:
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
            clip_samples = decode_pcm(dest)
            clip_pcm = pcm_metrics(clip_samples)
            clip_dur = max(0.0, float(end) - float(start))
            clip_pitch = pitch_stats(clip_samples)
            neighbor_snr = clip_snr_db(samples, float(start), float(end))
            floor_snr = snr_vs_floor(clip_samples, noise_rms)
            clip_snr = max(neighbor_snr, floor_snr)
            text = redact_phones(collapse(turn.get("text")))
            metrics = {
                **clip_pcm,
                "snrDb": clip_snr,
                "pitchHz": clip_pitch.get("pitchHz") or 0,
                "voicedRatio": clip_pitch.get("voicedRatio") or 0,
                "jitter": clip_pitch.get("jitter") or 0,
                "shimmer": shimmer(clip_samples),
            }
            metrics["quality"] = clip_quality(metrics, clip_dur, text)
            if not clip_keep(metrics, clip_dur, cfg, text):
                rejected += 1
                dest.unlink(missing_ok=True)
                continue
            polished = dest.with_name(dest.stem + "-norm.wav")
            if normalize_clip(dest, polished):
                dest.unlink(missing_ok=True)
                polished.replace(dest)
            clips.append(
                {
                    "recordingId": recording_id,
                    "role": "agent",
                    "text": text,
                    "storedName": stored,
                    "start": float(start),
                    "end": float(end),
                    "duration": clip_dur,
                    "outcome": outcome,
                    "pitchHz": metrics["pitchHz"],
                    "rms": clip_pcm["rms"],
                    "snrDb": clip_snr,
                    "quality": metrics["quality"],
                    "jitter": metrics["jitter"],
                    "shimmer": metrics["shimmer"],
                    "agentId": agent_id or "nv-chung",
                    "phase": str(turn.get("phase") or ""),
                }
            )
    pitches = [float(clip["pitchHz"]) for clip in clips if clip.get("pitchHz")]
    profile = {
        "clipCount": len(clips),
        "rejectedClips": rejected,
        "speakingRateCharsPerSec": 0.0,
        "voiceRate": voice_rate(clips),
        "medianPitchHz": round(sorted(pitches)[len(pitches) // 2], 1) if pitches else 0.0,
        "medianRms": 0.0,
    }
    rates = []
    rms_values = []
    for clip in clips:
        chars = len(collapse(clip.get("text")))
        dur = float(clip.get("duration") or 0)
        if dur >= 0.4 and chars >= 8:
            rates.append(chars / dur)
        rms_values.append(float(clip.get("rms") or 0))
    if rates:
        rates.sort()
        profile["speakingRateCharsPerSec"] = round(rates[len(rates) // 2], 2)
    if rms_values:
        rms_values.sort()
        profile["medianRms"] = round(rms_values[len(rms_values) // 2], 5)
    profile["pitchStdHz"] = pitch.get("pitchStdHz") or 0
    profile["voicedRatio"] = pitch.get("voicedRatio") or 0
    profile["jitter"] = pitch.get("jitter") or 0
    profile["shimmer"] = shimmer(samples)
    report = {
        "file": {
            "originalName": audio_path.name,
            "byteSize": audio_path.stat().st_size,
            "sha256": file_sha256(audio_path),
            **media,
        },
        "audio": {**volume, **pcm, "snrDb": snr, **spectrum, **pitch},
        "silence": silence,
        "stereo": stereo,
        "conversation": convo,
        "quality": quality,
        "status": status,
        "aligned": aligned,
        "discountLeak": discount_leak(turns),
        "turns": turns,
        "lessons": lessons,
        "clips": clips,
        "voiceProfile": profile,
        "segmentCount": len(segments),
        "vadCount": len(vad),
        "outcome": outcome,
        "hasTranscript": bool(collapse(transcript)),
        "transcript": transcript,
        "stt": stt_info or {"engine": "", "confidence": 0.0},
        "diarization": {
            "engine": diarization.get("engine"),
            "overlapSec": diarization.get("overlapSec"),
            "bargeInCount": diarization.get("bargeInCount"),
            "agentChannel": diarization.get("agentChannel"),
        },
        "agentId": agent_id or "nv-chung",
    }
    report["intel"] = score_call(report)
    report = enrich_report(report, audio_path=audio_path, cfg=cfg, voice_dir=voice_dir)
    report["voiceClone"] = clone_profile(report, audio_path)
    if cleaned.is_file():
        cleaned.unlink(missing_ok=True)
    return report


def backfill_clone_reports(recordings_dir: Path, output_dir: Path, *, limit: int = 40) -> int:
    """Đo thêm chỉ số tái tạo giọng cho báo cáo cũ, không chép lời lại."""
    reports_dir = output_dir / "reports"
    if not reports_dir.is_dir():
        return 0
    files = {path.name: path for path in collect_audio_files(recordings_dir)}
    done = 0
    for path in sorted(reports_dir.glob("*.json")):
        if done >= max(1, limit):
            break
        try:
            report = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            continue
        if not isinstance(report, dict):
            continue
        current = report.get("voiceClone") if isinstance(report.get("voiceClone"), dict) else {}
        if current.get("measured"):
            continue
        name = str((report.get("file") or {}).get("originalName") or "")
        audio = files.get(name)
        if audio is None:
            continue
        report["voiceClone"] = clone_profile(report, audio)
        path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        done += 1
    return done


def collect_audio_files(folder: Path) -> list[Path]:
    if not folder.is_dir():
        return []
    files = [
        path
        for path in sorted(folder.rglob("*"))
        if path.is_file() and path.suffix.lower() in AUDIO_SUFFIXES
    ]
    return files


def _copy_audio(src: Path, dest_dir: Path) -> str:
    dest_dir.mkdir(parents=True, exist_ok=True)
    stored = f"{uuid.uuid4().hex}{src.suffix.lower()}"
    shutil.copy2(src, dest_dir / stored)
    return stored


def persist_report(
    *,
    db_path: Path,
    audio_dir: Path,
    reports_dir: Path,
    audio_path: Path,
    report: dict[str, Any],
    phone: str,
    purpose: str,
    transcript: str,
) -> dict[str, Any]:
    stored = _copy_audio(audio_path, audio_dir)
    recording = add_recording(
        db_path,
        original_name=audio_path.name,
        stored_name=stored,
        byte_size=int(report["file"]["byteSize"]),
        transcript=transcript,
        phone=phone,
        purpose=purpose,
        sha256=str((report.get("file") or {}).get("sha256") or ""),
    )
    recording_id = str(recording.get("id") or "")
    transcript = str(report.get("transcript") or transcript or "")
    if transcript:
        save_transcript(db_path, recording_id, transcript)
    outcome = str(report.get("outcome") or "")
    if outcome:
        label_recording(db_path, recording_id, outcome)
    replace_analysis(
        db_path,
        recording_id,
        quality=int((report.get("quality") or {}).get("score") or 0),
        status=str(report.get("status") or "needs_review"),
        outcome=outcome,
        aligned=bool(report.get("aligned")),
        notes=list((report.get("quality") or {}).get("notes") or []),
        turns=list(report.get("turns") or []),
    )
    saved_lessons = []
    for lesson in report.get("lessons") or []:
        item = dict(lesson)
        item["recordingId"] = recording_id
        saved_lessons.append(add_lesson(db_path, item))
    saved_clips = []
    for clip in report.get("clips") or []:
        item = dict(clip)
        item["recordingId"] = recording_id
        saved = add_voice_clip(db_path, item)
        for key in ("pitchHz", "rms", "snrDb", "quality", "jitter", "shimmer"):
            if key in clip:
                saved[key] = clip[key]
        saved_clips.append(saved)
    report = dict(report)
    report["recordingId"] = recording_id
    report["lessons"] = saved_lessons
    report["clips"] = saved_clips
    reports_dir.mkdir(parents=True, exist_ok=True)
    (reports_dir / f"{recording_id}.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return report


def load_saved_reports(output_dir: Path) -> list[dict[str, Any]]:
    folder = output_dir / "reports"
    if not folder.is_dir():
        return []
    items: list[dict[str, Any]] = []
    for path in sorted(folder.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict):
            items.append(data)
    return items


def write_indexes(output_dir: Path, db_path: Path, reports: list[dict[str, Any]], pc: dict[str, Any]) -> dict[str, Any]:
    saved = load_saved_reports(output_dir) or reports
    clips = list_voice_clips(db_path, limit=20000)
    lessons = [
        item
        for item in list_lessons(db_path, limit=20000)
        if item.get("agentText") and item.get("status") in {"ready", "approved", "needs_review"}
    ]
    pitches = [float(item.get("pitchHz") or 0) for report in saved for item in (report.get("clips") or []) if item.get("pitchHz")]
    scores = [int((report.get("quality") or {}).get("score") or 0) for report in saved]
    call_scores = [int((report.get("intel") or {}).get("score") or 0) for report in saved]
    ranked = sorted(
        [clip for report in saved for clip in (report.get("clips") or [])],
        key=lambda item: int(item.get("quality") or 0),
        reverse=True,
    )
    voice_index = {
        "rate": voice_rate(clips),
        "clipCount": len(clips),
        "medianPitchHz": round(sorted(pitches)[len(pitches) // 2], 1) if pitches else 0.0,
        "clips": clips,
        "bestClips": ranked[:40],
    }
    summary = {
        "recordings": len(saved),
        "newRecordings": len(reports),
        "avgQuality": round(sum(scores) / len(scores), 1) if scores else 0.0,
        "avgCallScore": round(sum(call_scores) / len(call_scores), 1) if call_scores else 0.0,
        "ready": sum(1 for report in saved if report.get("status") == "ready"),
        "needsReview": sum(1 for report in saved if report.get("status") != "ready"),
        "clipsKept": sum(len(report.get("clips") or []) for report in saved),
        "clipsRejected": sum(int((report.get("voiceProfile") or {}).get("rejectedClips") or 0) for report in saved),
        "discountLeaks": sum(1 for report in saved if report.get("discountLeak")),
        "voiceRate": voice_index["rate"],
        "medianPitchHz": voice_index["medianPitchHz"],
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "voice-index.json").write_text(json.dumps(voice_index, ensure_ascii=False, indent=2), encoding="utf-8")
    (output_dir / "lessons-index.json").write_text(json.dumps(lessons, ensure_ascii=False, indent=2), encoding="utf-8")
    (output_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    (output_dir / "pc-profile.json").write_text(json.dumps(pc, ensure_ascii=False, indent=2), encoding="utf-8")
    write_html_report(output_dir, summary, saved)
    write_voice_bank(output_dir / "voice-bank.json", ranked or clips)
    return summary


def load_state(path: Path) -> set[str]:
    if not path.is_file():
        return set()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return set()
    return set(data.get("sha256") or [])


def save_state(path: Path, hashes: set[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"sha256": sorted(hashes)}, ensure_ascii=False, indent=2), encoding="utf-8")


def run_lab(
    cfg: dict[str, Any],
    *,
    recordings_dir: Path,
    output_dir: Path,
    on_progress: Any = None,
    batch_limit: int = 0,
) -> dict[str, Any]:
    pc = probe_pc()
    if not pc["ffmpeg"] or not pc["ffprobe"]:
        raise RuntimeError("Cần cài ffmpeg và ffprobe rồi chạy lại.")
    workers = int(cfg.get("workers") or 0) or int(pc["workers"])
    pc["workers"] = workers
    output_dir.mkdir(parents=True, exist_ok=True)
    audio_dir = output_dir / "call-audio"
    voice_dir = audio_dir / "voice"
    reports_dir = output_dir / "reports"
    db_path = output_dir / "calls.db"
    voice_dir.mkdir(parents=True, exist_ok=True)
    init_db(db_path)
    state_path = output_dir / "state.json"
    seen = load_state(state_path)
    files = collect_audio_files(recordings_dir)
    limit = int(cfg.get("analyzeLimit") or 0)
    jobs: list[tuple[Path, str, str, str, str]] = []
    skipped = 0
    for path in files:
        try:
            stat = path.stat()
        except OSError:
            continue
        if stat.st_size < 100 or time.time() - stat.st_mtime < 1.0:
            continue
        digest = file_sha256(path)
        if digest in seen:
            skipped += 1
            continue
        meta = sidecar_meta(path)
        transcript = sidecar_transcript(path) or meta.get("transcript") or ""
        jobs.append((path, transcript, meta.get("outcome") or "", meta.get("phone") or "", meta.get("agentId") or agent_id_from_meta(meta, path.name)))
        if batch_limit and len(jobs) >= batch_limit:
            break
        if limit and len(jobs) >= limit:
            break

    reports: list[dict[str, Any]] = []

    def work(item: tuple[Path, str, str, str, str]) -> dict[str, Any]:
        path, transcript, outcome, phone, agent_id = item
        built = analyze_one(
            path,
            recording_id="pending",
            transcript=transcript,
            outcome=outcome,
            voice_dir=voice_dir,
            cfg=cfg,
            agent_id=agent_id,
        )
        built["_phone"] = phone
        built["_transcript"] = transcript
        built["_path"] = str(path)
        return built

    purpose = str(cfg.get("purpose") or "close_order")
    failed = 0

    def _save(built: dict[str, Any]) -> None:
        path = Path(str(built.pop("_path")))
        phone = clean_phone(str(built.pop("_phone") or ""))
        transcript = str(built.pop("_transcript") or "")
        saved = persist_report(
            db_path=db_path,
            audio_dir=audio_dir,
            reports_dir=reports_dir,
            audio_path=path,
            report=built,
            phone=phone,
            purpose=purpose,
            transcript=transcript,
        )
        reports.append(saved)
        seen.add(str((saved.get("file") or {}).get("sha256") or file_sha256(path)))
        save_state(state_path, seen)
        if on_progress:
            on_progress(len(reports), len(jobs), path.name)

    if workers <= 1 or len(jobs) <= 1:
        for item in jobs:
            try:
                _save(work(item))
            except Exception:  # noqa: BLE001
                failed += 1
    else:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(work, item) for item in jobs]
            for future in as_completed(futures):
                try:
                    _save(future.result())
                except Exception:  # noqa: BLE001
                    failed += 1

    summary = write_indexes(output_dir, db_path, reports, pc)
    persist_upgrade_index(output_dir, reports)
    ingest_payload(db_path, {"kind": "mechanisms", "key": "catalog", "payload": mechanism_catalog()}, source="pc")
    saved_all = load_saved_reports(output_dir) or reports
    persist_enrollments_from_reports(output_dir, saved_all)
    rendered = pre_render_from_lab(output_dir, db_path)
    summary["features"] = 100
    summary["skipped"] = skipped
    summary["failed"] = failed
    summary["workers"] = workers
    summary["outputDir"] = str(output_dir)
    summary["renderedLines"] = int(rendered.get("rendered") or 0)
    return summary


def sync_reports_to_hub(output_dir: Path, hub_url: str, token: str) -> dict[str, Any]:
    hub = hub_url.rstrip("/")
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    uploaded = 0
    failed = 0
    research = 0
    renders = 0
    audio_dir = output_dir / "call-audio"
    db_path = output_dir / "calls.db"
    indexes = {
        "summary.json": "summary",
        "voice-bank.json": "voice-bank",
        "voice-index.json": "voice-index",
        "upgrade-index.json": "upgrade-index",
        "features-100.json": "features",
        "pc-profile.json": "pc-profile",
        "enrollments.json": "enrollments",
        "lessons-index.json": "lessons-index",
        "renders-index.json": "renders-index",
    }

    def _post_research(client: httpx.Client, kind: str, key: str, payload: Any, recording_id: str = "", sha256: str = "") -> bool:
        try:
            resp = client.post(
                f"{hub}/v1/calls/pc-research",
                headers=headers,
                json={
                    "kind": kind,
                    "key": key,
                    "recordingId": recording_id,
                    "sha256": sha256,
                    "source": "pc",
                    "payload": payload,
                },
            )
            resp.raise_for_status()
            return True
        except Exception:
            return False

    with httpx.Client(timeout=120.0, follow_redirects=True) as client:
        if _post_research(client, "mechanisms", "catalog", mechanism_catalog()):
            research += 1
        for name, kind in indexes.items():
            path = output_dir / name
            if not path.is_file():
                continue
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                continue
            if _post_research(client, kind, name, payload):
                research += 1
        for recording in list_recordings(db_path, limit=5000):
            stored = str(recording.get("storedName") or "")
            path = audio_dir / stored
            if not path.is_file():
                failed += 1
                continue
            local_id = str(recording.get("id") or "")
            report_path = output_dir / "reports" / f"{local_id}.json"
            report: dict[str, Any] = {}
            if report_path.is_file():
                try:
                    loaded = json.loads(report_path.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict):
                        report = loaded
                except json.JSONDecodeError:
                    report = {}
            digest = str(recording.get("sha256") or (report.get("file") or {}).get("sha256") or "")
            try:
                with path.open("rb") as handle:
                    resp = client.post(
                        f"{hub}/v1/calls/recordings",
                        headers=headers,
                        files={"file": (str(recording.get("originalName") or path.name), handle, "application/octet-stream")},
                        data={
                            "transcript": str(recording.get("transcript") or ""),
                            "phone": str(recording.get("phone") or ""),
                            "purpose": str(recording.get("purpose") or "close_order"),
                            "source": "pc",
                            "skipAnalyze": "1",
                            "sha256": digest,
                        },
                    )
                resp.raise_for_status()
                body = resp.json()
                rid = str(body.get("id") or "")
                outcome = str(recording.get("outcome") or "")
                if rid and (recording.get("transcript") or outcome):
                    client.post(
                        f"{hub}/v1/calls/recordings/{rid}/transcript",
                        headers=headers,
                        json={
                            "transcript": str(recording.get("transcript") or ""),
                            "outcome": outcome,
                            "skipAnalyze": True,
                        },
                    )
                if rid:
                    client.post(f"{hub}/v1/calls/recordings/{rid}/voice-clips/reset", headers=headers)
                    clips = list(report.get("clips") or [])
                    voice_dir = audio_dir / "voice"
                    for clip in clips:
                        clip_path = voice_dir / str(clip.get("storedName") or "")
                        if not clip_path.is_file():
                            continue
                        with clip_path.open("rb") as clip_handle:
                            client.post(
                                f"{hub}/v1/calls/recordings/{rid}/voice-clips",
                                headers=headers,
                                files={"file": (clip_path.name, clip_handle, "audio/wav")},
                                data={
                                    "text": str(clip.get("text") or ""),
                                    "start": str(clip.get("start") or 0),
                                    "end": str(clip.get("end") or 0),
                                    "duration": str(clip.get("duration") or 0),
                                    "outcome": str(clip.get("outcome") or outcome),
                                    "agentId": str(clip.get("agentId") or ""),
                                    "quality": str(clip.get("quality") or 0),
                                    "phase": str(clip.get("phase") or ""),
                                },
                            )
                    if report:
                        if _post_research(client, "report", digest or local_id, report, recording_id=rid, sha256=digest):
                            research += 1
                uploaded += 1
            except Exception:
                failed += 1
        renders_dir = output_dir / "renders"
        index_path = output_dir / "renders-index.json"
        render_items: list[dict[str, Any]] = []
        if index_path.is_file():
            try:
                loaded = json.loads(index_path.read_text(encoding="utf-8"))
                if isinstance(loaded, list):
                    render_items = loaded
            except json.JSONDecodeError:
                render_items = []
        for item in render_items:
            clip_path = renders_dir / str(item.get("storedName") or "")
            if not clip_path.is_file():
                continue
            try:
                with clip_path.open("rb") as handle:
                    resp = client.post(
                        f"{hub}/v1/calls/voice/renders",
                        headers=headers,
                        files={"file": (clip_path.name, handle, "audio/wav")},
                        data={
                            "text": str(item.get("text") or item.get("textNorm") or ""),
                            "agentId": str(item.get("agentId") or ""),
                            "engine": str(item.get("engine") or "pc"),
                            "coverage": str(item.get("coverage") or 0),
                            "pitchHz": "0",
                            "rate": "1",
                        },
                    )
                resp.raise_for_status()
                renders += 1
            except Exception:
                failed += 1
    ingest_payload(
        db_path,
        {"kind": "mechanisms", "key": "catalog", "payload": mechanism_catalog()},
        source="pc",
    )
    return {
        "uploaded": uploaded,
        "failed": failed,
        "research": research,
        "renders": renders,
        "hubUrl": hub,
        "reanalyzedOnHub": False,
    }
