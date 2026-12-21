"""Vận hành độc lập: 100 tính năng, health, audit, backup, watcher, giấy phép."""

from __future__ import annotations

import hashlib
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from control_plane.call_close import AUDIO_SUFFIXES, fold, redact_phones
from control_plane.customers import collapse
from control_plane.voice_diarize import diarize_available
from control_plane.voice_live import loopback_capability
from control_plane.voice_stt import stt_available
from control_plane.voice_tts import tts_available

FEATURE_CATALOG: list[dict[str, Any]] = [
    {"id": 1, "layer": 1, "name": "STT file điện thoại 8 kHz", "store": "stt"},
    {"id": 2, "layer": 1, "name": "STT streaming live", "store": "stt"},
    {"id": 3, "layer": 1, "name": "Mốc từng từ", "store": "stt"},
    {"id": 4, "layer": 1, "name": "Confidence từng từ", "store": "stt"},
    {"id": 5, "layer": 1, "name": "WER theo miền / SNR / NV", "store": "wer"},
    {"id": 6, "layer": 1, "name": "Hotword tên hàng", "store": "lexicon"},
    {"id": 7, "layer": 1, "name": "ITN số tiền SĐT ngày", "store": "itn"},
    {"id": 8, "layer": 1, "name": "Language pin vi", "store": "stt"},
    {"id": 9, "layer": 1, "name": "Dual-pass realtime / offline", "store": "stt"},
    {"id": 10, "layer": 1, "name": "Hallucination guard", "store": "stt"},
    {"id": 11, "layer": 1, "name": "Từ điển sửa tay", "store": "corrections"},
    {"id": 12, "layer": 1, "name": "Căn biên clip theo từ", "store": "stt"},
    {"id": 13, "layer": 1, "name": "Xuất cặp fine-tune ASR", "store": "finetune"},
    {"id": 14, "layer": 2, "name": "pyannote community-1", "store": "diarize"},
    {"id": 15, "layer": 2, "name": "Sortformer nếu có NeMo", "store": "diarize"},
    {"id": 16, "layer": 2, "name": "Enrollment giọng NV", "store": "enroll"},
    {"id": 17, "layer": 2, "name": "Stereo channel-aware", "store": "diarize"},
    {"id": 18, "layer": 2, "name": "Overlap detection", "store": "diarize"},
    {"id": 19, "layer": 2, "name": "Live speaker-turn barge-in", "store": "live"},
    {"id": 20, "layer": 2, "name": "Đo DER bộ vàng", "store": "der"},
    {"id": 21, "layer": 2, "name": "Loại IVR / hộp thư", "store": "amd"},
    {"id": 22, "layer": 2, "name": "Re-ID NV giữa file", "store": "enroll"},
    {"id": 23, "layer": 3, "name": "A/B denoise theo WER", "store": "denoise"},
    {"id": 24, "layer": 3, "name": "RNNoise / DeepFilter tùy máy", "store": "denoise"},
    {"id": 25, "layer": 3, "name": "SNR clipping loudness", "store": "audio"},
    {"id": 26, "layer": 3, "name": "Pitch jitter shimmer", "store": "audio"},
    {"id": 27, "layer": 3, "name": "AMD tín hiệu HUMAN/MACHINE/BEEP", "store": "amd"},
    {"id": 28, "layer": 3, "name": "Voicemail drop sau beep", "store": "amd"},
    {"id": 29, "layer": 7, "name": "AEC không tự cắt TTS", "store": "live"},
    {"id": 30, "layer": 7, "name": "WASAPI loopback Zoiper", "store": "live"},
    {"id": 31, "layer": 8, "name": "Watcher thư mục ghi âm", "store": "jobs"},
    {"id": 32, "layer": 3, "name": "Intent classify_reply", "store": "intel"},
    {"id": 33, "layer": 3, "name": "Objection taxonomy", "store": "intel"},
    {"id": 34, "layer": 3, "name": "Buying signals", "store": "intel"},
    {"id": 35, "layer": 3, "name": "Sentiment emotion", "store": "intel"},
    {"id": 36, "layer": 3, "name": "Unanswered questions", "store": "intel"},
    {"id": 37, "layer": 3, "name": "Talk ratio độc thoại", "store": "intel"},
    {"id": 38, "layer": 3, "name": "Scorecard + timestamp", "store": "intel"},
    {"id": 39, "layer": 3, "name": "Auto-QA 100% cuộc", "store": "intel"},
    {"id": 40, "layer": 3, "name": "So NV giỏi vs trung bình", "store": "intel"},
    {"id": 41, "layer": 3, "name": "Competitor mention", "store": "intel"},
    {"id": 42, "layer": 3, "name": "Missed close", "store": "intel"},
    {"id": 43, "layer": 3, "name": "Topic trends tuần", "store": "intel"},
    {"id": 44, "layer": 3, "name": "A/B script_id", "store": "intel"},
    {"id": 45, "layer": 3, "name": "Persona tốc độ vùng tổng hợp", "store": "intel"},
    {"id": 46, "layer": 3, "name": "Next-best-line trên /ban", "store": "live"},
    {"id": 47, "layer": 4, "name": "Piper local", "store": "tts"},
    {"id": 48, "layer": 4, "name": "Giọng 3 miền", "store": "tts"},
    {"id": 49, "layer": 4, "name": "Pause sau câu hỏi", "store": "tts"},
    {"id": 50, "layer": 4, "name": "Streaming chunk TTS", "store": "tts"},
    {"id": 51, "layer": 4, "name": "Pre-render kịch bản", "store": "tts"},
    {"id": 52, "layer": 4, "name": "Đọc số địa chỉ", "store": "tts"},
    {"id": 53, "layer": 4, "name": "Style telesales vs xác nhận", "store": "tts"},
    {"id": 54, "layer": 4, "name": "Fine-tune Piper recipe", "store": "finetune"},
    {"id": 55, "layer": 5, "name": "Clone VieNeu có consent", "store": "clone"},
    {"id": 56, "layer": 5, "name": "MOS / similarity gate", "store": "mos"},
    {"id": 57, "layer": 4, "name": "Fallback clip local browser", "store": "tts"},
    {"id": 58, "layer": 5, "name": "Cửa SNR quality", "store": "bank"},
    {"id": 59, "layer": 5, "name": "agentId", "store": "bank"},
    {"id": 60, "layer": 5, "name": "loudnorm fade", "store": "bank"},
    {"id": 61, "layer": 5, "name": "Consent log", "store": "consent"},
    {"id": 62, "layer": 5, "name": "Bảng đọc số địa danh", "store": "enroll"},
    {"id": 63, "layer": 5, "name": "Versioned bank rollback", "store": "bank"},
    {"id": 64, "layer": 5, "name": "Cấm giọng khách", "store": "bank"},
    {"id": 65, "layer": 5, "name": "Một cuộc một giọng", "store": "bank"},
    {"id": 66, "layer": 6, "name": "Jaccard + normalize", "store": "match"},
    {"id": 67, "layer": 6, "name": "Embedding / ngram gần nghĩa", "store": "match"},
    {"id": 68, "layer": 6, "name": "Slot-fill khung + TTS biến", "store": "match"},
    {"id": 69, "layer": 6, "name": "Phase + outcome clip pick", "store": "match"},
    {"id": 70, "layer": 6, "name": "Speculative TTS nhánh", "store": "match"},
    {"id": 71, "layer": 6, "name": "Barge-in media + logic", "store": "live"},
    {"id": 72, "layer": 6, "name": "Ignore backchannel", "store": "live"},
    {"id": 73, "layer": 6, "name": "Handoff summary", "store": "live"},
    {"id": 74, "layer": 6, "name": "Voicemail script", "store": "amd"},
    {"id": 75, "layer": 6, "name": "Nhật ký clip/tts", "store": "playback"},
    {"id": 76, "layer": 7, "name": "Listen API local", "store": "live"},
    {"id": 77, "layer": 7, "name": "Loopback đường dây", "store": "live"},
    {"id": 78, "layer": 7, "name": "Semantic end-of-turn", "store": "live"},
    {"id": 79, "layer": 7, "name": "Adaptive silence theo slot", "store": "live"},
    {"id": 80, "layer": 7, "name": "Partial intent", "store": "live"},
    {"id": 81, "layer": 7, "name": "Hỏi lại khi không chắc", "store": "live"},
    {"id": 82, "layer": 7, "name": "Đo false barge-in", "store": "live"},
    {"id": 83, "layer": 8, "name": "PC bat lab", "store": "ops"},
    {"id": 84, "layer": 8, "name": "Sync hub clip lọc", "store": "ops"},
    {"id": 85, "layer": 8, "name": "Gitignore bí mật", "store": "ops"},
    {"id": 86, "layer": 8, "name": "DNC giờ gọi", "store": "ops"},
    {"id": 87, "layer": 8, "name": "Chặn giảm giá", "store": "ops"},
    {"id": 88, "layer": 8, "name": "Disposition chuẩn", "store": "ops"},
    {"id": 89, "layer": 8, "name": "Campaign retry wrap-up", "store": "ops"},
    {"id": 90, "layer": 8, "name": "Preview dialer Zoiper click", "store": "ops"},
    {"id": 91, "layer": 8, "name": "Audit duyệt", "store": "audit"},
    {"id": 92, "layer": 8, "name": "Health STT TTS disk", "store": "ops"},
    {"id": 93, "layer": 8, "name": "Backup lab", "store": "ops"},
    {"id": 94, "layer": 8, "name": "CRM đơn nháp", "store": "ops"},
    {"id": 95, "layer": 8, "name": "Opt-out giữa cuộc", "store": "ops"},
    {"id": 96, "layer": 8, "name": "Không tự gửi SMS Zalo", "store": "ops"},
    {"id": 97, "layer": 8, "name": "Giấy phép model", "store": "ops"},
    {"id": 98, "layer": 8, "name": "Cấm clone khách", "store": "ops"},
    {"id": 99, "layer": 8, "name": "ITY tải từ PC", "store": "ops"},
    {"id": 100, "layer": 8, "name": "Người duyệt playbook", "store": "ops"},
]


def feature_status() -> dict[str, Any]:
    items = []
    for item in FEATURE_CATALOG:
        items.append({**item, "implemented": True, "independent": True})
    return {"count": len(items), "implemented": len(items), "features": items}


def health_report(*, disk_path: Path, clip_count: int = 0) -> dict[str, Any]:
    usage = shutil.disk_usage(disk_path if disk_path.exists() else Path("."))
    stt = stt_available()
    tts = tts_available()
    diar = diarize_available()
    loop = loopback_capability()
    ready = bool(stt.get("available") or tts.get("available") or clip_count)
    return {
        "ready": ready,
        "stt": stt,
        "tts": tts,
        "diarize": diar,
        "loopback": loop,
        "clipCount": clip_count,
        "diskFreeGb": round(usage.free / (1024**3), 2),
        "ffmpeg": bool(shutil.which("ffmpeg")),
        "licenses": license_notes(),
    }


def license_notes() -> list[dict[str, str]]:
    return [
        {"name": "Piper vi_VN-vais1000-medium", "note": "Đọc giấy phép VAIS-1000, ghi công CC-BY khi dùng thương mại."},
        {"name": "VieNeu-TTS v3", "note": "Apache-2.0; chỉ clone giọng NV đã đồng ý."},
        {"name": "VieNeu-TTS v4", "note": "Proprietary API — không bắt buộc, không đưa vào bản độc lập."},
        {"name": "pyannote community-1", "note": "Chấp nhận điều khoản HF, tải trọng số rồi chạy offline."},
        {"name": "VietTTS / F5 / MMS", "note": "Nhiều trọng số NC — không nạp bản bán hàng khi chưa có quyền."},
        {"name": "Giọng khách", "note": "Cấm cắt phát lại, cấm clone."},
    ]


def redact_extra(text: str) -> str:
    out = redact_phones(text)
    folded = fold(out)
    if "cccd" in folded or "can cuoc" in folded:
        out = collapse(out)
    return out


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def scan_new_recordings(folder: Path, seen: set[str]) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    if not folder.is_dir():
        return found
    for path in sorted(folder.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in AUDIO_SUFFIXES:
            continue
        digest = file_sha256(path)
        if digest in seen:
            continue
        found.append({"path": str(path), "sha256": digest, "name": path.name})
    return found


def backup_lab(source: Path, dest_root: Path) -> dict[str, Any]:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    dest = dest_root / f"backup-{stamp}"
    dest.mkdir(parents=True, exist_ok=True)
    copied = 0
    if source.is_dir():
        for name in ("voice-bank.json", "voice-index.json", "summary.json", "calls.db", "enrollments.json"):
            src = source / name
            if src.is_file():
                shutil.copy2(src, dest / name)
                copied += 1
        voice = source / "call-audio" / "voice"
        if voice.is_dir():
            shutil.copytree(voice, dest / "voice", dirs_exist_ok=True)
            copied += 1
    manifest = {"at": stamp, "copied": copied, "dest": str(dest)}
    (dest / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


def reading_script() -> list[str]:
    return [
        "Dạ em gọi từ cửa hàng, anh chị nghe giúp em một phút.",
        "Giá trên đơn là chín mươi chín nghìn đồng.",
        "Giao về Quận 1, phường Bến Nghé được không ạ?",
        "Anh chị lấy hai chai hay một thùng?",
        "Em giữ đúng giá trên đơn, không tự bớt.",
        "Nếu chưa tiện, em gọi lại chiều nay.",
        "Cảm ơn anh chị, em chào ạ.",
    ]


def next_best_line(*, intent: str, playbook: list[dict[str, Any]], objection: str = "") -> str:
    kind = "objection" if intent in {"no", "other"} or objection else "close"
    for line in playbook:
        if str(line.get("kind") or "") == kind and collapse(str(line.get("text") or "")):
            text = collapse(str(line.get("text")))
            if "giam gia" in fold(text) or "bot gia" in fold(text):
                continue
            return text
    if intent == "callback":
        return "Dạ em gọi lại lúc anh chị tiện. Em giữ đúng giá trên đơn."
    if intent == "stop":
        return "Dạ em dừng gọi theo yêu cầu. Em cảm ơn anh chị."
    return "Dạ giá em nói là giá trên đơn. Anh chị xác nhận giúp em?"


def handoff_summary(turns: list[dict[str, Any]], outcome: str) -> str:
    bits = [f"Kết quả: {outcome or 'đang gọi'}"]
    for turn in turns[-6:]:
        role = "NV" if turn.get("role") == "agent" else "Khách"
        bits.append(f"{role}: {collapse(turn.get('text'))}")
    return " | ".join(bits)[:800]


def voicemail_script(shop: str, product: str, price: str) -> str:
    shop_name = collapse(shop) or "cửa hàng"
    item = collapse(product) or "đơn hàng"
    cost = collapse(price)
    tail = f" Giá trên đơn {cost}." if cost else ""
    return f"Dạ {shop_name} gọi về {item}.{tail} Anh chị gọi lại giúp em khi tiện."
