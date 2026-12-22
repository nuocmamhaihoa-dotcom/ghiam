"""STT local: faster-whisper / PhoWhisper CT2, mốc từ, độ tin, từ điển cửa hàng."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from control_plane.pc_audio_metrics import transcribe_local
from control_plane.vi_normalize import apply_lexicon, wer
from control_plane.voice_itn import apply_hotwords, hallucination_guard, inverse_text_normalize

_MODEL = None
_MODEL_KEY = ""


def stt_available() -> dict[str, Any]:
    engines = []
    try:
        import faster_whisper  # noqa: F401

        engines.append("faster-whisper")
    except Exception:
        pass
    try:
        import whisper  # noqa: F401

        engines.append("whisper")
    except Exception:
        pass
    try:
        import sherpa_onnx  # noqa: F401

        engines.append("sherpa-onnx")
    except Exception:
        pass
    return {"available": bool(engines), "engines": engines, "languagePin": "vi"}


def transcribe_file(
    path: Path,
    *,
    model_name: str = "small",
    use_gpu: bool = True,
    lexicon: dict[str, str] | None = None,
    reference: str = "",
) -> dict[str, Any] | None:
    raw = transcribe_local(path, model_name=model_name, use_gpu=use_gpu)
    if not raw:
        return None
    words = list(raw.get("words") or [])
    text = apply_lexicon(str(raw.get("text") or ""), lexicon)
    hot = list((lexicon or {}).keys())
    text = apply_hotwords(text, hot)
    guarded = hallucination_guard(text)
    if not guarded["ok"]:
        text = ""
    itn = inverse_text_normalize(text or str(raw.get("text") or ""))
    vtt = str(raw.get("vtt") or "")
    confidence = float(raw.get("confidence") or 0)
    low = [item for item in words if float(item.get("confidence") or 1) < 0.45]
    result = {
        **raw,
        "text": text,
        "vtt": vtt,
        "confidence": confidence,
        "words": words,
        "lowConfidence": low,
        "needsReview": confidence < 0.55 or bool(low) or not guarded["ok"],
        "itn": itn,
        "hallucination": guarded,
        "language": "vi",
        "dualPass": {"offline": model_name, "live": "tiny", "useGpu": use_gpu},
    }
    if reference:
        result["wer"] = wer(reference, text or str(raw.get("text") or ""))
    return result


def transcribe_bytes(payload: bytes, suffix: str = ".wav", **kwargs: Any) -> dict[str, Any] | None:
    import tempfile

    if len(payload) < 100:
        return None
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as handle:
        handle.write(payload)
        path = Path(handle.name)
    try:
        return transcribe_file(path, **kwargs)
    finally:
        path.unlink(missing_ok=True)
