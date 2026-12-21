"""API bàn gọi đơn giản: dán bảng khách, danh sách, tổng quan nghiên cứu AI."""

from __future__ import annotations

import hmac
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from control_plane import db
from control_plane.call_close import missing_close_fields
from control_plane.call_store import (
    init_db as init_call_db,
    latest_outcomes,
    list_playbook,
    list_recordings,
    on_dnc,
    overview_counts,
    shop_profile,
)
from control_plane.customers import clean_phone, collapse, ingest_customers, public_customer
from control_plane.desk_parse import parse_desk_paste
from control_plane.settings import settings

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


def public_lead(row: dict[str, Any], last_outcome: str = "") -> dict[str, Any]:
    base = public_customer(row)
    return {
        "id": base.get("id") or "",
        "phone": base.get("phone") or "",
        "name": base.get("name") or "",
        "product": base.get("orderContent") or "",
        "price": base.get("codAmount") or "",
        "missing": missing_close_fields(row),
        "lastOutcome": last_outcome,
    }


class ImportBody(BaseModel):
    text: str = Field(default="", max_length=2_000_000)


@router.get("/v1/desk/leads")
def desk_leads(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    _ready()
    outcomes = latest_outcomes(settings.call_db_path)
    items: list[dict[str, Any]] = []
    for row in db.iter_customers(settings.db_path):
        phone = clean_phone(row.get("phone"))
        if not phone:
            continue
        if on_dnc(settings.call_db_path, phone):
            continue
        if not collapse(row.get("orderContent")) and not collapse(row.get("codAmount")):
            continue
        outcome = outcomes.get(row["id"], "")
        items.append(public_lead(row, outcome))
        if len(items) >= LIST_LIMIT:
            break
    items.sort(key=lambda r: (bool(r["missing"]), r["phone"]))
    return {"count": len(items), "items": items}


@router.post("/v1/desk/import")
def desk_import(body: ImportBody, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    _ready()
    parsed = parse_desk_paste(body.text)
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
    return {
        "parsed": len(parsed),
        "summary": summary,
        "preview": [public_lead(row) for row in preview[:30]],
    }


@router.get("/v1/desk/research")
def desk_research(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    _ready()
    shop = shop_profile(settings.call_db_path)
    counts = overview_counts(settings.call_db_path)
    recordings = list_recordings(settings.call_db_path, limit=20)
    playbook = list_playbook(settings.call_db_path, limit=40)
    return {
        "shop": shop,
        "counts": counts,
        "recordings": recordings,
        "playbook": playbook,
    }