"""API bàn gọi: chiến dịch, danh sách, báo cáo, mô phỏng, đơn nháp."""

from __future__ import annotations

import hmac
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Query
from pydantic import BaseModel, Field

from control_plane import db
from control_plane.call_close import detect_line_event, missing_close_fields
from control_plane.call_store import (
    add_dnc,
    add_zoiper_event,
    desk_settings,
    find_customer_id_by_phone,
    get_lead,
    get_order,
    init_db as init_call_db,
    latest_outcomes,
    list_dnc,
    list_followups,
    list_handoffs,
    list_leads,
    list_orders,
    create_script,
    delete_script,
    get_active_script,
    get_recording,
    get_script,
    list_lessons,
    list_playbook,
    list_recordings,
    list_voice_clips,
    list_script_rows,
    list_scripts,
    replace_script_rows,
    set_active_script,
    list_scores,
    list_zoiper_events,
    on_dnc,
    overview_counts,
    save_desk_settings,
    save_order,
    save_shop,
    shop_profile,
    upsert_lead,
)
from control_plane.customers import clean_phone, collapse, ingest_customers, public_customer
from control_plane.desk_engine import (
    apply_lead_outcome,
    campaign_report,
    due_for_call,
    enroll_lead,
    retry_block_reason,
    simulate_script,
    status_label,
)
from control_plane.desk_parse import parse_desk_paste
from control_plane.script_builder import (
    MARKET_SCRIPT_TEMPLATES,
    public_script,
    rows_from_transcript,
    script_to_playbook_rows,
)
from control_plane.settings import settings
from control_plane.zoiper import build_dial_uris, normalize_event_state

router = APIRouter()
LIST_LIMIT = 5000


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
    init_call_db(settings.call_db_path)


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def _customer_map() -> dict[str, dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}
    for row in db.iter_customers(settings.db_path):
        found[str(row.get("id") or "")] = row
    return found


def public_lead(row: dict[str, Any], last_outcome: str = "", lead: dict[str, Any] | None = None) -> dict[str, Any]:
    base = public_customer(row)
    state = lead or {}
    status = str(state.get("status") or ("queued" if not last_outcome else last_outcome) or "new")
    if last_outcome and status in {"new", "queued", ""}:
        status = last_outcome
    settings_row = desk_settings(settings.call_db_path)
    block = retry_block_reason(state, settings_row) if state else ""
    return {
        "id": base.get("id") or "",
        "phone": base.get("phone") or "",
        "name": base.get("name") or "",
        "product": base.get("orderContent") or "",
        "price": base.get("codAmount") or "",
        "missing": missing_close_fields(row),
        "lastOutcome": last_outcome or str(state.get("lastOutcome") or ""),
        "status": status,
        "statusLabel": status_label(status),
        "attempts": int(state.get("attempts") or 0),
        "nextAttemptAt": state.get("nextAttemptAt") or "",
        "blockReason": block,
        "canCall": not missing_close_fields(row) and not block and status not in {"stopped", "interested", "ordered", "declined"},
    }


class ImportBody(BaseModel):
    text: str = Field(default="", max_length=2_000_000)


class SettingsBody(BaseModel):
    maxAttempts: int | None = None
    retryMinutes: int | None = None
    hourStart: int | None = None
    hourEnd: int | None = None
    autoEnroll: bool | None = None
    voiceRegion: str | None = None
    speakAloud: bool | None = None
    bargeIn: bool | None = None
    followupChannel: str | None = None
    dialScheme: str | None = None
    dialPrefix: str | None = None
    sipDomain: str | None = None
    wrapUpSeconds: int | None = None
    dialGapSeconds: int | None = None
    autoDialOnImport: bool | None = None
    zoiperAutoAdvance: bool | None = None
    callMode: str | None = None
    aiListen: bool | None = None
    silenceSeconds: int | None = None
    answerWaitSeconds: int | None = None
    activeScriptId: str | None = None
    agentId: str | None = None


class ScriptRowBody(BaseModel):
    sortOrder: int | None = None
    phase: str = "opening"
    stepKey: str = ""
    intent: str = ""
    agentText: str = ""
    customerReplies: list[str] = Field(default_factory=list)
    branchYes: str = ""
    branchNo: str = ""
    playbookKind: str = ""


class ScriptCreateBody(BaseModel):
    name: str = "Kịch bản mới"
    notes: str = ""
    source: str = ""
    templateId: str = ""
    recordingId: str = ""
    rows: list[ScriptRowBody] = Field(default_factory=list)


class ScriptRowsBody(BaseModel):
    rows: list[ScriptRowBody] = Field(default_factory=list)


class EventBody(BaseModel):
    event: str
    note: str = ""


class PhoneBody(BaseModel):
    phone: str
    reason: str = ""


class SimulateBody(BaseModel):
    customerId: str = ""


class CampaignStartBody(BaseModel):
    text: str = Field(default="", max_length=2_000_000)
    callMode: str | None = None


def _enriched_leads() -> list[dict[str, Any]]:
    outcomes = latest_outcomes(settings.call_db_path)
    stored = {row["customerId"]: row for row in list_leads(settings.call_db_path)}
    desk = desk_settings(settings.call_db_path)
    items: list[dict[str, Any]] = []
    rows = []
    for row in db.iter_customers(settings.db_path):
        phone = clean_phone(row.get("phone"))
        if not phone:
            continue
        if on_dnc(settings.call_db_path, phone):
            continue
        if not collapse(row.get("orderContent")) and not collapse(row.get("codAmount")):
            continue
        rows.append(row)
        if len(rows) >= LIST_LIMIT:
            break
    if desk.get("autoEnroll"):
        for row in rows:
            enroll_lead(settings.call_db_path, row["id"], clean_phone(row.get("phone")))
        stored = {item["customerId"]: item for item in list_leads(settings.call_db_path)}
    for row in rows:
        lead = stored.get(row["id"])
        items.append(public_lead(row, outcomes.get(row["id"], ""), lead))
    items.sort(key=lambda r: (not r["canCall"], r["phone"]))
    return items


@router.get("/v1/desk/leads")
def desk_leads(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    _ready()
    items = _enriched_leads()
    return {"count": len(items), "items": items}


def _import_paste(text: str) -> dict[str, Any]:
    parsed = parse_desk_paste(text)
    if not parsed:
        raise HTTPException(status_code=400, detail="Không đọc được dòng nào. Mỗi dòng: SĐT, tên, sản phẩm, giá.")
    now = utcnow()

    def incoming() -> Any:
        for phone, name, product, price in parsed:
            yield {
                "phone": phone,
                "name": name,
                "orderContent": product,
                "codAmount": price,
            }

    summary, preview = ingest_customers(settings.db_path, incoming(), now)
    desk = desk_settings(settings.call_db_path)
    enrolled = 0
    if desk.get("autoEnroll"):
        phones = {phone for phone, _name, _product, _price in parsed}
        for row in db.iter_customers(settings.db_path):
            phone = clean_phone(row.get("phone"))
            if phone in phones:
                enroll_lead(settings.call_db_path, row["id"], phone)
                enrolled += 1
    return {
        "parsed": len(parsed),
        "enrolled": enrolled,
        "summary": summary,
        "preview": [public_lead(row) for row in preview[:30]],
    }


def _ensure_shop() -> dict[str, str]:
    shop = shop_profile(settings.call_db_path)
    if collapse(shop.get("name")):
        return shop
    return save_shop(settings.call_db_path, "Cửa hàng", str(shop.get("address") or ""))


def _next_due() -> dict[str, Any] | None:
    desk = desk_settings(settings.call_db_path)
    for item in _enriched_leads():
        lead = get_lead(settings.call_db_path, item["id"]) or {
            "status": item["status"],
            "attempts": item["attempts"],
            "nextAttemptAt": item["nextAttemptAt"],
            "phone": item["phone"],
            "product": item["product"],
            "price": item["price"],
        }
        lead = dict(lead)
        lead["product"] = item["product"]
        lead["price"] = item["price"]
        if item["canCall"] and due_for_call(lead, desk):
            return {"customerId": item["id"], "lead": item}
    return None


def _dial_for(customer_id: str, phone: str, name: str) -> dict[str, Any]:
    desk = desk_settings(settings.call_db_path)
    try:
        dial = build_dial_uris(
            phone,
            scheme=str(desk.get("dialScheme") or "zoiper"),
            prefix=str(desk.get("dialPrefix") or ""),
            sip_domain=str(desk.get("sipDomain") or ""),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    dial["customerId"] = customer_id
    dial["name"] = name
    return dial


@router.post("/v1/desk/import")
def desk_import(body: ImportBody, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    _ready()
    return _import_paste(body.text)


@router.get("/v1/desk/research")
def desk_research(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    _ready()
    return {
        "shop": shop_profile(settings.call_db_path),
        "counts": overview_counts(settings.call_db_path),
        "recordings": list_recordings(settings.call_db_path, limit=20),
        "playbook": list_playbook(settings.call_db_path, limit=40),
        "lessons": list_lessons(settings.call_db_path, limit=20),
        "voiceClips": len(list_voice_clips(settings.call_db_path)),
        "scripts": list_scripts(settings.call_db_path, limit=30),
        "activeScript": get_active_script(settings.call_db_path),
        "scores": list_scores(settings.call_db_path, limit=12),
        "handoffs": list_handoffs(settings.call_db_path, limit=8),
        "zoiperEvents": list_zoiper_events(settings.call_db_path, limit=8),
    }


@router.get("/v1/desk/settings")
def desk_get_settings(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    _ready()
    return desk_settings(settings.call_db_path)


@router.put("/v1/desk/settings")
def desk_put_settings(body: SettingsBody, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    _ready()
    patch = {key: value for key, value in body.model_dump().items() if value is not None}
    return save_desk_settings(settings.call_db_path, patch)


@router.get("/v1/desk/report")
def desk_report(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    _ready()
    items = _enriched_leads()
    return {"report": campaign_report(items), "settings": desk_settings(settings.call_db_path)}


@router.post("/v1/desk/leads/{customer_id}/event")
def desk_lead_event(
    customer_id: str,
    body: EventBody,
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    _auth(authorization)
    _ready()
    customers = _customer_map()
    row = customers.get(customer_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Không thấy khách.")
    event = collapse(body.event)
    detected = detect_line_event(body.note or event) or event
    if detected not in {"no_answer", "voicemail", "busy", "callback", "declined"}:
        raise HTTPException(status_code=400, detail="Sự kiện không hợp lệ.")
    phone = clean_phone(row.get("phone"))
    lead = apply_lead_outcome(
        settings.call_db_path,
        customer_id=customer_id,
        phone=phone,
        outcome=detected,
        increment_attempt=True,
    )
    return public_lead(row, detected, lead)


@router.post("/v1/desk/campaign/next")
def desk_next(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    _ready()
    found = _next_due()
    if found is None:
        raise HTTPException(status_code=404, detail="Không còn khách đến hạn gọi.")
    return found


@router.post("/v1/desk/campaign/start")
def desk_campaign_start(
    body: CampaignStartBody,
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    _auth(authorization)
    _ready()
    imported: dict[str, Any] | None = None
    if collapse(body.text):
        imported = _import_paste(body.text)
    if body.callMode:
        save_desk_settings(settings.call_db_path, {"callMode": body.callMode})
    shop = _ensure_shop()
    desk = desk_settings(settings.call_db_path)
    found = _next_due()
    if found is None:
        raise HTTPException(status_code=404, detail="Không còn khách đến hạn gọi.")
    lead = found["lead"]
    dial = None
    if str(desk.get("callMode") or "") != "ai_text":
        dial = _dial_for(found["customerId"], str(lead.get("phone") or ""), str(lead.get("name") or ""))
    return {
        "imported": imported,
        "shop": shop,
        "settings": desk,
        "customerId": found["customerId"],
        "lead": lead,
        "dial": dial,
        "callMode": desk.get("callMode") or "ai_voice",
    }


@router.get("/v1/desk/orders")
def desk_orders(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    _ready()
    items = list_orders(settings.call_db_path)
    return {"count": len(items), "items": items}


@router.post("/v1/desk/orders/{order_id}/confirm")
def desk_confirm_order(order_id: str, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    _ready()
    order = get_order(settings.call_db_path, order_id)
    if order is None:
        raise HTTPException(status_code=404, detail="Không thấy đơn nháp.")
    order["status"] = "confirmed"
    saved = save_order(
        settings.call_db_path,
        {
            "id": order["id"],
            "customerId": order["customerId"],
            "phone": order["phone"],
            "name": order["name"],
            "product": order["product"],
            "price": order["price"],
            "status": "confirmed",
            "sessionId": order["sessionId"],
            "createdAt": order["createdAt"],
        },
    )
    upsert_lead(
        settings.call_db_path,
        order["customerId"],
        order["phone"],
        status="ordered",
        last_outcome="ordered",
    )
    return saved


@router.get("/v1/desk/followups")
def desk_followups(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    _ready()
    items = list_followups(settings.call_db_path)
    return {"count": len(items), "items": items}


@router.get("/v1/desk/handoffs")
def desk_handoffs(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    _ready()
    items = list_handoffs(settings.call_db_path)
    return {"count": len(items), "items": items}


@router.get("/v1/desk/dnc")
def desk_dnc(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    _ready()
    items = list_dnc(settings.call_db_path)
    return {"count": len(items), "items": items}


@router.post("/v1/desk/dnc")
def desk_add_dnc(body: PhoneBody, authorization: str | None = Header(default=None)) -> dict[str, str]:
    _auth(authorization)
    _ready()
    try:
        saved = add_dnc(settings.call_db_path, body.phone, body.reason or "Người vận hành thêm")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    for row in db.iter_customers(settings.db_path):
        if clean_phone(row.get("phone")) == saved["phone"]:
            upsert_lead(settings.call_db_path, row["id"], saved["phone"], status="stopped", last_outcome="stopped")
    return saved


def _token_ok(authorization: str | None, token: str | None) -> None:
    if authorization:
        _auth(authorization)
        return
    accepted = [item for item in (settings.token, settings.page_token) if item]
    if not accepted:
        return
    if token and any(hmac.compare_digest(token, item) for item in accepted if len(token) == len(item)):
        return
    raise HTTPException(status_code=401, detail="unauthorized")


@router.get("/v1/desk/zoiper/dial/{customer_id}")
def desk_zoiper_dial(customer_id: str, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    _ready()
    row = _customer_map().get(customer_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Không thấy khách.")
    return _dial_for(customer_id, str(row.get("phone") or ""), str(row.get("name") or ""))


@router.api_route("/v1/desk/zoiper/event", methods=["GET", "POST"])
def desk_zoiper_event(
    phone: str = Query(default=""),
    state: str = Query(default=""),
    direction: str = Query(default=""),
    token: str | None = Query(default=None),
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    _token_ok(authorization, token)
    _ready()
    cleaned = clean_phone(phone)
    event_state = normalize_event_state(state)
    saved = add_zoiper_event(
        settings.call_db_path,
        cleaned,
        event_state,
        direction,
        f"{phone}|{state}|{direction}",
    )
    customer_id = find_customer_id_by_phone(settings.db_path, cleaned)
    lead = None
    if customer_id and event_state in {"busy", "rejected", "missed"}:
        outcome = "busy" if event_state == "busy" else "no_answer"
        lead = apply_lead_outcome(
            settings.call_db_path,
            customer_id=customer_id,
            phone=cleaned,
            outcome=outcome,
            increment_attempt=True,
        )
    elif customer_id and event_state == "answered":
        lead = upsert_lead(
            settings.call_db_path,
            customer_id,
            cleaned,
            status="calling",
            last_outcome="answered",
        )
    elif customer_id and event_state == "hangup":
        current = get_lead(settings.call_db_path, customer_id) or {}
        status = str(current.get("status") or "")
        last = str(current.get("lastOutcome") or "")
        if status == "calling" and last != "answered":
            lead = apply_lead_outcome(
                settings.call_db_path,
                customer_id=customer_id,
                phone=cleaned,
                outcome="no_answer",
                increment_attempt=True,
            )
        else:
            lead = current or None
    auto_advance = bool(desk_settings(settings.call_db_path).get("zoiperAutoAdvance"))
    terminal = event_state in {"busy", "rejected", "missed", "hangup"}
    return {
        "ok": True,
        "event": saved,
        "customerId": customer_id,
        "lead": lead,
        "answered": event_state == "answered",
        "autoAdvance": auto_advance and terminal,
    }


@router.get("/v1/desk/zoiper/events")
def desk_zoiper_events(
    phone: str = Query(default=""),
    since_id: int = Query(default=0, ge=0),
    limit: int = Query(default=20, ge=1, le=100),
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    _auth(authorization)
    _ready()
    items = list_zoiper_events(settings.call_db_path, limit=limit, phone=phone, since_id=since_id)
    return {"count": len(items), "items": items}


@router.post("/v1/desk/simulate")
def desk_simulate(body: SimulateBody, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    _ready()
    customer: dict[str, Any] | None = None
    if body.customerId:
        customer = _customer_map().get(body.customerId)
    if customer is None:
        leads = _enriched_leads()
        if not leads:
            raise HTTPException(status_code=400, detail="Cần ít nhất một khách để mô phỏng kịch bản.")
        customer = _customer_map().get(leads[0]["id"])
    if customer is None:
        raise HTTPException(status_code=404, detail="Không thấy khách để mô phỏng.")
    desk = desk_settings(settings.call_db_path)
    playbook = list_playbook(settings.call_db_path, limit=20)
    active = get_active_script(settings.call_db_path)
    if active:
        for kind, text in script_to_playbook_rows(active):
            playbook.insert(0, {"kind": kind, "text": text, "source": active.get("id") or ""})
    return simulate_script(
        shop=shop_profile(settings.call_db_path),
        customer=customer,
        playbook=playbook,
        voice_region=str(desk.get("voiceRegion") or ""),
    )


@router.get("/v1/desk/scripts/templates")
def desk_script_templates(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    return {"count": len(MARKET_SCRIPT_TEMPLATES), "items": MARKET_SCRIPT_TEMPLATES}


@router.get("/v1/desk/scripts")
def desk_scripts_list(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    _ready()
    items = list_scripts(settings.call_db_path)
    active = get_active_script(settings.call_db_path)
    return {
        "count": len(items),
        "items": items,
        "activeScriptId": (active or {}).get("id") or desk_settings(settings.call_db_path).get("activeScriptId") or "",
    }


@router.get("/v1/desk/scripts/{script_id}")
def desk_script_get(script_id: str, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    _ready()
    meta = get_script(settings.call_db_path, script_id)
    if meta is None:
        raise HTTPException(status_code=404, detail="Không thấy kịch bản.")
    rows = list_script_rows(settings.call_db_path, script_id)
    return public_script(meta, rows)


@router.post("/v1/desk/scripts")
def desk_script_create(body: ScriptCreateBody, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    _ready()
    rows_payload: list[dict[str, Any]] = [row.model_dump() for row in body.rows]
    source = collapse(body.source)
    name = collapse(body.name) or "Kịch bản mới"
    if body.templateId:
        template = next((item for item in MARKET_SCRIPT_TEMPLATES if item["id"] == body.templateId), None)
        if template is None:
            raise HTTPException(status_code=400, detail="Không thấy mẫu thị trường.")
        name = template.get("name") or name
        source = template.get("source") or source
        rows_payload = list(template.get("rows") or [])
    if body.recordingId:
        recording = get_recording(settings.call_db_path, body.recordingId)
        if recording is None:
            raise HTTPException(status_code=404, detail="Không thấy file ghi âm.")
        extracted = rows_from_transcript(str(recording.get("transcript") or ""), source=body.recordingId)
        if not extracted:
            raise HTTPException(status_code=400, detail="Ghi âm chưa có lời thoại để tách kịch bản.")
        rows_payload = extracted
        source = f"recording:{body.recordingId}"
        if not body.name or body.name == "Kịch bản mới":
            name = f"Từ ghi âm {recording.get('originalName') or body.recordingId[:8]}"
    created = create_script(
        settings.call_db_path,
        name=name,
        source=source,
        notes=body.notes,
        rows=rows_payload,
    )
    return created


@router.put("/v1/desk/scripts/{script_id}/rows")
def desk_script_put_rows(
    script_id: str,
    body: ScriptRowsBody,
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    _auth(authorization)
    _ready()
    if get_script(settings.call_db_path, script_id) is None:
        raise HTTPException(status_code=404, detail="Không thấy kịch bản.")
    rows = replace_script_rows(settings.call_db_path, script_id, [row.model_dump() for row in body.rows])
    meta = get_script(settings.call_db_path, script_id) or {}
    return public_script(meta, rows)


@router.post("/v1/desk/scripts/{script_id}/activate")
def desk_script_activate(script_id: str, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    _ready()
    meta = set_active_script(settings.call_db_path, script_id)
    if meta is None:
        raise HTTPException(status_code=404, detail="Không thấy kịch bản.")
    return meta


@router.delete("/v1/desk/scripts/{script_id}")
def desk_script_delete(script_id: str, authorization: str | None = Header(default=None)) -> dict[str, str]:
    _auth(authorization)
    _ready()
    if not delete_script(settings.call_db_path, script_id):
        raise HTTPException(status_code=404, detail="Không thấy kịch bản.")
    return {"ok": "true"}


@router.post("/v1/desk/recordings/{recording_id}/to-script")
def desk_recording_to_script(
    recording_id: str,
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    _auth(authorization)
    _ready()
    recording = get_recording(settings.call_db_path, recording_id)
    if recording is None:
        raise HTTPException(status_code=404, detail="Không thấy ghi âm.")
    rows = rows_from_transcript(str(recording.get("transcript") or ""), source=recording_id)
    if not rows:
        raise HTTPException(status_code=400, detail="Cần lời thoại (upload file .txt/.vtt hoặc dán transcript).")
    return create_script(
        settings.call_db_path,
        name=f"Từ ghi âm {recording.get('originalName') or recording_id[:8]}",
        source=f"recording:{recording_id}",
        rows=rows,
    )
