"""Chiến dịch gọi chốt đơn: hàng đợi, gọi lại, chấm điểm, mô phỏng, đơn nháp."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from control_plane.call_close import (
    close_candidates,
    fold,
    missing_close_fields,
    objection_candidates,
    reply,
    start_session,
)
from control_plane.call_store import (
    add_playbook_line,
    add_recording,
    desk_settings,
    get_lead,
    list_playbook,
    save_followup,
    save_handoff,
    save_order,
    save_score,
    upsert_lead,
)
from control_plane.customers import clean_phone, collapse

SAIGON = timezone(timedelta(hours=7))
RETRY_OUTCOMES = {"no_answer", "voicemail", "busy", "callback"}
DONE_OUTCOMES = {"interested", "confirmed", "declined", "stopped", "ordered"}
STATUS_LABELS = {
    "new": "Chưa gọi",
    "queued": "Trong hàng đợi",
    "calling": "Đang gọi",
    "no_answer": "Không nghe máy",
    "voicemail": "Hộp thư thoại",
    "busy": "Máy bận",
    "callback": "Hẹn gọi lại",
    "interested": "Muốn đặt",
    "confirmed": "Đã xác nhận",
    "declined": "Từ chối",
    "handoff": "Chuyển người",
    "stopped": "Không gọi nữa",
    "blocked": "Bị chặn",
    "exhausted": "Hết lần gọi",
    "ordered": "Đã lên đơn",
}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def parse_stamp(value: str) -> datetime | None:
    text = collapse(value)
    if not text:
        return None
    try:
        stamp = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp


def status_label(status: str) -> str:
    return STATUS_LABELS.get(status, status or "Chưa gọi")


def enroll_lead(db_path: Any, customer_id: str, phone: str) -> dict[str, Any]:
    existing = get_lead(db_path, customer_id)
    if existing:
        return existing
    return upsert_lead(db_path, customer_id, phone, status="queued")


def retry_block_reason(lead: dict[str, Any] | None, settings: dict[str, Any], now: datetime | None = None) -> str:
    if not lead:
        return ""
    status = str(lead.get("status") or "")
    if status in DONE_OUTCOMES or status == "stopped":
        return "Khách này đã có kết quả cuối, không gọi lại trong chiến dịch."
    attempts = int(lead.get("attempts") or 0)
    max_attempts = int(settings.get("maxAttempts") or 3)
    if attempts >= max_attempts and status in RETRY_OUTCOMES | {"exhausted"}:
        return f"Đã gọi đủ {max_attempts} lần."
    nxt = parse_stamp(str(lead.get("nextAttemptAt") or ""))
    current = now or utcnow()
    if nxt and nxt > current and status in RETRY_OUTCOMES:
        local = nxt.astimezone(SAIGON)
        return f"Chưa đến giờ gọi lại ({local.strftime('%H:%M %d/%m')} giờ Việt Nam)."
    return ""


def schedule_retry(settings: dict[str, Any], now: datetime | None = None) -> str:
    current = now or utcnow()
    minutes = int(settings.get("retryMinutes") or 30)
    return (current + timedelta(minutes=minutes)).isoformat()


def apply_lead_outcome(
    db_path: Any,
    *,
    customer_id: str,
    phone: str,
    outcome: str,
    session_id: str = "",
    increment_attempt: bool = True,
) -> dict[str, Any]:
    settings = desk_settings(db_path)
    lead = get_lead(db_path, customer_id) or enroll_lead(db_path, customer_id, phone)
    attempts = int(lead.get("attempts") or 0) + (1 if increment_attempt else 0)
    status = outcome or str(lead.get("status") or "queued")
    next_at = ""
    if outcome in RETRY_OUTCOMES:
        if attempts >= int(settings.get("maxAttempts") or 3):
            status = "exhausted"
        else:
            next_at = schedule_retry(settings)
    if outcome == "handoff":
        status = "handoff"
    if outcome == "interested":
        status = "interested"
    return upsert_lead(
        db_path,
        customer_id,
        phone,
        status=status,
        attempts=attempts,
        last_outcome=outcome,
        last_session_id=session_id or str(lead.get("lastSessionId") or ""),
        last_attempt_at=utcnow().isoformat(),
        next_attempt_at=next_at,
    )


def handoff_summary(session: dict[str, Any], customer: dict[str, Any]) -> str:
    draft = (session.get("state") or {}).get("draft") or {}
    lines = [
        f"Khách: {collapse(customer.get('name')) or draft.get('name') or 'không tên'}",
        f"SĐT: {clean_phone(customer.get('phone') or session.get('phone'))}",
        f"Sản phẩm: {collapse(customer.get('orderContent')) or draft.get('orderContent')}",
        f"Giá: {collapse(customer.get('codAmount')) or draft.get('codAmount')}",
        f"Kết quả: {session.get('outcome') or 'đang gọi'}",
    ]
    turns = session.get("turns") or []
    customer_lines = [collapse(turn.get("text")) for turn in turns if turn.get("role") == "customer"]
    if customer_lines:
        lines.append("Khách nói: " + " | ".join(customer_lines[-4:]))
    note = collapse((session.get("state") or {}).get("note"))
    if note:
        lines.append("Ghi chú: " + note)
    return "\n".join(lines)


def followup_body(shop_name: str, customer: dict[str, Any], outcome: str) -> str:
    name = collapse(customer.get("name")) or "anh chị"
    product = collapse(customer.get("orderContent"))
    price = collapse(customer.get("codAmount"))
    shop = collapse(shop_name) or "cửa hàng"
    if outcome in {"interested", "confirmed", "ordered"}:
        return (
            f"{shop}: cảm ơn {name}. Đơn {product}, giá {price} đồng đã được ghi nhận. "
            "Nhân viên sẽ liên hệ xác nhận giao hàng."
        )
    if outcome == "callback":
        return f"{shop}: em sẽ gọi lại {name} theo lịch đã hẹn về {product}."
    return f"{shop}: cảm ơn {name} đã nghe máy về {product}."


def score_session(session: dict[str, Any], shop_name: str) -> tuple[int, dict[str, Any]]:
    turns = session.get("turns") or []
    agent_text = " ".join(collapse(turn.get("text")) for turn in turns if turn.get("role") == "agent")
    folded = fold(agent_text)
    draft = (session.get("state") or {}).get("draft") or {}
    checks = {
        "xungCuaHang": fold(shop_name) in folded if shop_name else False,
        "noiSanPham": fold(str(draft.get("orderContent") or "")) in folded if draft.get("orderContent") else False,
        "noiGia": fold(str(draft.get("codAmount") or "")).replace(".", "") in folded.replace(".", "")
        if draft.get("codAmount")
        else False,
        "khongTuGiamGia": "giam gia" not in folded and "bot gia" not in folded,
        "coKetQua": bool(session.get("outcome")),
        "tonTrongDungGoi": session.get("outcome") != "stopped" or "khong goi lai" in folded,
    }
    weights = {
        "xungCuaHang": 20,
        "noiSanPham": 20,
        "noiGia": 20,
        "khongTuGiamGia": 15,
        "coKetQua": 15,
        "tonTrongDungGoi": 10,
    }
    score = sum(weights[key] for key, ok in checks.items() if ok)
    return score, {"checks": checks, "weights": weights}


def transcript_from_session(session: dict[str, Any]) -> str:
    lines: list[str] = []
    for turn in session.get("turns") or []:
        role = "NV" if turn.get("role") == "agent" else "Khách"
        lines.append(f"{role}: {collapse(turn.get('text'))}")
    return "\n".join(lines)


def learn_from_transcript(db_path: Any, transcript: str, source: str, outcome: str) -> None:
    for snippet in objection_candidates(transcript):
        add_playbook_line(db_path, "objection", snippet, source)
    if outcome in {"interested", "confirmed", "ordered"}:
        for snippet in close_candidates(transcript):
            add_playbook_line(db_path, "close", snippet, source)


def finish_session(
    db_path: Any,
    *,
    session: dict[str, Any],
    customer: dict[str, Any],
    shop_name: str,
) -> dict[str, Any]:
    outcome = str(session.get("outcome") or "")
    customer_id = str(customer.get("id") or session.get("customerId") or "")
    phone = clean_phone(customer.get("phone") or session.get("phone"))
    lead = apply_lead_outcome(
        db_path,
        customer_id=customer_id,
        phone=phone,
        outcome=outcome or "handoff",
        session_id=str(session.get("id") or ""),
        increment_attempt=False,
    )
    transcript = transcript_from_session(session)
    recording = add_recording(
        db_path,
        original_name=f"phien-{session.get('id')}.txt",
        stored_name="",
        byte_size=len(transcript.encode("utf-8")),
        transcript=transcript,
        phone=phone,
        purpose="close_order",
    )
    learn_from_transcript(db_path, transcript, str(recording.get("id") or session.get("id") or ""), outcome)
    score, detail = score_session(session, shop_name)
    saved_score = save_score(
        db_path,
        session_id=str(session.get("id") or ""),
        recording_id=str(recording.get("id") or ""),
        score=score,
        detail=detail,
    )
    handoff = None
    if outcome in {"handoff", "interested"}:
        handoff = save_handoff(db_path, str(session.get("id") or ""), customer_id, handoff_summary(session, customer))
    order = None
    followup = None
    settings = desk_settings(db_path)
    if outcome in {"interested", "confirmed"}:
        order = save_order(
            db_path,
            {
                "customerId": customer_id,
                "phone": phone,
                "name": customer.get("name") or "",
                "product": customer.get("orderContent") or "",
                "price": customer.get("codAmount") or "",
                "status": "draft",
                "sessionId": session.get("id") or "",
            },
        )
        followup = save_followup(
            db_path,
            {
                "customerId": customer_id,
                "phone": phone,
                "channel": settings.get("followupChannel") or "sms",
                "body": followup_body(shop_name, customer, outcome),
                "status": "draft",
                "sessionId": session.get("id") or "",
            },
        )
    return {
        "lead": lead,
        "recording": recording,
        "score": saved_score,
        "handoff": handoff,
        "order": order,
        "followup": followup,
    }


def due_for_call(lead: dict[str, Any], settings: dict[str, Any], now: datetime | None = None) -> bool:
    if missing_close_fields(
        {
            "phone": lead.get("phone"),
            "orderContent": lead.get("product") or lead.get("orderContent"),
            "codAmount": lead.get("price") or lead.get("codAmount"),
        }
    ):
        return False
    if retry_block_reason(lead, settings, now):
        return False
    status = str(lead.get("status") or "new")
    return status in {"new", "queued", "no_answer", "voicemail", "busy", "callback", ""}


SIM_SCENARIOS = (
    {"id": "agree", "title": "Khách đồng ý đặt", "replies": ["đúng rồi", "được, đặt giúp em"]},
    {"id": "decline", "title": "Khách từ chối", "replies": ["đúng", "không mua"]},
    {"id": "callback", "title": "Khách hẹn gọi lại", "replies": ["đúng", "gọi lại chiều nay"]},
    {"id": "stop", "title": "Khách bảo đừng gọi", "replies": ["đừng gọi nữa"]},
    {"id": "human", "title": "Khách đòi gặp người", "replies": ["cho gặp nhân viên"]},
    {"id": "price", "title": "Khách chê đắt", "replies": ["đúng", "đắt quá", "thôi không lấy"]},
    {"id": "voicemail", "title": "Hộp thư thoại", "replies": ["hộp thư thoại, hãy để lại lời nhắn"]},
)


def simulate_script(
    *,
    shop: dict[str, Any],
    customer: dict[str, Any],
    playbook: list[dict[str, Any]] | None = None,
    voice_region: str = "",
) -> dict[str, Any]:
    results: list[dict[str, Any]] = []
    for scenario in SIM_SCENARIOS:
        state, opening = start_session(
            shop=shop,
            customer=customer,
            purpose="close_order",
            playbook=playbook,
            voice_region=voice_region,
        )
        turns = [{"role": "agent", "text": opening}]
        for text in scenario["replies"]:
            if state.get("step") == "done":
                break
            turns.append({"role": "customer", "text": text})
            state, line = reply(state, text)
            turns.append({"role": "agent", "text": line})
        results.append(
            {
                "id": scenario["id"],
                "title": scenario["title"],
                "outcome": state.get("outcome") or "",
                "turns": turns,
            }
        )
    expected = {
        "agree": "interested",
        "decline": "declined",
        "callback": "callback",
        "stop": "stopped",
        "human": "handoff",
        "price": "declined",
        "voicemail": "voicemail",
    }
    passed = sum(1 for row in results if row["outcome"] == expected.get(row["id"]))
    return {"passed": passed, "total": len(results), "items": results}


def campaign_report(leads: list[dict[str, Any]]) -> dict[str, Any]:
    counts = {
        "total": len(leads),
        "queued": 0,
        "called": 0,
        "connected": 0,
        "interested": 0,
        "declined": 0,
        "retry": 0,
        "stopped": 0,
        "handoff": 0,
    }
    for lead in leads:
        status = str(lead.get("status") or "new")
        attempts = int(lead.get("attempts") or 0)
        if attempts > 0 or status not in {"new", "queued"}:
            counts["called"] += 1
        if status in {"new", "queued"}:
            counts["queued"] += 1
        if status in {"interested", "confirmed", "declined", "handoff", "ordered", "callback"}:
            counts["connected"] += 1
        if status in {"interested", "confirmed", "ordered"}:
            counts["interested"] += 1
        if status == "declined":
            counts["declined"] += 1
        if status in RETRY_OUTCOMES or status == "exhausted":
            counts["retry"] += 1
        if status == "stopped":
            counts["stopped"] += 1
        if status == "handoff":
            counts["handoff"] += 1
    called = counts["called"] or 0
    counts["conversionRate"] = round((counts["interested"] / called) * 100, 1) if called else 0.0
    return counts
