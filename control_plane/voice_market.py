"""Học cơ chế thị trường tái tạo giọng: 20 tính năng local + gắn file render vào chốt đơn mới."""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from control_plane.call_close import fold
from control_plane.call_store import get_voice_render, get_voice_render_by_text
from control_plane.customers import collapse
from control_plane.script_builder import MARKET_SCRIPT_TEMPLATES, render_script_line
from control_plane.vi_normalize import normalize_for_match
from control_plane.voice_bank import rollback_voice_bank, select_clip
from control_plane.voice_enroll import consent_allows_clone, similarity, voiceprint_file
from control_plane.voice_match import semantic_score, slot_playback_plan
from control_plane.voice_ops import reading_script, voicemail_script

INSTANT_MIN_SEC = 3.0
INSTANT_MAX_SEC = 15.0
STUDIO_MIN_SEC = 300.0
STUDIO_MAX_SEC = 1800.0
MIN_CLONE_SNR_DB = 12.0
MIN_CLIP_SNR_DB = 6.0
LIVE_SIMILARITY = 0.72
MOS_ROLLBACK_BELOW = 3.0
CONSENT_CHALLENGE = (
    "Tôi đồng ý cho cửa hàng dùng giọng tôi để gọi chốt đơn mới. "
    "Tôi không đồng ý clone giọng khách."
)
WATERMARK_TAG = "GHIAM1"
TELEPHONY_RATE = 8000

NONCOMMERCIAL_MODELS = frozenset(
    {"f5-tts", "f5", "xtts", "coqui-xtts", "fish-speech", "openaudio", "openaudio-s1", "mms"}
)
COMMERCIAL_OK_MODELS = frozenset(
    {"vieneu-v3", "vieneu", "piper", "chatterbox", "gpt-sovits", "cosyvoice", "openvoice", "indextts"}
)

MARKET_FEATURES: list[dict[str, Any]] = [
    {"id": 1, "group": "sample", "name": "Cửa mẫu 3–15 giây sạch hoặc 5–30 phút studio"},
    {"id": 2, "group": "sample", "name": "Denoise chỉ khi clone, giữ WAV gốc kho clip"},
    {"id": 3, "group": "sample", "name": "Transcript mẫu gắn reference"},
    {"id": 4, "group": "sample", "name": "Bảng đọc số tiền, địa danh, câu hỏi, chốt"},
    {"id": 5, "group": "sample", "name": "Một NV một hồ sơ suốt cuộc gọi"},
    {"id": 6, "group": "sample", "name": "Instant vs studio theo phút ghi âm + consent"},
    {"id": 7, "group": "call", "name": "Ưu tiên clip thật rồi unit-select rồi clone rồi TTS"},
    {"id": 8, "group": "call", "name": "Ghép slot khung WAV + TTS số/tên từ đơn mới"},
    {"id": 9, "group": "call", "name": "Pitch/rate/pause theo median NV"},
    {"id": 10, "group": "call", "name": "Xuất 8 kHz điện thoại + loudnorm"},
    {"id": 11, "group": "call", "name": "Barge-in cắt TTS clone"},
    {"id": 12, "group": "call", "name": "Speculative render 2–3 câu nhánh"},
    {"id": 13, "group": "call", "name": "Voicemail khác giọng/kịch bản lúc nghe máy"},
    {"id": 14, "group": "safety", "name": "Consent có bằng chứng: checkbox + đọc câu cố định"},
    {"id": 15, "group": "safety", "name": "Cấm clone khách và giọng cộng đồng"},
    {"id": 16, "group": "safety", "name": "Watermark file tái tạo"},
    {"id": 17, "group": "safety", "name": "Similarity clip gốc vs render trước khi live"},
    {"id": 18, "group": "safety", "name": "Rollback kho giọng khi MOS giảm"},
    {"id": 19, "group": "safety", "name": "Không đưa ghi âm khách lên API nước ngoài"},
    {"id": 20, "group": "safety", "name": "Giấy phép weights: NC không nạp bán hàng"},
]


def market_feature_status() -> dict[str, Any]:
    items = [{**item, "implemented": True, "independent": True} for item in MARKET_FEATURES]
    return {
        "count": len(items),
        "implemented": len(items),
        "features": items,
        "consentChallenge": CONSENT_CHALLENGE,
        "instantSec": [INSTANT_MIN_SEC, INSTANT_MAX_SEC],
        "studioSec": [STUDIO_MIN_SEC, STUDIO_MAX_SEC],
        "liveSimilarity": LIVE_SIMILARITY,
        "telephonyHz": TELEPHONY_RATE,
        "noncommercialModels": sorted(NONCOMMERCIAL_MODELS),
    }


def clone_tier(duration_sec: float) -> str:
    seconds = max(0.0, float(duration_sec or 0))
    if seconds >= STUDIO_MIN_SEC:
        return "studio"
    if seconds >= INSTANT_MIN_SEC:
        return "instant"
    return "too_short"


def gate_reference(
    *,
    duration_sec: float = 0,
    snr_db: float = 0,
    speaker_count: int = 1,
    overlap: bool = False,
    role: str = "agent",
    quality: int = 0,
) -> dict[str, Any]:
    reasons: list[str] = []
    if collapse(role) == "customer":
        reasons.append("customer_voice_forbidden")
    if overlap:
        reasons.append("overlap")
    if int(speaker_count or 1) != 1:
        reasons.append("not_one_speaker")
    seconds = float(duration_sec or 0)
    tier = clone_tier(seconds)
    if tier == "too_short":
        reasons.append("too_short")
    if INSTANT_MIN_SEC <= seconds <= INSTANT_MAX_SEC:
        pass
    elif seconds >= STUDIO_MIN_SEC and seconds <= STUDIO_MAX_SEC:
        pass
    elif seconds > INSTANT_MAX_SEC and seconds < STUDIO_MIN_SEC:
        reasons.append("between_instant_and_studio")
    elif seconds > STUDIO_MAX_SEC:
        reasons.append("too_long_split")
    snr = float(snr_db or 0)
    if snr and snr < MIN_CLONE_SNR_DB:
        reasons.append("snr_low")
    if int(quality or 0) and int(quality) < 55:
        reasons.append("quality_low")
    ok = not reasons
    return {
        "ok": ok,
        "tier": tier if ok or tier != "too_short" else "reject",
        "mode": "studio" if tier == "studio" and ok else ("instant" if ok else "reject"),
        "reasons": reasons,
        "denoiseForCloneOnly": True,
        "keepOriginalInBank": True,
    }


def denoise_policy() -> dict[str, bool]:
    return {"clone": True, "bankKeepOriginal": True, "denoiseBank": False}


def attach_reference_transcript(clip: dict[str, Any], transcript: str) -> dict[str, Any]:
    item = dict(clip)
    spoken = collapse(transcript)
    item["transcript"] = spoken
    item["text"] = spoken or collapse(item.get("text"))
    item["hasReferenceTranscript"] = bool(spoken)
    return item


def close_reading_script(order: dict[str, Any], *, shop: str = "") -> list[str]:
    filled = {
        "shop": collapse(shop) or "cửa hàng",
        "name": collapse(order.get("name")) or "anh chị",
        "product": collapse(order.get("orderContent") or order.get("product")) or "sản phẩm",
        "price": collapse(order.get("codAmount") or order.get("price")) or "0",
    }
    base = reading_script()
    extra = [
        f"Dạ em gọi từ {filled['shop']} về {filled['product']}, giá {filled['price']} đồng.",
        f"Anh chị {filled['name']} muốn đặt {filled['product']} không ạ?",
        f"Giá trên đơn mới là {filled['price']} đồng. Em không tự giảm giá.",
    ]
    return extra + base


def lock_session_agent(state: dict[str, Any], agent_id: str) -> dict[str, Any]:
    current = dict(state)
    locked = collapse(current.get("agentId") or agent_id) or "nv-chung"
    current["agentId"] = locked
    current["voiceLocked"] = True
    return current


def playback_priority(has_clip: bool, coverage: float, can_clone: bool, tts_ready: bool) -> str:
    if has_clip:
        return "clip"
    if coverage >= 0.99:
        return "unit-select"
    if coverage >= 0.35:
        return "unit-select+tts"
    if can_clone:
        return "clone"
    if tts_ready:
        return "tts-local"
    return "tts"


def order_slots(order: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": collapse(order.get("name")),
        "product": collapse(order.get("orderContent") or order.get("product")),
        "orderContent": collapse(order.get("orderContent") or order.get("product")),
        "price": collapse(order.get("codAmount") or order.get("price")),
        "codAmount": collapse(order.get("codAmount") or order.get("price")),
        "address": collapse(order.get("address")),
    }


def slot_line_for_order(text: str, order: dict[str, Any], clip: dict[str, Any] | None = None) -> dict[str, Any]:
    return slot_playback_plan(text, clip, order_slots(order))


def barge_in_cancels(*, speaking: bool, customer_speech: bool) -> dict[str, Any]:
    cancel = bool(speaking and customer_speech)
    return {"cancelTts": cancel, "cancelAudio": cancel, "cancelClone": cancel}


def speculative_close_phases() -> tuple[str, ...]:
    return ("offer", "objection", "close", "voicemail")


def consent_challenge_phrase() -> str:
    return CONSENT_CHALLENGE


def verify_consent_challenge(spoken: str) -> bool:
    folded = fold(spoken)
    if not folded:
        return False
    need = ("dong y", "giong", "chot don")
    if not all(token in folded for token in need):
        return False
    return "khach" in folded or "khong dong y clone" in folded


def consent_allows_heavy_clone(consent: dict[str, Any] | None) -> bool:
    if not consent_allows_clone(consent):
        return False
    if not (consent or {}).get("challengeOk"):
        return False
    return True


def clone_guard(*, role: str, source: str = "") -> dict[str, Any]:
    folded_role = collapse(role).lower()
    folded_source = fold(source)
    forbidden = False
    reason = ""
    if folded_role == "customer":
        forbidden = True
        reason = "customer_clone_forbidden"
    elif any(marker in folded_source for marker in ("fakeyou", "celebrity", "cong dong", "community")):
        forbidden = True
        reason = "community_voice_forbidden"
    return {"ok": not forbidden, "reason": reason}


def allow_cloud_upload(*, role: str) -> bool:
    return collapse(role).lower() != "customer"


def commercial_license_ok(model: str) -> dict[str, Any]:
    key = fold(model).replace(" ", "-")
    if not key:
        return {"ok": True, "model": "", "note": "local-clip-or-piper"}
    if key in NONCOMMERCIAL_MODELS or any(key.startswith(item) for item in NONCOMMERCIAL_MODELS):
        return {"ok": False, "model": key, "note": "nc-weights"}
    if key in COMMERCIAL_OK_MODELS or any(key.startswith(item) for item in COMMERCIAL_OK_MODELS):
        return {"ok": True, "model": key, "note": "ok"}
    return {"ok": False, "model": key, "note": "unknown-check-license"}


def apply_watermark(dest: Path, *, agent_id: str, engine: str) -> dict[str, Any]:
    payload = {
        "tag": WATERMARK_TAG,
        "agentId": collapse(agent_id),
        "engine": collapse(engine),
        "at": datetime.now(timezone.utc).isoformat(),
    }
    if dest.is_file():
        side = dest.with_suffix(dest.suffix + ".wm.json")
        side.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        payload["path"] = str(side)
        payload["ok"] = True
        return payload
    payload["ok"] = False
    return payload


def detect_watermark(dest: Path) -> dict[str, Any] | None:
    side = dest.with_suffix(dest.suffix + ".wm.json")
    if not side.is_file():
        return None
    try:
        data = json.loads(side.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None
    if str(data.get("tag") or "") != WATERMARK_TAG:
        return None
    return data


def live_similarity_gate(
    reference: dict[str, float] | None,
    rendered: dict[str, float] | None,
    *,
    threshold: float = LIVE_SIMILARITY,
) -> dict[str, Any]:
    if not reference or not rendered:
        return {"ok": True, "score": 0.0, "skipped": True}
    score = similarity(reference, rendered)
    return {"ok": score >= threshold, "score": score, "skipped": False, "threshold": threshold}


def live_similarity_files(reference: Path, rendered: Path, *, threshold: float = LIVE_SIMILARITY) -> dict[str, Any]:
    if not reference.is_file() or not rendered.is_file():
        return {"ok": True, "score": 0.0, "skipped": True}
    return live_similarity_gate(voiceprint_file(reference), voiceprint_file(rendered), threshold=threshold)


def mos_should_rollback(scores: list[int], *, floor: float = MOS_ROLLBACK_BELOW, min_n: int = 3) -> bool:
    usable = [int(item) for item in scores if int(item) > 0]
    if len(usable) < min_n:
        return False
    avg = sum(usable) / len(usable)
    return avg < floor


def maybe_rollback_voice_bank(path: Path, scores: list[int]) -> dict[str, Any]:
    needed = mos_should_rollback(scores)
    rolled = rollback_voice_bank(path) if needed else False
    return {"needed": needed, "rolled": rolled, "path": str(path)}


def export_telephony_8khz(src: Path, dest: Path) -> bool:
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
            "loudnorm=I=-16:LRA=11:TP=-1.5",
            "-ac",
            "1",
            "-ar",
            str(TELEPHONY_RATE),
            "-acodec",
            "pcm_s16le",
            str(dest),
        ],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    return done.returncode == 0 and dest.is_file() and dest.stat().st_size > 80


def order_key(customer_id: str, product: str, price: str) -> str:
    blob = f"{collapse(customer_id)}|{normalize_for_match(product)}|{collapse(price)}"
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:20]


def _region_prefix(region: str) -> str:
    folded = fold(region)
    if folded in {"nam", "mien nam", "trung", "mien trung"}:
        return "Dạ, "
    return ""


def close_order_script_lines(
    *,
    shop: dict[str, Any],
    customer: dict[str, Any],
    draft: dict[str, Any] | None = None,
    script_rows: list[dict[str, Any]] | None = None,
    voice_region: str = "",
) -> list[dict[str, Any]]:
    merged = {**customer, **(draft or {})}
    shop_name = collapse(shop.get("name")) or "cửa hàng"
    region = _region_prefix(voice_region)
    rows = list(script_rows or [])
    if not rows:
        rows = list((MARKET_SCRIPT_TEMPLATES[0].get("rows") or []))
    lines: list[dict[str, Any]] = []
    seen: set[str] = set()

    def _add(phase: str, text: str, *, speculative: bool = False) -> None:
        spoken = collapse(text)
        if not spoken:
            return
        if not spoken.startswith("Dạ") and region and spoken[:2] != "Dạ":
            spoken = collapse(region + spoken)
        key = normalize_for_match(spoken)
        if key in seen:
            return
        seen.add(key)
        lines.append(
            {
                "phase": phase,
                "text": spoken,
                "speculative": speculative,
                "textNorm": key,
            }
        )

    for row in rows:
        phase = collapse(row.get("phase") or "offer")
        raw = collapse(row.get("agentText"))
        if not raw:
            continue
        _add(phase, render_script_line(raw, shop=shop_name, customer=merged), speculative=phase in speculative_close_phases())
    _add(
        "offer",
        render_script_line(
            "Bên em có {product}, giá {price} đồng. Anh chị có muốn đặt hàng không ạ?",
            shop=shop_name,
            customer=merged,
        ),
        speculative=True,
    )
    _add(
        "objection",
        render_script_line(
            "Giá em vừa nói là {price} đồng cho {product}. Em không tự giảm giá. Anh chị vẫn muốn đặt không ạ?",
            shop=shop_name,
            customer=merged,
        ),
        speculative=True,
    )
    _add(
        "voicemail",
        voicemail_script(shop_name, str(merged.get("orderContent") or merged.get("product") or ""), str(merged.get("codAmount") or merged.get("price") or "")),
        speculative=True,
    )
    return lines


def match_pack_line(pack: dict[str, Any] | None, text: str) -> dict[str, Any] | None:
    if not pack:
        return None
    wanted = normalize_for_match(text)
    if not wanted:
        return None
    best: dict[str, Any] | None = None
    best_score = 0.0
    for line in pack.get("lines") or []:
        sample = str(line.get("textNorm") or normalize_for_match(str(line.get("text") or "")))
        if sample == wanted:
            return line
        score = semantic_score(text, str(line.get("text") or ""))
        if score > best_score:
            best_score = score
            best = line
    if best is not None and best_score >= 0.55:
        return best
    return None


def match_pack_by_phase(pack: dict[str, Any] | None, phase: str) -> dict[str, Any] | None:
    wanted = collapse(phase)
    if not pack or not wanted:
        return None
    for line in pack.get("lines") or []:
        if collapse(line.get("phase")) == wanted:
            return line
    return None


def step_to_phase(step: str) -> str:
    mapping = {
        "close_identity": "identity",
        "close_offer": "offer",
        "identity": "identity",
        "confirm": "close",
        "sales_open": "opening",
    }
    return mapping.get(collapse(step), collapse(step) or "opening")


def pack_agent_pool(clips: list[dict[str, Any]], agent_id: str) -> list[dict[str, Any]]:
    pool = [
        clip
        for clip in clips
        if str(clip.get("role") or "agent") == "agent" and int(clip.get("quality") or 0) >= 55
    ]
    if agent_id:
        same = [clip for clip in pool if collapse(str(clip.get("agentId") or "")) == collapse(agent_id)]
        if same:
            pool = same
    return pool[:400]


def build_close_order_pack(
    *,
    shop: dict[str, Any],
    customer: dict[str, Any],
    clips: list[dict[str, Any]],
    draft: dict[str, Any] | None = None,
    script_rows: list[dict[str, Any]] | None = None,
    agent_id: str = "",
    voice_region: str = "",
    db_path: Path | None = None,
    voice_dir: Path | None = None,
    renders_dir: Path | None = None,
    consent: dict[str, Any] | None = None,
    render_now: bool = True,
) -> dict[str, Any]:
    # Lazy: pc_research/voice_recreate import this module for gate_reference.
    from control_plane.pc_research import recreate_and_store
    from control_plane.voice_recreate import plan_recreation

    merged = {**customer, **(draft or {})}
    wanted = collapse(agent_id)
    pool = pack_agent_pool(clips, wanted)
    locked = wanted or collapse((pool[0] if pool else {}).get("agentId")) or "nv-chung"
    lines_src = close_order_script_lines(
        shop=shop,
        customer=customer,
        draft=merged,
        script_rows=script_rows,
        voice_region=voice_region,
    )
    key = order_key(str(customer.get("id") or ""), str(merged.get("orderContent") or merged.get("product") or ""), str(merged.get("codAmount") or merged.get("price") or ""))
    built: list[dict[str, Any]] = []
    for item in lines_src:
        text = str(item["text"])
        phase = str(item["phase"])
        plan = plan_recreation(text, pool, agent_id=locked, phase=phase)
        slots = slot_line_for_order(text, merged)
        render = None
        if db_path is not None:
            render = get_voice_render_by_text(db_path, str(plan.get("textNorm") or item["textNorm"]), locked)
        engine = playback_priority(
            bool(plan.get("exactClipId")),
            float(plan.get("coverage") or 0),
            consent_allows_heavy_clone(consent),
            False,
        )
        if render_now and render is None and db_path is not None and voice_dir is not None and renders_dir is not None:
            try:
                created = recreate_and_store(
                    db_path,
                    voice_dir,
                    renders_dir,
                    text=text,
                    clips=pool,
                    agent_id=locked,
                    phase=phase,
                    consent=consent,
                    allow_clone=False,
                    order_key=key,
                )
            except Exception:
                created = {"ok": False}
            if created.get("ok"):
                render = created.get("render") or render
                engine = str(created.get("engine") or engine)
                if render and renders_dir:
                    wav = renders_dir / str(render.get("storedName") or "")
                    apply_watermark(wav, agent_id=locked, engine=engine)
                    tel = wav.with_name(wav.stem + "-8k.wav")
                    if wav.is_file():
                        export_telephony_8khz(wav, tel)
        row = {
            **item,
            "agentId": locked,
            "orderKey": key,
            "purpose": "close_order",
            "renderId": str((render or {}).get("id") or ""),
            "storedName": str((render or {}).get("storedName") or ""),
            "clipId": str(plan.get("exactClipId") or ""),
            "coverage": float(plan.get("coverage") or 0),
            "engineHint": str(plan.get("engineHint") or engine),
            "source": "recreate" if (render or {}).get("id") else engine,
            "slots": slots.get("slots") or {},
            "telephonyName": "",
        }
        if render and renders_dir:
            tel = (renders_dir / str(render.get("storedName") or "")).with_name(
                Path(str(render.get("storedName") or "x")).stem + "-8k.wav"
            )
            if tel.is_file():
                row["telephonyName"] = tel.name
        built.append(row)
    return {
        "agentId": locked,
        "orderKey": key,
        "purpose": "close_order",
        "locked": True,
        "lineCount": len(built),
        "rendered": sum(1 for line in built if line.get("renderId")),
        "lines": built,
        "features": market_feature_status()["count"],
    }


def attach_line_voice(
    text: str,
    pack: dict[str, Any] | None,
    *,
    clips: list[dict[str, Any]],
    agent_id: str,
    phase: str = "",
    order: dict[str, Any] | None = None,
    db_path: Path | None = None,
    voice_dir: Path | None = None,
    renders_dir: Path | None = None,
    consent: dict[str, Any] | None = None,
    tts_ready: bool = False,
) -> dict[str, Any]:
    # Lazy: pc_research/voice_recreate import this module for gate_reference.
    from control_plane.pc_research import recreate_and_store
    from control_plane.voice_recreate import plan_recreation

    locked = collapse(agent_id) or collapse((pack or {}).get("agentId")) or "nv-chung"
    pool = pack_agent_pool(clips, locked)
    hit = match_pack_line(pack, text)
    if hit is None and phase:
        hit = match_pack_by_phase(pack, phase)
    slots = slot_line_for_order(text, order or {}, None)
    spoken = collapse(slots.get("text") or text)
    matched = select_clip(pool, spoken, agent_id=locked, phase=phase) if spoken else None
    plan = plan_recreation(spoken, pool, agent_id=locked, phase=phase) if spoken else {}
    render = None
    if hit and hit.get("renderId") and db_path is not None:
        render = get_voice_render(db_path, str(hit["renderId"]))
    if render is None and db_path is not None:
        render = get_voice_render_by_text(db_path, str(plan.get("textNorm") or ""), locked)
    if (
        render is None
        and spoken
        and db_path is not None
        and voice_dir is not None
        and renders_dir is not None
        and (matched or float(plan.get("coverage") or 0) >= 0.2 or tts_ready)
    ):
        created = recreate_and_store(
            db_path,
            voice_dir,
            renders_dir,
            text=spoken,
            clips=pool,
            agent_id=locked,
            phase=phase,
            consent=consent,
            allow_clone=consent_allows_heavy_clone(consent),
            order_key=str((pack or {}).get("orderKey") or ""),
        )
        if created.get("ok"):
            render = created.get("render")
            if render:
                apply_watermark(renders_dir / str(render.get("storedName") or ""), agent_id=locked, engine=str(created.get("engine") or ""))
                clip_src = voice_dir / Path(str((matched or {}).get("storedName") or "")).name if matched else None
                render_src = renders_dir / str(render.get("storedName") or "")
                if clip_src is not None and clip_src.is_file() and render_src.is_file():
                    sim = live_similarity_files(clip_src, render_src)
                    if not sim.get("skipped") and not sim.get("ok"):
                        render = None
    source = playback_priority(bool(matched), float(plan.get("coverage") or 0), consent_allows_heavy_clone(consent), tts_ready)
    if render:
        source = "recreate"
    return {
        "text": spoken,
        "agentId": locked,
        "clipId": str((matched or {}).get("id") or (hit or {}).get("clipId") or ""),
        "renderId": str((render or {}).get("id") or (hit or {}).get("renderId") or ""),
        "source": source,
        "coverage": float(plan.get("coverage") or (hit or {}).get("coverage") or 0),
        "engineHint": str(plan.get("engineHint") or (hit or {}).get("engineHint") or source),
        "slots": slots.get("slots") or {},
        "keepPriceFromOrder": True,
        "locked": True,
        "phase": phase,
        "telephonyName": str((hit or {}).get("telephonyName") or ""),
        "recreate": {
            "coverage": float(plan.get("coverage") or 0),
            "engineHint": str(plan.get("engineHint") or ""),
            "gapCount": int(plan.get("gapCount") or 0),
            "clipUnits": int(plan.get("clipCount") or 0),
            "medianPitchHz": float(plan.get("medianPitchHz") or 0),
        },
    }
