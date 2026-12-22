"""API gọi xác nhận đơn: hàng đợi từ kho khách, phiên gọi bằng chữ, kho ghi âm."""

from __future__ import annotations

import hmac
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, Form, Header, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from control_plane import db
from control_plane.call_close import (
    AUDIO_SUFFIXES,
    OUTCOMES,
    PURPOSES,
    TEXT_SUFFIXES,
    check_call_allowed,
    missing_order_fields,
    objection_candidates,
    reply,
    sales_window_start,
    start_session,
    utcnow,
)
from control_plane.call_store import (
    add_dnc,
    add_playbook_line,
    add_recording,
    append_reply,
    count_sales_calls_since,
    create_session,
    desk_settings,
    get_active_script,
    get_lead,
    add_lesson,
    add_voice_clip,
    add_voice_audit,
    add_playback_log,
    add_stt_correction,
    add_mos_score,
    save_agent_consent,
    get_agent_consent,
    approve_recording_lessons,
    get_recording,
    get_recording_by_sha,
    get_session,
    delete_recording_clips,
    get_voice_clip,
    get_voice_render,
    list_mos_scores,
    list_voice_renders,
    list_lessons,
    list_pc_research,
    list_voice_clips,
    replace_analysis,
    usable_lessons,
    voice_clip_files,
    has_consent,
    init_db,
    label_recording,
    latest_outcomes,
    list_dnc,
    list_playbook,
    count_recordings,
    list_recordings,
    on_dnc,
    overview_counts,
    record_attempt,
    save_consent,
    save_shop,
    save_transcript,
    shop_profile,
    upsert_lead,
    upsert_voice_render,
    update_session_state,
)
from control_plane.desk_engine import finish_session, retry_block_reason
from control_plane.customers import clean_phone, collapse, public_customer
from control_plane.call_learn import build_recording_analysis, match_voice_clip, voice_rate
from control_plane.script_builder import script_to_playbook_rows
from control_plane.settings import settings
from control_plane.pc_research import ingest_payload, mechanism_catalog, recreate_and_store
from control_plane.vi_normalize import normalize_for_match, normalize_for_speech
from control_plane.voice_bank import select_clip
from control_plane.voice_live import adaptive_silence_seconds, partial_intent, semantic_end_of_turn, should_barge_in
from control_plane.voice_market import (
    attach_line_voice,
    barge_in_cancels,
    build_close_order_pack,
    consent_challenge_phrase,
    export_telephony_8khz,
    gate_reference,
    lock_session_agent,
    market_feature_status,
    maybe_rollback_voice_bank,
    step_to_phase,
    verify_consent_challenge,
)
from control_plane.voice_match import slot_playback_plan
from control_plane.voice_ops import feature_status, handoff_summary, health_report, next_best_line, voicemail_script
from control_plane.voice_recreate import plan_recreation, render_key
from control_plane.voice_stt import stt_available, transcribe_bytes
from control_plane.voice_tts import synthesize_cached, tts_available

router = APIRouter()
QUEUE_LIMIT = 300


def _bearer_matches(authorization: str, token: str) -> bool:
    expected = f"Bearer {token}"
    if len(authorization) != len(expected):
        return False
    return hmac.compare_digest(authorization, expected)


def _auth(authorization: str | None) -> None:
    accepted = [token for token in (settings.token, settings.page_token) if token]
    if not accepted:
        return
    if not authorization or not any(_bearer_matches(authorization, token) for token in accepted):
        raise HTTPException(status_code=401, detail="unauthorized")


def _ready() -> None:
    settings.ensure_dirs()
    db.init_db(settings.db_path)
    init_db(settings.call_db_path)


class ShopBody(BaseModel):
    name: str = ""
    address: str = ""


class SessionBody(BaseModel):
    customerId: str
    purpose: str = "confirm_order"
    agentId: str = ""


class ReplyBody(BaseModel):
    text: str = Field(default="", max_length=1000)


class PhoneBody(BaseModel):
    phone: str
    reason: str = ""
    evidence: str = ""
    purpose: str = "sales"


class TranscriptBody(BaseModel):
    transcript: str = ""
    outcome: str = ""
    skipAnalyze: bool = False


class TtsBody(BaseModel):
    text: str = Field(default="", max_length=1000)
    rate: float = 1.0


class ConsentBody(BaseModel):
    agentId: str
    agreed: bool = True
    scope: str = "clip-and-clone"
    challengeSpoken: str = ""


class GateBody(BaseModel):
    durationSec: float = 0
    snrDb: float = 0
    speakerCount: int = 1
    overlap: bool = False
    role: str = "agent"
    quality: int = 0


class CorrectionBody(BaseModel):
    machine: str = ""
    human: str = ""
    recordingId: str = ""


class MosBody(BaseModel):
    clipId: str = ""
    score: int = 3
    note: str = ""


class LiveMetaBody(BaseModel):
    text: str = ""
    silenceMs: int = 0
    speaking: bool = False
    agentPrompt: str = ""


class RecreateBody(BaseModel):
    text: str = Field(default="", max_length=1000)
    agentId: str = ""
    phase: str = ""
    allowClone: bool = False


class ResearchIngestBody(BaseModel):
    kind: str = "report"
    key: str = ""
    recordingId: str = ""
    sha256: str = ""
    source: str = "pc"
    payload: dict[str, Any] | list[Any] | None = None


def customer_by_id(customer_id: str) -> dict[str, str] | None:
    wanted = collapse(customer_id)
    if not wanted:
        return None
    with db.session(settings.db_path) as conn:
        row = conn.execute(
            """
            SELECT id, name, phone, address, admin_address, order_content, cod_amount,
                   facebook_uid, tiktok_id, created_at, updated_at
            FROM customers WHERE id = ?
            """,
            (wanted,),
        ).fetchone()
    if row is None:
        return None
    return public_customer(db.customer_from_sql_row(row))


@router.get("/v1/calls/overview")
def calls_overview(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    _ready()
    counts = overview_counts(settings.call_db_path)
    queue = _queue_rows()
    counts["queue"] = len(queue)
    counts["telephony"] = "Gọi thật bằng Zoiper trên máy đang mở trang. AI hỗ trợ kịch bản trên bàn gọi."
    return {"shop": shop_profile(settings.call_db_path), "counts": counts}


@router.put("/v1/calls/shop")
def calls_shop(body: ShopBody, authorization: str | None = Header(default=None)) -> dict[str, str]:
    _auth(authorization)
    _ready()
    return save_shop(settings.call_db_path, body.name, body.address)


@router.get("/v1/calls/queue")
def calls_queue(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    _ready()
    items = _queue_rows()
    return {"count": len(items), "items": items}


@router.post("/v1/calls/sessions")
def calls_start(body: SessionBody, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    _ready()
    purpose = body.purpose if body.purpose in PURPOSES else ""
    if not purpose:
        raise HTTPException(status_code=400, detail="Mục đích cuộc gọi không hợp lệ.")
    customer = customer_by_id(body.customerId)
    if customer is None:
        raise HTTPException(status_code=404, detail="Không thấy khách trong kho.")
    phone = clean_phone(customer.get("phone"))
    now = utcnow()
    desk = desk_settings(settings.call_db_path)
    reason = check_call_allowed(
        purpose=purpose,
        phone=phone,
        now=now,
        on_dnc=on_dnc(settings.call_db_path, phone),
        has_sales_consent=has_consent(settings.call_db_path, phone, "sales"),
        sales_calls_last_day=count_sales_calls_since(
            settings.call_db_path, phone, sales_window_start(now)
        ),
        hour_start=int(desk.get("hourStart") or 0),
        hour_end=int(desk.get("hourEnd") or 24),
    )
    if not reason and purpose == "close_order":
        reason = retry_block_reason(get_lead(settings.call_db_path, customer["id"]), desk, now)
    record_attempt(settings.call_db_path, phone, purpose, not reason, reason)
    if reason:
        raise HTTPException(status_code=409, detail=reason)
    shop = shop_profile(settings.call_db_path)
    if purpose == "close_order" and not str(shop.get("name") or "").strip():
        shop = save_shop(settings.call_db_path, "Cửa hàng", str(shop.get("address") or ""))
    playbook = list_playbook(settings.call_db_path, limit=40)
    active_script = get_active_script(settings.call_db_path)
    script_rows = None
    if active_script and purpose == "close_order":
        script_rows = active_script.get("rows") or []
        for kind, text in script_to_playbook_rows(active_script):
            playbook.insert(0, {"kind": kind, "text": text, "source": active_script.get("id") or ""})
    state, opening = start_session(
        shop=shop,
        customer=customer,
        purpose=purpose,
        playbook=playbook,
        voice_region=str(desk.get("voiceRegion") or ""),
        script_rows=script_rows,
        lessons=usable_lessons(settings.call_db_path) if purpose == "close_order" else None,
    )
    if active_script and purpose == "close_order":
        state["scriptId"] = str(active_script.get("id") or "")
    if purpose == "close_order" and state.get("outcome") not in {"blocked", "handoff"}:
        agent_id = collapse(body.agentId or desk.get("agentId") or "")
        consent = get_agent_consent(settings.call_db_path, agent_id) if agent_id else None
        pack = build_close_order_pack(
            shop=shop,
            customer=customer,
            clips=list_voice_clips(settings.call_db_path, limit=5000),
            draft=state.get("draft") or {},
            script_rows=script_rows,
            agent_id=agent_id,
            voice_region=str(desk.get("voiceRegion") or ""),
            db_path=settings.call_db_path,
            voice_dir=_voice_dir(),
            renders_dir=_renders_dir(),
            consent=consent,
            render_now=True,
        )
        state = lock_session_agent(state, str(pack.get("agentId") or agent_id))
        state["voicePack"] = pack
    if state.get("outcome") == "blocked":
        raise HTTPException(status_code=409, detail=opening)
    session = create_session(
        settings.call_db_path,
        customer["id"],
        phone,
        purpose,
        state,
        opening,
    )
    if purpose == "close_order":
        lead = get_lead(settings.call_db_path, customer["id"])
        upsert_lead(
            settings.call_db_path,
            customer["id"],
            phone,
            status="calling",
            attempts=int((lead or {}).get("attempts") or 0) + 1,
            last_session_id=session["id"],
            last_attempt_at=session.get("createdAt") or "",
        )
        if session.get("status") == "done":
            finish_session(
                settings.call_db_path,
                session=session,
                customer=customer,
                shop_name=shop.get("name") or "",
            )
    if state.get("outcome") == "stopped":
        add_dnc(settings.call_db_path, phone, "Khách yêu cầu dừng gọi")
    return _with_voice(session)


@router.get("/v1/calls/sessions/{session_id}")
def calls_session(session_id: str, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    _ready()
    session = get_session(settings.call_db_path, session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Không thấy phiên gọi.")
    return _with_voice(session)


@router.post("/v1/calls/sessions/{session_id}/reply")
def calls_reply(
    session_id: str,
    body: ReplyBody,
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    _auth(authorization)
    _ready()
    session = get_session(settings.call_db_path, session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Không thấy phiên gọi.")
    if session["status"] != "open":
        raise HTTPException(status_code=409, detail="Cuộc gọi này đã kết thúc.")
    state, agent_text = reply(session["state"], body.text)
    saved = append_reply(settings.call_db_path, session_id, body.text, state, agent_text)
    if saved is None:
        raise HTTPException(status_code=404, detail="Không thấy phiên gọi.")
    if state.get("outcome") == "stopped" and session.get("phone"):
        add_dnc(settings.call_db_path, session["phone"], "Khách yêu cầu dừng gọi")
    if saved.get("purpose") == "close_order" and saved.get("status") == "done":
        customer = customer_by_id(str(saved.get("customerId") or "")) or {
            "id": saved.get("customerId") or "",
            "phone": saved.get("phone") or "",
        }
        finish_session(
            settings.call_db_path,
            session=saved,
            customer=customer,
            shop_name=shop_profile(settings.call_db_path).get("name") or "",
        )
    return _with_voice(saved)


@router.get("/v1/calls/recordings/{recording_id}/audio")
def calls_recording_audio(recording_id: str, authorization: str | None = Header(default=None)) -> FileResponse:
    _auth(authorization)
    _ready()
    recording = get_recording(settings.call_db_path, recording_id)
    if recording is None or not recording.get("storedName"):
        raise HTTPException(status_code=404, detail="Không có file nghe được.")
    path = settings.call_audio_dir / str(recording["storedName"])
    if not path.is_file():
        raise HTTPException(status_code=404, detail="File ghi âm không còn trên máy chủ.")
    media = "audio/mpeg"
    suffix = Path(str(recording.get("originalName") or path.name)).suffix.lower()
    if suffix == ".wav":
        media = "audio/wav"
    elif suffix in {".ogg", ".oga"}:
        media = "audio/ogg"
    elif suffix == ".m4a":
        media = "audio/mp4"
    return FileResponse(path, media_type=media, filename=str(recording.get("originalName") or path.name))


@router.get("/v1/calls/recordings")
def calls_recordings(
    authorization: str | None = Header(default=None),
    limit: int = Query(default=200, ge=1, le=20000),
    offset: int = Query(default=0, ge=0, le=200000),
) -> dict[str, Any]:
    _auth(authorization)
    _ready()
    items = list_recordings(settings.call_db_path, limit=limit, offset=offset)
    return {"count": len(items), "total": count_recordings(settings.call_db_path), "offset": offset, "items": items}


@router.post("/v1/calls/recordings")
async def calls_upload_recording(
    file: UploadFile = File(...),
    transcript: str = Form(default=""),
    phone: str = Form(default=""),
    purpose: str = Form(default=""),
    source: str = Form(default=""),
    sha256: str = Form(default=""),
    skipAnalyze: str = Form(default=""),
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    _auth(authorization)
    _ready()
    original = Path(file.filename or "ghi-am").name
    suffix = Path(original).suffix.lower()
    if suffix not in AUDIO_SUFFIXES and suffix not in TEXT_SUFFIXES:
        raise HTTPException(status_code=400, detail="Chỉ nhận file ghi âm hoặc file văn bản cuộc gọi.")
    payload = await file.read()
    pc_push = collapse(source).lower() == "pc" or _flag(skipAnalyze)
    digest = collapse(sha256)
    if digest:
        existing = get_recording_by_sha(settings.call_db_path, digest)
        if existing:
            return existing
    stored_name = ""
    text = transcript or ""
    if suffix in TEXT_SUFFIXES:
        text = text or payload.decode("utf-8", errors="replace")
    else:
        stored_name = f"{uuid.uuid4().hex}{suffix}"
        dest = settings.call_audio_dir / stored_name
        dest.write_bytes(payload)
    recording = add_recording(
        settings.call_db_path,
        original_name=original,
        stored_name=stored_name,
        byte_size=len(payload),
        transcript=text,
        phone=phone,
        purpose=purpose,
        sha256=digest,
    )
    _collect_objections(recording)
    if collapse(str(recording.get("transcript") or "")) and not pc_push:
        _analyze_recording(str(recording.get("id") or ""))
    return recording


@router.post("/v1/calls/recordings/{recording_id}/transcript")
def calls_save_transcript(
    recording_id: str,
    body: TranscriptBody,
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    _auth(authorization)
    _ready()
    recording = save_transcript(settings.call_db_path, recording_id, body.transcript)
    if recording is None:
        raise HTTPException(status_code=404, detail="Không thấy ghi âm.")
    if body.outcome:
        if body.outcome not in OUTCOMES:
            raise HTTPException(status_code=400, detail="Kết quả cuộc gọi không hợp lệ.")
        recording = label_recording(settings.call_db_path, recording_id, body.outcome) or recording
    _collect_objections(recording)
    if not body.skipAnalyze:
        _analyze_recording(recording_id)
    return get_recording(settings.call_db_path, recording_id) or recording


@router.get("/v1/calls/playbook")
def calls_playbook(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    _ready()
    items = list_playbook(settings.call_db_path)
    return {"count": len(items), "items": items}


@router.get("/v1/calls/dnc")
def calls_dnc(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    _ready()
    items = list_dnc(settings.call_db_path)
    return {"count": len(items), "items": items}


@router.post("/v1/calls/dnc")
def calls_add_dnc(body: PhoneBody, authorization: str | None = Header(default=None)) -> dict[str, str]:
    _auth(authorization)
    _ready()
    try:
        return add_dnc(settings.call_db_path, body.phone, body.reason or "Người vận hành thêm")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/v1/calls/consents")
def calls_consent(body: PhoneBody, authorization: str | None = Header(default=None)) -> dict[str, str]:
    _auth(authorization)
    _ready()
    try:
        return save_consent(settings.call_db_path, body.phone, body.purpose or "sales", body.evidence)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _queue_rows() -> list[dict[str, Any]]:
    outcomes = latest_outcomes(settings.call_db_path)
    items: list[dict[str, Any]] = []
    for row in db.iter_customers(settings.db_path):
        phone = clean_phone(row.get("phone"))
        if not phone or not collapse(row.get("orderContent")):
            continue
        if on_dnc(settings.call_db_path, phone):
            continue
        outcome = outcomes.get(row["id"], "")
        if outcome == "confirmed":
            continue
        public = public_customer(row)
        public["missing"] = missing_order_fields(row)
        public["lastOutcome"] = outcome
        items.append(public)
        if len(items) >= QUEUE_LIMIT:
            break
    return items


def _voice_dir() -> Path:
    folder = settings.call_audio_dir / "voice"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _renders_dir() -> Path:
    folder = settings.call_audio_dir / "renders"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _flag(value: str | bool | None) -> bool:
    if isinstance(value, bool):
        return value
    return collapse(str(value or "")).lower() in {"1", "true", "yes", "pc"}


def _with_voice(session: dict[str, Any] | None) -> dict[str, Any]:
    payload = dict(session or {})
    turns = payload.get("turns") or []
    last = turns[-1] if turns else {}
    text = str(last.get("text") or "") if last.get("role") == "agent" else ""
    clips = list_voice_clips(settings.call_db_path, limit=5000)
    state = dict(payload.get("state") or {})
    desk = desk_settings(settings.call_db_path)
    agent_id = collapse(state.get("agentId") or desk.get("agentId") or "")
    purpose = str(payload.get("purpose") or "")
    draft = dict(state.get("draft") or {})
    pack = state.get("voicePack") if isinstance(state.get("voicePack"), dict) else None
    tts = tts_available()
    consent = get_agent_consent(settings.call_db_path, agent_id) if agent_id else None
    phase = step_to_phase(str(state.get("step") or ""))
    bound: dict[str, Any] = {}
    if text:
        bound = attach_line_voice(
            text,
            pack,
            clips=clips,
            agent_id=agent_id,
            phase=phase if purpose == "close_order" else "",
            order=draft,
            db_path=settings.call_db_path,
            voice_dir=_voice_dir(),
            renders_dir=_renders_dir(),
            consent=consent,
            tts_ready=bool(tts.get("available")),
        )
    matched = select_clip(clips, text, agent_id=agent_id, phase=phase) if text else None
    if matched is None and text:
        matched = match_voice_clip(clips, text)
    rate = voice_rate(clips)
    plan = slot_playback_plan(text, matched, draft)
    recreate = bound.get("recreate") or (plan_recreation(text, clips, agent_id=agent_id, phase=phase) if text else {})
    render_id = str(bound.get("renderId") or "")
    source = str(bound.get("source") or ("clip" if matched else ("tts-local" if tts.get("available") else "tts")))
    payload["voice"] = {
        "clipId": str(bound.get("clipId") or (matched or {}).get("id") or ""),
        "rate": rate,
        "source": source,
        "clipCount": len(clips),
        "ttsText": normalize_for_speech(str(bound.get("text") or plan.get("text") or text)) if text else "",
        "ttsReady": bool(tts.get("available")),
        "slots": bound.get("slots") or plan.get("slots") or {},
        "keepPriceFromOrder": True,
        "renderId": render_id,
        "agentId": agent_id or str(bound.get("agentId") or ""),
        "locked": bool(state.get("voiceLocked") or bound.get("locked")),
        "telephonyName": str(bound.get("telephonyName") or ""),
        "pack": {
            "orderKey": str((pack or {}).get("orderKey") or ""),
            "lineCount": int((pack or {}).get("lineCount") or 0),
            "rendered": int((pack or {}).get("rendered") or 0),
            "purpose": str((pack or {}).get("purpose") or purpose),
        },
        "recreate": {
            "coverage": float((recreate or {}).get("coverage") or 0),
            "engineHint": str((recreate or {}).get("engineHint") or ""),
            "gapCount": int((recreate or {}).get("gapCount") or 0),
            "clipUnits": int((recreate or {}).get("clipUnits") or (recreate or {}).get("clipCount") or 0),
            "medianPitchHz": float((recreate or {}).get("medianPitchHz") or 0),
        },
        "bargeIn": barge_in_cancels(speaking=True, customer_speech=True),
    }
    try:
        add_playback_log(
            settings.call_db_path,
            session_id=str(payload.get("id") or ""),
            source=str(payload["voice"]["source"]),
            clip_id=str(payload["voice"]["clipId"]),
            text=text,
        )
    except Exception:
        pass
    state = dict(payload.get("state") or {})
    state.pop("lessons", None)
    payload["state"] = state
    return payload


def _analyze_recording(recording_id: str) -> dict[str, Any]:
    recording = get_recording(settings.call_db_path, recording_id)
    if recording is None:
        raise HTTPException(status_code=404, detail="Không thấy ghi âm.")
    for stored in voice_clip_files(settings.call_db_path, recording_id):
        path = _voice_dir() / stored
        if path.is_file() and path.parent == _voice_dir():
            path.unlink()
    audio_path = None
    if recording.get("storedName"):
        candidate = settings.call_audio_dir / str(recording["storedName"])
        if candidate.is_file():
            audio_path = candidate
    built = build_recording_analysis(
        recording_id=recording_id,
        transcript=str(recording.get("transcript") or ""),
        outcome=str(recording.get("outcome") or ""),
        audio_path=audio_path,
        voice_dir=_voice_dir(),
    )
    quality = built["quality"]
    replace_analysis(
        settings.call_db_path,
        recording_id,
        quality=int(quality.get("score") or 0),
        status=str(built.get("status") or "needs_review"),
        outcome=str(recording.get("outcome") or ""),
        aligned=bool(built.get("aligned")),
        notes=list(quality.get("notes") or []),
        turns=list(built.get("turns") or []),
    )
    saved_lessons = [add_lesson(settings.call_db_path, lesson) for lesson in built.get("lessons") or []]
    saved_clips = [add_voice_clip(settings.call_db_path, clip) for clip in built.get("clips") or []]
    for lesson in saved_lessons:
        kind = str(lesson.get("kind") or "")
        text = str(lesson.get("agentText") or "")
        if lesson.get("status") in {"ready", "approved"} and text and kind != "customer":
            add_playbook_line(
                settings.call_db_path,
                "objection" if kind == "objection" else "close",
                text,
                recording_id,
            )
    return {
        "recordingId": recording_id,
        "quality": quality,
        "status": built.get("status"),
        "aligned": built.get("aligned"),
        "lessons": saved_lessons,
        "clips": saved_clips,
        "segmentCount": built.get("segmentCount") or 0,
    }


@router.post("/v1/calls/recordings/{recording_id}/analyze")
def calls_analyze_recording(recording_id: str, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    _ready()
    return _analyze_recording(recording_id)


@router.post("/v1/calls/recordings/analyze-all")
def calls_analyze_all(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    _ready()
    items = []
    for recording in list_recordings(settings.call_db_path, limit=200):
        items.append(_analyze_recording(str(recording.get("id") or "")))
    return {"count": len(items), "items": items}


@router.post("/v1/calls/recordings/{recording_id}/lessons/approve")
def calls_approve_lessons(recording_id: str, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    _ready()
    if get_recording(settings.call_db_path, recording_id) is None:
        raise HTTPException(status_code=404, detail="Không thấy ghi âm.")
    changed = approve_recording_lessons(settings.call_db_path, recording_id)
    return {"recordingId": recording_id, "approved": changed, "lessons": list_lessons(settings.call_db_path, limit=40)}


@router.get("/v1/calls/lessons")
def calls_lessons(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    _ready()
    items = list_lessons(settings.call_db_path, limit=80)
    clips = list_voice_clips(settings.call_db_path, limit=40)
    return {
        "count": len(items),
        "items": items,
        "voice": {"clipCount": len(list_voice_clips(settings.call_db_path)), "rate": voice_rate(clips), "clips": clips},
    }


@router.post("/v1/calls/recordings/{recording_id}/voice-clips/reset")
def calls_reset_voice_clips(recording_id: str, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    _ready()
    if get_recording(settings.call_db_path, recording_id) is None:
        raise HTTPException(status_code=404, detail="Không thấy ghi âm.")
    removed = 0
    for stored in delete_recording_clips(settings.call_db_path, recording_id):
        path = _voice_dir() / stored
        if path.is_file() and path.parent == _voice_dir():
            path.unlink()
            removed += 1
    return {"recordingId": recording_id, "removed": removed}


@router.post("/v1/calls/recordings/{recording_id}/voice-clips")
async def calls_upload_voice_clip(
    recording_id: str,
    file: UploadFile = File(...),
    text: str = Form(default=""),
    start: float = Form(default=0),
    end: float = Form(default=0),
    duration: float = Form(default=0),
    outcome: str = Form(default=""),
    agentId: str = Form(default=""),
    quality: int = Form(default=0),
    phase: str = Form(default=""),
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    _auth(authorization)
    _ready()
    if get_recording(settings.call_db_path, recording_id) is None:
        raise HTTPException(status_code=404, detail="Không thấy ghi âm.")
    payload = await file.read()
    if len(payload) < 100:
        raise HTTPException(status_code=400, detail="Đoạn giọng quá nhỏ.")
    stored = f"{uuid.uuid4().hex}.wav"
    dest = _voice_dir() / stored
    dest.write_bytes(payload)
    clip = add_voice_clip(
        settings.call_db_path,
        {
            "recordingId": recording_id,
            "role": "agent",
            "text": text,
            "storedName": stored,
            "start": start,
            "end": end,
            "duration": duration or max(0.0, end - start),
            "outcome": outcome,
            "agentId": agentId,
            "quality": quality,
            "phase": phase,
        },
    )
    return clip


@router.get("/v1/calls/voice/status")
def calls_voice_status(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    _ready()
    clips = list_voice_clips(settings.call_db_path, limit=5000)
    return {
        "stt": stt_available(),
        "tts": tts_available(),
        "clipCount": len(clips),
        "rate": voice_rate(clips),
        "health": health_report(disk_path=settings.call_audio_dir, clip_count=len(clips)),
        "features": feature_status()["count"],
    }


@router.get("/v1/calls/voice/features")
def calls_voice_features(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    _ready()
    status = feature_status()
    market = market_feature_status()
    return {**status, "market": market}


@router.get("/v1/calls/voice/market")
def calls_voice_market(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    _ready()
    return market_feature_status()


@router.post("/v1/calls/voice/gate")
def calls_voice_gate(body: GateBody, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    _ready()
    return gate_reference(
        duration_sec=body.durationSec,
        snr_db=body.snrDb,
        speaker_count=body.speakerCount,
        overlap=body.overlap,
        role=body.role,
        quality=body.quality,
    )


@router.get("/v1/calls/voice/mechanisms")
def calls_voice_mechanisms(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    _ready()
    catalog = mechanism_catalog()
    stored = list_pc_research(settings.call_db_path, kind="mechanisms", limit=5)
    return {**catalog, "stored": bool(stored), "permanent": True, "pcRole": "read-and-analyze", "vpsRole": "permanent-store"}


@router.post("/v1/calls/pc-research")
def calls_pc_research_ingest(body: ResearchIngestBody, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    _ready()
    payload = body.payload
    if payload is None:
        raise HTTPException(status_code=400, detail="Thiếu payload nghiên cứu từ PC.")
    return ingest_payload(
        settings.call_db_path,
        {
            "kind": body.kind,
            "key": body.key,
            "recordingId": body.recordingId,
            "sha256": body.sha256,
            "payload": payload,
        },
        source=body.source or "pc",
    )


@router.get("/v1/calls/pc-research")
def calls_pc_research_list(
    kind: str = "",
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    _auth(authorization)
    _ready()
    items = list_pc_research(settings.call_db_path, kind=kind, limit=300)
    return {"count": len(items), "items": items, "mechanisms": mechanism_catalog()["count"]}


@router.post("/v1/calls/voice/recreate")
def calls_voice_recreate(body: RecreateBody, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    _ready()
    text = collapse(body.text)
    if not text:
        raise HTTPException(status_code=400, detail="Thiếu câu cần tái tạo.")
    clips = list_voice_clips(settings.call_db_path, limit=5000)
    consent = get_agent_consent(settings.call_db_path, body.agentId) if body.agentId else None
    built = recreate_and_store(
        settings.call_db_path,
        _voice_dir(),
        _renders_dir(),
        text=text,
        clips=clips,
        agent_id=body.agentId,
        phase=body.phase,
        consent=consent,
        allow_clone=body.allowClone,
    )
    if not built.get("ok"):
        raise HTTPException(status_code=503, detail="Chưa tái tạo được giọng. Cần clip NV trên VPS hoặc TTS trên PC.")
    return built


@router.post("/v1/calls/voice/renders")
async def calls_upload_render(
    file: UploadFile = File(...),
    text: str = Form(default=""),
    agentId: str = Form(default=""),
    engine: str = Form(default=""),
    coverage: float = Form(default=0),
    pitchHz: float = Form(default=0),
    rate: float = Form(default=1),
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    _auth(authorization)
    _ready()
    payload = await file.read()
    if len(payload) < 100:
        raise HTTPException(status_code=400, detail="File giọng tái tạo quá nhỏ.")
    spoken = collapse(text)
    if not spoken:
        raise HTTPException(status_code=400, detail="Thiếu câu của file render.")
    key = render_key(spoken, agentId)
    dest = _renders_dir() / f"{key}.wav"
    dest.write_bytes(payload)
    record = upsert_voice_render(
        settings.call_db_path,
        text_norm=normalize_for_match(spoken),
        agent_id=agentId,
        stored_name=dest.name,
        engine=engine or "pc",
        coverage=coverage,
        pitch_hz=pitchHz,
        rate=rate,
        sha256="",
    )
    add_voice_audit(settings.call_db_path, "render", dest.name)
    return record


@router.get("/v1/calls/voice/renders/{render_id}/audio")
def calls_render_audio(render_id: str, authorization: str | None = Header(default=None)) -> FileResponse:
    _auth(authorization)
    _ready()
    render = get_voice_render(settings.call_db_path, render_id)
    if render is None or not render.get("storedName"):
        raise HTTPException(status_code=404, detail="Không thấy câu đã tái tạo.")
    path = _renders_dir() / Path(str(render["storedName"])).name
    if not path.is_file() or path.parent != _renders_dir():
        raise HTTPException(status_code=404, detail="File tái tạo không còn trên VPS.")
    return FileResponse(path, media_type="audio/wav", filename=path.name)


@router.get("/v1/calls/voice/renders/{render_id}/telephony")
def calls_render_telephony(render_id: str, authorization: str | None = Header(default=None)) -> FileResponse:
    _auth(authorization)
    _ready()
    render = get_voice_render(settings.call_db_path, render_id)
    if render is None or not render.get("storedName"):
        raise HTTPException(status_code=404, detail="Không thấy câu đã tái tạo.")
    src = _renders_dir() / Path(str(render["storedName"])).name
    if not src.is_file() or src.parent != _renders_dir():
        raise HTTPException(status_code=404, detail="File tái tạo không còn trên VPS.")
    dest = src.with_name(src.stem + "-8k.wav")
    if not dest.is_file():
        if not export_telephony_8khz(src, dest):
            raise HTTPException(status_code=503, detail="Chưa xuất được bản 8 kHz. Cần ffmpeg trên máy.")
    return FileResponse(dest, media_type="audio/wav", filename=dest.name)


@router.get("/v1/calls/voice/renders")
def calls_list_renders(
    orderKey: str = "",
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    _auth(authorization)
    _ready()
    items = list_voice_renders(settings.call_db_path, order_key=orderKey)
    return {"count": len(items), "items": items}


@router.post("/v1/calls/sessions/{session_id}/voice-pack")
def calls_session_voice_pack(session_id: str, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    _ready()
    session = get_session(settings.call_db_path, session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Không thấy phiên gọi.")
    if session.get("purpose") != "close_order":
        raise HTTPException(status_code=409, detail="Chỉ gắn giọng tái tạo cho cuộc chốt đơn mới.")
    customer = customer_by_id(str(session.get("customerId") or ""))
    if customer is None:
        raise HTTPException(status_code=404, detail="Không thấy khách của phiên gọi.")
    state = dict(session.get("state") or {})
    desk = desk_settings(settings.call_db_path)
    agent_id = collapse(state.get("agentId") or desk.get("agentId") or "")
    consent = get_agent_consent(settings.call_db_path, agent_id) if agent_id else None
    pack = build_close_order_pack(
        shop=shop_profile(settings.call_db_path),
        customer=customer,
        clips=list_voice_clips(settings.call_db_path, limit=5000),
        draft=state.get("draft") or {},
        script_rows=(get_active_script(settings.call_db_path) or {}).get("rows"),
        agent_id=agent_id,
        voice_region=str(desk.get("voiceRegion") or ""),
        db_path=settings.call_db_path,
        voice_dir=_voice_dir(),
        renders_dir=_renders_dir(),
        consent=consent,
        render_now=True,
    )
    state = lock_session_agent(state, str(pack.get("agentId") or agent_id))
    state["voicePack"] = pack
    saved = update_session_state(settings.call_db_path, session_id, state)
    return _with_voice(saved)


@router.get("/v1/calls/voice/health")
def calls_voice_health(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    _ready()
    clips = list_voice_clips(settings.call_db_path, limit=5000)
    return health_report(disk_path=settings.call_audio_dir, clip_count=len(clips))


@router.post("/v1/calls/voice/consent")
def calls_voice_consent(body: ConsentBody, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    _ready()
    phrase = consent_challenge_phrase()
    spoken = collapse(body.challengeSpoken)
    challenge_ok = verify_consent_challenge(spoken) if spoken else False
    if body.agreed and spoken and not challenge_ok:
        raise HTTPException(status_code=400, detail="Câu xác nhận consent chưa đủ. NV phải đọc câu cửa hàng đưa.")
    saved = save_agent_consent(
        settings.call_db_path,
        body.agentId,
        agreed=body.agreed,
        scope=body.scope,
        challenge_phrase=phrase if spoken else "",
        challenge_ok=challenge_ok,
    )
    add_voice_audit(settings.call_db_path, "consent", f"{body.agentId}:{body.agreed}:challenge={challenge_ok}")
    return {**saved, "challengePhrase": phrase, "challengeOk": challenge_ok}


@router.post("/v1/calls/voice/corrections")
def calls_voice_correction(body: CorrectionBody, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    _ready()
    return add_stt_correction(settings.call_db_path, body.machine, body.human, body.recordingId)


@router.post("/v1/calls/voice/mos")
def calls_voice_mos(body: MosBody, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    _ready()
    saved = add_mos_score(settings.call_db_path, body.clipId, body.score, body.note)
    scores = list_mos_scores(settings.call_db_path, clip_id=body.clipId)
    rollback = maybe_rollback_voice_bank(settings.call_audio_dir / "voice-bank.json", scores)
    return {**saved, "rollback": rollback}


@router.get("/v1/calls/voice/next-line")
def calls_next_line(
    intent: str = "other",
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    _auth(authorization)
    _ready()
    playbook = list_playbook(settings.call_db_path)
    line = next_best_line(intent=intent, playbook=playbook)
    return {"line": line, "intent": intent}


@router.post("/v1/calls/voice/live-meta")
def calls_live_meta(body: LiveMetaBody, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    _ready()
    eot = semantic_end_of_turn(body.text, silence_ms=body.silenceMs, asked_slot=body.agentPrompt)
    barge = should_barge_in(body.text, speaking=body.speaking)
    intent = partial_intent(body.text)
    return {
        "endOfTurn": eot,
        "bargeIn": barge,
        "intent": intent,
        "silenceSeconds": adaptive_silence_seconds(body.agentPrompt),
        "nextLine": next_best_line(intent=str(intent.get("intent") or "other"), playbook=list_playbook(settings.call_db_path)),
        "handoff": handoff_summary([], ""),
        "voicemail": voicemail_script(shop_profile(settings.call_db_path).get("name") or "", "", ""),
    }


@router.post("/v1/calls/tts")
def calls_tts(body: TtsBody, authorization: str | None = Header(default=None)) -> FileResponse:
    _auth(authorization)
    _ready()
    text = collapse(body.text)
    if not text:
        raise HTTPException(status_code=400, detail="Thiếu câu cần đọc.")
    cache = settings.call_audio_dir / "tts"
    built = synthesize_cached(text, cache, rate=float(body.rate or 1.0))
    path = Path(str(built.get("path") or ""))
    if not built.get("ok") or not path.is_file():
        raise HTTPException(status_code=503, detail="Chưa có TTS local. Cài sherpa-onnx hoặc piper trên PC.")
    return FileResponse(path, media_type="audio/wav", filename=path.name)


@router.post("/v1/calls/listen")
async def calls_listen(
    file: UploadFile = File(...),
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    _auth(authorization)
    _ready()
    payload = await file.read()
    suffix = Path(file.filename or "nghe.wav").suffix.lower() or ".wav"
    result = transcribe_bytes(payload, suffix=suffix, use_gpu=True)
    if not result:
        raise HTTPException(status_code=503, detail="Chưa có STT local. Cài faster-whisper trên PC.")
    text = collapse(str(result.get("text") or ""))
    confidence = float(result.get("confidence") or 0)
    return {
        "text": text,
        "confidence": confidence,
        "needsConfirm": confidence < 0.55 or bool(result.get("needsReview")),
        "engine": result.get("engine") or "",
        "words": result.get("words") or [],
        "itn": result.get("itn") or {},
        "intent": partial_intent(text),
        "endOfTurn": semantic_end_of_turn(text, silence_ms=800),
    }


@router.get("/v1/calls/voice/clips/{clip_id}/audio")
def calls_voice_clip_audio(clip_id: str, authorization: str | None = Header(default=None)) -> FileResponse:
    _auth(authorization)
    _ready()
    clip = get_voice_clip(settings.call_db_path, clip_id)
    if clip is None or clip.get("role") != "agent" or not clip.get("storedName"):
        raise HTTPException(status_code=404, detail="Không thấy đoạn giọng nhân viên.")
    path = _voice_dir() / str(clip["storedName"])
    if not path.is_file() or path.parent != _voice_dir():
        raise HTTPException(status_code=404, detail="Đoạn giọng không còn trên máy chủ.")
    return FileResponse(path, media_type="audio/wav", filename=path.name)


def _collect_objections(recording: dict[str, Any]) -> None:
    transcript = str(recording.get("transcript") or "")
    if not collapse(transcript):
        return
    for snippet in objection_candidates(transcript):
        add_playbook_line(settings.call_db_path, "objection", snippet, recording.get("id") or "")
