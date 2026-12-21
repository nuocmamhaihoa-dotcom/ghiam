"""TTS local: sherpa-onnx Piper, piper CLI, hoặc trả kế hoạch đọc cho trình duyệt."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import wave
from pathlib import Path
from typing import Any

from control_plane.vi_normalize import normalize_for_speech, split_speak_chunks

ROOT = Path(__file__).resolve().parents[1]
MODEL_DIR = Path(os.environ.get("GHIAM_TTS_DIR", ROOT / "models" / "tts"))
PIPER_ONNX = MODEL_DIR / "vi_VN-vais1000-medium.onnx"
PIPER_TOKENS = MODEL_DIR / "tokens.txt"
LEXICON = MODEL_DIR / "lexicon-vi.txt"
FST = MODEL_DIR / "vietnamese_tn.fst"


def region_model(region: str = "") -> Path:
    wanted = (region or "").strip().lower()
    aliases = {"bac": "vi_VN-bac.onnx", "trung": "vi_VN-trung.onnx", "nam": "vi_VN-nam.onnx"}
    if wanted in aliases:
        candidate = MODEL_DIR / aliases[wanted]
        if candidate.is_file():
            return candidate
    return PIPER_ONNX


def style_rate(style: str, base: float = 1.0) -> float:
    if style == "xac_nhan":
        return max(0.8, min(1.05, base * 0.92))
    if style == "telesales":
        return max(0.85, min(1.2, base * 1.04))
    return base


def pause_after_question(text: str) -> float:
    folded = (text or "").strip()
    if folded.endswith("?") or folded.endswith("không ạ?") or folded.endswith("không?"):
        return 0.45
    return 0.18


def tts_available() -> dict[str, Any]:
    engines = []
    try:
        import sherpa_onnx  # noqa: F401

        if PIPER_ONNX.is_file():
            engines.append("sherpa-onnx")
    except Exception:
        pass
    if shutil.which("piper"):
        engines.append("piper")
    return {
        "available": bool(engines),
        "engines": engines,
        "modelDir": str(MODEL_DIR),
        "modelReady": PIPER_ONNX.is_file(),
        "regionModels": {
            "bac": (MODEL_DIR / "vi_VN-bac.onnx").is_file(),
            "trung": (MODEL_DIR / "vi_VN-trung.onnx").is_file(),
            "nam": (MODEL_DIR / "vi_VN-nam.onnx").is_file(),
        },
    }


def _cache_name(text: str, rate: float) -> str:
    digest = hashlib.sha256(f"{text}|{rate:.2f}".encode("utf-8")).hexdigest()[:20]
    return f"tts-{digest}.wav"


def synthesize(
    text: str,
    dest: Path,
    *,
    rate: float = 1.0,
    lexicon: dict[str, str] | None = None,
) -> dict[str, Any]:
    spoken = normalize_for_speech(text, lexicon)
    chunks = split_speak_chunks(spoken)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not chunks:
        return {"ok": False, "engine": "", "text": spoken, "path": ""}
    status = tts_available()
    if "sherpa-onnx" in status["engines"]:
        ok = _synth_sherpa(chunks, dest, rate)
        if ok:
            return {"ok": True, "engine": "sherpa-onnx", "text": spoken, "path": str(dest), "chunks": chunks}
    if "piper" in status["engines"]:
        ok = _synth_piper(spoken, dest, rate)
        if ok:
            return {"ok": True, "engine": "piper", "text": spoken, "path": str(dest), "chunks": chunks}
    return {"ok": False, "engine": "browser", "text": spoken, "path": "", "chunks": chunks}


def synthesize_cached(
    text: str,
    cache_dir: Path,
    *,
    rate: float = 1.0,
    lexicon: dict[str, str] | None = None,
) -> dict[str, Any]:
    spoken = normalize_for_speech(text, lexicon)
    dest = cache_dir / _cache_name(spoken, rate)
    if dest.is_file() and dest.stat().st_size > 100:
        return {"ok": True, "engine": "cache", "text": spoken, "path": str(dest), "chunks": split_speak_chunks(spoken)}
    return synthesize(text, dest, rate=rate, lexicon=lexicon)


def _synth_sherpa(chunks: list[str], dest: Path, rate: float) -> bool:
    try:
        import numpy as np
        import sherpa_onnx
    except Exception:
        return False
    speed = max(0.7, min(1.4, float(rate) or 1.0))
    tts_kwargs: dict[str, Any] = {
        "model": str(PIPER_ONNX),
        "tokens": str(PIPER_TOKENS) if PIPER_TOKENS.is_file() else "",
    }
    if LEXICON.is_file():
        tts_kwargs["lexicon"] = str(LEXICON)
    config = sherpa_onnx.OfflineTtsConfig(
        model=sherpa_onnx.OfflineTtsModelConfig(
            vits=sherpa_onnx.OfflineTtsVitsModelConfig(**{k: v for k, v in tts_kwargs.items() if v}),
            num_threads=2,
        ),
        rule_fsts=str(FST) if FST.is_file() else "",
    )
    if hasattr(config, "validate") and not config.validate():
        return False
    tts = sherpa_onnx.OfflineTts(config)
    pieces: list[Any] = []
    sample_rate = 22050
    silence = None
    for chunk in chunks:
        audio = tts.generate(chunk, sid=0, speed=speed)
        sample_rate = int(audio.sample_rate)
        pieces.append(np.asarray(audio.samples, dtype=np.float32))
        if silence is None:
            silence = np.zeros(int(sample_rate * 0.18), dtype=np.float32)
        pieces.append(silence)
    if not pieces:
        return False
    wav = np.concatenate(pieces)
    pcm = np.clip(wav * 32767.0, -32768, 32767).astype("<i2")
    with wave.open(str(dest), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        handle.writeframes(pcm.tobytes())
    return dest.is_file() and dest.stat().st_size > 100


def _synth_piper(text: str, dest: Path, rate: float) -> bool:
    model = PIPER_ONNX if PIPER_ONNX.is_file() else None
    if model is None:
        return False
    length_scale = 1.0 / max(0.7, min(1.4, float(rate) or 1.0))
    done = subprocess.run(
        ["piper", "--model", str(model), "--output_file", str(dest), "--length_scale", f"{length_scale:.2f}"],
        input=text,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    return done.returncode == 0 and dest.is_file() and dest.stat().st_size > 100
