"""Xây kịch bản gọi chốt đơn: bảng lời AI, mẫu khách trả lời, nhánh xử lý."""

from __future__ import annotations

import json
import uuid
from typing import Any

from control_plane.call_close import fold, parse_turns
from control_plane.customers import clean_phone, collapse
SCRIPT_PURPOSES = ("close_order",)
SCRIPT_PHASES = (
    "opening",
    "identity",
    "offer",
    "objection",
    "close",
    "callback",
    "voicemail",
    "handoff",
)
PLAYBOOK_KINDS = ("opening", "identity", "offer", "objection", "close", "callback", "")

# Mẫu tham khảo từ phần mềm telesale / conversation intelligence (Gong, Five9, Convoso…)
MARKET_SCRIPT_TEMPLATES: list[dict[str, Any]] = [
    {
        "id": "tpl-chot-don-co-ban",
        "name": "Chốt đơn cơ bản (P2P)",
        "source": "market:telesale-standard",
        "notes": "Mở → xác nhận đúng người → chốt giá → xử lý từ chối đắt → chuyển người khi cần.",
        "rows": [
            {
                "phase": "opening",
                "stepKey": "greeting",
                "intent": "",
                "agentText": "Dạ, em gọi từ {shop}. Em gọi về {product}, giá {price} đồng. Anh chị {name} nghe máy được không ạ?",
                "customerReplies": ["ừ", "ai đấy", "nói đi"],
                "branchYes": "identity",
                "branchNo": "callback",
                "playbookKind": "opening",
            },
            {
                "phase": "identity",
                "stepKey": "confirm_person",
                "intent": "yes",
                "agentText": "Em xác nhận đúng người ạ?",
                "customerReplies": ["đúng", "phải", "đúng rồi", "không phải"],
                "branchYes": "offer",
                "branchNo": "handoff",
                "playbookKind": "identity",
            },
            {
                "phase": "offer",
                "stepKey": "close_offer",
                "intent": "yes",
                "agentText": "Bên em có {product}, giá {price} đồng. Anh chị có muốn đặt hàng không ạ?",
                "customerReplies": ["được", "đặt", "không mua", "đắt quá"],
                "branchYes": "close",
                "branchNo": "objection",
                "playbookKind": "offer",
            },
            {
                "phase": "objection",
                "stepKey": "price_hold",
                "intent": "price",
                "agentText": "Giá em vừa nói là {price} đồng cho {product}. Em không tự giảm giá. Anh chị vẫn muốn đặt không ạ?",
                "customerReplies": ["đắt quá", "giảm được không", "thôi không lấy"],
                "branchYes": "close",
                "branchNo": "callback",
                "playbookKind": "objection",
            },
            {
                "phase": "close",
                "stepKey": "order_confirm",
                "intent": "order",
                "agentText": "Em ghi nhận anh chị muốn đặt. Em chuyển nhân viên chốt đơn và giao hàng. Anh chị giữ máy giúp em.",
                "customerReplies": ["đặt giúp em", "được đặt", "chốt"],
                "branchYes": "",
                "branchNo": "",
                "playbookKind": "close",
            },
        ],
    },
    {
        "id": "tpl-goi-lai",
        "name": "Khách bận — hẹn gọi lại",
        "source": "market:callback-disposition",
        "notes": "Disposition callback như dialer Convoso / Five9.",
        "rows": [
            {
                "phase": "opening",
                "stepKey": "short_open",
                "intent": "",
                "agentText": "Dạ em gọi từ {shop} về {product}. Anh chị có tiện nghe 30 giây không ạ?",
                "customerReplies": ["đang bận", "gọi lại sau", "mai gọi"],
                "branchYes": "offer",
                "branchNo": "callback",
                "playbookKind": "opening",
            },
            {
                "phase": "callback",
                "stepKey": "schedule_callback",
                "intent": "callback",
                "agentText": "Dạ em ghi nhận, em gọi lại theo giờ anh chị tiện. Xin chào anh chị.",
                "customerReplies": ["chiều gọi lại", "tối gọi"],
                "branchYes": "",
                "branchNo": "",
                "playbookKind": "callback",
            },
        ],
    },
]


def _new_script_id() -> str:
    return uuid.uuid4().hex


def render_script_line(text: str, *, shop: str, customer: dict[str, Any]) -> str:
    name = collapse(customer.get("name")) or "anh chị"
    product = collapse(customer.get("orderContent")) or collapse(customer.get("product")) or "sản phẩm"
    price = collapse(customer.get("codAmount")) or collapse(customer.get("price")) or "0"
    mapping = {
        "{shop}": collapse(shop) or "cửa hàng",
        "{name}": name,
        "{product}": product,
        "{price}": price,
        "{phone}": clean_phone(customer.get("phone")) or "",
    }
    out = collapse(text)
    for key, value in mapping.items():
        out = out.replace(key, value)
    return out


def _normalize_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    cleaned: list[dict[str, Any]] = []
    for index, row in enumerate(rows):
        phase = collapse(row.get("phase") or row.get("stepKey") or "opening").lower()
        if phase not in SCRIPT_PHASES and phase != "handoff":
            phase = "opening"
        replies = row.get("customerReplies") or row.get("customer_replies") or []
        if isinstance(replies, str):
            try:
                replies = json.loads(replies)
            except json.JSONDecodeError:
                replies = [item.strip() for item in replies.split(",") if item.strip()]
        if not isinstance(replies, list):
            replies = []
        cleaned.append(
            {
                "sortOrder": int(row.get("sortOrder") or index + 1),
                "phase": phase,
                "stepKey": collapse(row.get("stepKey") or row.get("step_key") or f"step_{index + 1}")[:40],
                "intent": collapse(row.get("intent") or "")[:40],
                "agentText": collapse(row.get("agentText") or row.get("agent_text") or "")[:1200],
                "customerReplies": [collapse(item)[:240] for item in replies if collapse(item)],
                "branchYes": collapse(row.get("branchYes") or row.get("branch_yes") or "")[:40],
                "branchNo": collapse(row.get("branchNo") or row.get("branch_no") or "")[:40],
                "playbookKind": collapse(row.get("playbookKind") or row.get("playbook_kind") or phase)[:20],
            }
        )
    cleaned.sort(key=lambda item: int(item["sortOrder"]))
    return cleaned


def guess_phase_for_turn(role: str, text: str, index: int) -> str:
    folded = fold(text)
    if role != "agent":
        return "customer"
    if index == 0:
        return "opening"
    if any(word in folded for word in ("xac nhan", "dung nguoi", "dung khong")):
        return "identity"
    if any(word in folded for word in ("gia", "dong", "dat hang", "san pham", "co muon")):
        return "offer"
    if any(word in folded for word in ("khong giam", "dat qua", "gia em")):
        return "objection"
    if any(word in folded for word in ("ghi nhan", "chuyen", "chot")):
        return "close"
    return "offer"


def rows_from_transcript(transcript: str, *, source: str) -> list[dict[str, Any]]:
    turns = parse_turns(transcript)
    if not turns:
        return []
    rows: list[dict[str, Any]] = []
    pending_customer: list[str] = []
    agent_index = 0
    for turn in turns:
        role = turn.get("role") or "unknown"
        text = collapse(turn.get("text"))
        if not text:
            continue
        if role == "customer":
            pending_customer.append(text)
            continue
        if role != "agent":
            continue
        phase = guess_phase_for_turn("agent", text, agent_index)
        agent_index += 1
        rows.append(
            {
                "sortOrder": len(rows) + 1,
                "phase": phase,
                "stepKey": f"from_rec_{len(rows) + 1}",
                "intent": "",
                "agentText": text,
                "customerReplies": list(pending_customer),
                "branchYes": "",
                "branchNo": "",
                "playbookKind": phase if phase in PLAYBOOK_KINDS else "offer",
            }
        )
        pending_customer = []
    if pending_customer and rows:
        last = rows[-1]
        merged = list(last.get("customerReplies") or []) + pending_customer
        last["customerReplies"] = merged
    return rows


def script_to_playbook_rows(script: dict[str, Any]) -> list[tuple[str, str]]:
    lines: list[tuple[str, str]] = []
    for row in script.get("rows") or []:
        kind = collapse(row.get("playbookKind") or row.get("phase") or "close")
        text = collapse(row.get("agentText"))
        if kind in {"opening", "identity", "offer", "objection", "close", "callback"} and text:
            lines.append((kind, text))
        for reply in row.get("customerReplies") or []:
            snippet = collapse(reply)
            if not snippet:
                continue
            bucket = "objection" if kind == "objection" else "close"
            if any(word in fold(snippet) for word in ("khong", "dat qua", "mac")):
                bucket = "objection"
            lines.append((bucket, snippet))
    return lines


def public_script_row(row: dict[str, Any]) -> dict[str, Any]:
    replies = row.get("customerReplies") or []
    if isinstance(replies, str):
        try:
            replies = json.loads(replies)
        except json.JSONDecodeError:
            replies = []
    return {
        "id": int(row.get("id") or 0),
        "sortOrder": int(row.get("sortOrder") or 0),
        "phase": row.get("phase") or "",
        "stepKey": row.get("stepKey") or "",
        "intent": row.get("intent") or "",
        "agentText": row.get("agentText") or "",
        "customerReplies": replies,
        "branchYes": row.get("branchYes") or "",
        "branchNo": row.get("branchNo") or "",
        "playbookKind": row.get("playbookKind") or "",
    }


def public_script(script: dict[str, Any], rows: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "id": script.get("id") or "",
        "name": script.get("name") or "",
        "purpose": script.get("purpose") or "close_order",
        "source": script.get("source") or "",
        "active": bool(script.get("active")),
        "notes": script.get("notes") or "",
        "createdAt": script.get("createdAt") or "",
        "updatedAt": script.get("updatedAt") or "",
        "rows": [public_script_row(row) for row in rows],
    }


def find_script_line(
    rows: list[dict[str, Any]],
    *,
    phase: str,
    step_key: str = "",
) -> dict[str, Any] | None:
    for row in rows:
        if step_key and row.get("stepKey") == step_key:
            return row
    for row in rows:
        if row.get("phase") == phase:
            return row
    return None