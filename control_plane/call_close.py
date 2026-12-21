"""Hội thoại xác nhận đơn và cổng gọi. AI chỉ đọc đơn đã có, không tự sửa giá hay địa chỉ."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

from control_plane.customers import clean_phone, collapse
from control_plane.vietnam_places import fold_vietnamese

SAIGON = timezone(timedelta(hours=7))
PURPOSES = ("confirm_order", "sales", "close_order")
OUTCOMES = ("confirmed", "declined", "callback", "handoff", "stopped", "blocked", "interested")
AUDIO_SUFFIXES = {".wav", ".mp3", ".m4a", ".ogg", ".aac", ".flac", ".webm"}
TEXT_SUFFIXES = {".txt", ".vtt", ".srt"}

_PHONE_IN_TEXT = re.compile(r"(?:\+?84|0)(?:[\s.\-]?\d){8,10}")
_YES = (
    "dung",
    "dung roi",
    "phai",
    "ok",
    "oke",
    "okay",
    "duoc",
    "vang",
    "da",
    "uh",
    "u",
    "xac nhan",
    "chot",
    "giao di",
    "dong y",
    "chuan",
    "dung vay",
)
_NO = ("khong", "khong phai", "sai", "huy", "thoi", "khong lay", "khong mua", "bo")
_STOP = (
    "dung goi",
    "khong goi nua",
    "dung goi nua",
    "khong goi",
    "go danh sach",
    "dung lam phien",
)
_CALLBACK = ("goi lai", "lat nua", "ban", "dang ban", "chieu goi", "mai goi", "de sau")
_HUMAN = ("nhan vien", "gap nguoi", "nguoi that", "chuyen may", "cho gap", "noi chuyen voi nguoi")
_CANCEL = ("huy don", "huy", "khong lay", "khong mua", "bo don")
_FIX = ("sai", "sua", "doi", "khong dung", "nham", "khong phai")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def parse_time(value: str | None) -> datetime | None:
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


def fold(text: str) -> str:
    return fold_vietnamese(collapse(text))


def redact_phones(text: str) -> str:
    return _PHONE_IN_TEXT.sub("[sdt]", text or "")


def missing_order_fields(customer: dict[str, Any]) -> list[str]:
    missing: list[str] = []
    if not clean_phone(customer.get("phone")):
        missing.append("số điện thoại")
    if not collapse(customer.get("orderContent")):
        missing.append("nội dung đơn")
    if not collapse(customer.get("address")) and not collapse(customer.get("adminAddress")):
        missing.append("địa chỉ")
    if not collapse(customer.get("codAmount")):
        missing.append("tiền thu hộ")
    return missing


def missing_close_fields(customer: dict[str, Any]) -> list[str]:
    missing: list[str] = []
    if not clean_phone(customer.get("phone")):
        missing.append("số điện thoại")
    if not collapse(customer.get("orderContent")):
        missing.append("sản phẩm")
    if not collapse(customer.get("codAmount")):
        missing.append("giá bán")
    return missing


def _close_offer_line(state: dict[str, Any]) -> str:
    draft = state["draft"]
    product = draft["orderContent"]
    price = draft["codAmount"]
    return (
        f"Bên em có {product}, giá {price} đồng. "
        "Anh chị có muốn đặt hàng không ạ?"
    )


def order_address(customer: dict[str, Any]) -> str:
    street = collapse(customer.get("address"))
    admin = collapse(customer.get("adminAddress"))
    if street and admin and admin not in street:
        return street + ", " + admin
    return street or admin


def _has_phrase(folded: str, phrases: tuple[str, ...]) -> bool:
    padded = f" {folded} "
    return any(f" {phrase} " in padded or folded == phrase for phrase in phrases)


def classify_reply(text: str) -> str:
    folded = fold(text)
    if not folded:
        return "empty"
    if _has_phrase(folded, _STOP) or folded in {"dung goi", "khong goi"}:
        return "stop"
    if _has_phrase(folded, _HUMAN):
        return "human"
    if _has_phrase(folded, _CALLBACK):
        return "callback"
    if _has_phrase(folded, _CANCEL):
        return "cancel"
    if _has_phrase(folded, _FIX) and not _has_phrase(folded, _YES):
        return "fix"
    if _has_phrase(folded, _NO) and not _has_phrase(folded, _YES):
        return "no"
    if _has_phrase(folded, _YES):
        return "yes"
    return "other"


def check_call_allowed(
    *,
    purpose: str,
    phone: str,
    now: datetime,
    on_dnc: bool,
    has_sales_consent: bool,
    sales_calls_last_day: int,
    agreed_outside_hours: bool = False,
) -> str:
    """Trả về lý do chặn. Chuỗi rỗng nghĩa là được gọi."""
    if purpose not in PURPOSES:
        return "Mục đích cuộc gọi không hợp lệ."
    cleaned = clean_phone(phone)
    if not cleaned:
        return "Khách chưa có số điện thoại."
    if on_dnc:
        return "Số này đã yêu cầu không gọi."
    if purpose in {"confirm_order", "close_order"}:
        return ""
    if not has_sales_consent:
        return "Cuộc gọi chào bán cần khách đồng ý trước."
    if sales_calls_last_day >= 1:
        return "Mỗi số chỉ được một cuộc gọi chào bán trong 24 giờ."
    local = now.astimezone(SAIGON)
    if not agreed_outside_hours and not (8 <= local.hour < 17):
        return "Cuộc gọi chào bán chỉ trong khung 08:00–17:00 giờ Việt Nam."
    return ""


def _shop_ready(shop: dict[str, Any], purpose: str) -> str:
    if not collapse(shop.get("name")):
        return "Cần nhập tên cửa hàng trước khi gọi."
    if purpose == "sales" and not collapse(shop.get("address")):
        return "Cuộc gọi chào bán cần địa chỉ cửa hàng để xưng ở đầu cuộc gọi."
    if purpose == "close_order":
        return ""
    return ""


def start_session(
    *,
    shop: dict[str, Any],
    customer: dict[str, Any],
    purpose: str,
) -> tuple[dict[str, Any], str]:
    problem = _shop_ready(shop, purpose)
    state: dict[str, Any] = {
        "step": "done",
        "purpose": purpose,
        "outcome": "",
        "shopName": collapse(shop.get("name")),
        "shopAddress": collapse(shop.get("address")),
        "customerId": collapse(customer.get("id")),
        "phone": clean_phone(customer.get("phone")),
        "draft": {
            "name": collapse(customer.get("name")),
            "orderContent": collapse(customer.get("orderContent")),
            "address": order_address(customer),
            "codAmount": collapse(customer.get("codAmount")),
        },
        "note": "",
    }
    if problem:
        state["outcome"] = "blocked"
        state["note"] = problem
        return state, problem
    if purpose == "sales":
        state["step"] = "sales_open"
        line = (
            f"Xin chào, tôi gọi từ {state['shopName']}, địa chỉ {state['shopAddress']}. "
            "Đây là cuộc gọi giới thiệu sản phẩm. Anh chị có muốn nghe không ạ?"
        )
        return state, line
    if purpose == "close_order":
        missing = missing_close_fields(customer)
        if missing:
            state["outcome"] = "handoff"
            state["note"] = "Thiếu " + ", ".join(missing)
            return state, (
                "Khách này chưa đủ thông tin để gọi chốt đơn: "
                + ", ".join(missing)
                + "."
            )
        name = state["draft"]["name"]
        who = f"Anh chị {name}" if name else "Anh chị"
        if name:
            state["step"] = "close_identity"
            line = (
                f"Xin chào, em gọi từ {state['shopName']}. "
                f"Em muốn giới thiệu sản phẩm cho {who}. {who} đúng không ạ?"
            )
        else:
            state["step"] = "close_offer"
            line = (
                f"Xin chào, em gọi từ {state['shopName']}. "
                + _close_offer_line(state)
            )
        return state, line
    missing = missing_order_fields(customer)
    if missing:
        state["outcome"] = "handoff"
        state["note"] = "Thiếu " + ", ".join(missing)
        return state, (
            "Đơn này chưa đủ thông tin để xác nhận tự động: "
            + ", ".join(missing)
            + ". Tôi chuyển người kiểm tra."
        )
    name = state["draft"]["name"]
    who = f"Anh chị {name}" if name else "Anh chị"
    state["step"] = "identity"
    line = (
        f"Xin chào, tôi là trợ lý của {state['shopName']}. "
        "Tôi gọi để xác nhận đơn hàng đã đặt, không giới thiệu thêm sản phẩm. "
        f"{who} đúng không ạ?"
    )
    return state, line


def _order_readback(state: dict[str, Any]) -> str:
    draft = state["draft"]
    return (
        f"Đơn của mình gồm {draft['orderContent']}, "
        f"giao tới {draft['address']}, "
        f"tiền thu hộ {draft['codAmount']}. "
        "Thông tin này đúng để giao hàng không ạ?"
    )


def reply(state: dict[str, Any], text: str) -> tuple[dict[str, Any], str]:
    current = dict(state)
    if current.get("step") == "done":
        return current, "Cuộc gọi này đã kết thúc."
    intent = classify_reply(text)
    if intent == "empty":
        return current, "Anh chị nói giúp tôi được không ạ?"
    if intent == "stop":
        current["step"] = "done"
        current["outcome"] = "stopped"
        current["note"] = collapse(text)
        return current, "Tôi đã ghi nhận. Cửa hàng sẽ không gọi lại số này. Xin chào anh chị."
    if intent == "human":
        current["step"] = "done"
        current["outcome"] = "handoff"
        current["note"] = collapse(text)
        return current, "Tôi chuyển cuộc gọi cho nhân viên. Anh chị giữ máy giúp tôi."
    if intent == "callback":
        current["step"] = "done"
        current["outcome"] = "callback"
        current["note"] = collapse(text)
        return current, "Tôi ghi nhận anh chị muốn được gọi lại. Xin chào anh chị."

    step = current.get("step")
    if step == "sales_open":
        current["step"] = "done"
        if intent == "yes":
            current["outcome"] = "handoff"
            current["note"] = collapse(text)
            return current, "Tôi chuyển nhân viên tư vấn tiếp. Anh chị giữ máy giúp tôi."
        current["outcome"] = "declined"
        current["note"] = collapse(text)
        return current, "Tôi xin phép dừng cuộc gọi. Xin chào anh chị."

    if step == "close_identity":
        if intent == "yes":
            current["step"] = "close_offer"
            return current, _close_offer_line(current)
        if intent in {"no", "fix", "cancel"}:
            current["step"] = "done"
            current["outcome"] = "handoff"
            current["note"] = collapse(text)
            return current, "Em xin phép chuyển nhân viên xác nhận lại người nghe."
        return current, "Anh chị xác nhận giúp em đúng người không ạ?"

    if step == "close_offer":
        if intent == "yes":
            current["step"] = "done"
            current["outcome"] = "interested"
            return current, (
                "Em ghi nhận anh chị muốn đặt. Em chuyển nhân viên chốt đơn và giao hàng. "
                "Anh chị giữ máy giúp em."
            )
        if intent == "callback":
            current["step"] = "done"
            current["outcome"] = "callback"
            current["note"] = collapse(text)
            return current, "Em ghi nhận gọi lại sau. Xin chào anh chị."
        if intent in {"no", "cancel"}:
            current["step"] = "done"
            current["outcome"] = "declined"
            current["note"] = collapse(text)
            return current, "Em cảm ơn anh chị đã nghe. Xin chào anh chị."
        return current, _close_offer_line(current)

    if step == "identity":
        if intent == "yes":
            current["step"] = "confirm"
            return current, _order_readback(current)
        if intent in {"no", "fix", "cancel"}:
            current["step"] = "done"
            current["outcome"] = "handoff"
            current["note"] = collapse(text)
            return current, "Tôi chưa xác nhận đơn. Tôi chuyển nhân viên kiểm tra lại người nhận."
        return current, "Anh chị xác nhận giúp tôi đúng người nhận đơn không ạ?"

    if step == "confirm":
        if intent == "yes":
            current["step"] = "done"
            current["outcome"] = "confirmed"
            return current, "Tôi đã ghi nhận đơn được xác nhận. Cảm ơn anh chị."
        if intent == "cancel":
            current["step"] = "done"
            current["outcome"] = "declined"
            current["note"] = collapse(text)
            return current, "Tôi đã ghi nhận anh chị không nhận đơn này. Xin chào anh chị."
        if intent in {"no", "fix"}:
            current["step"] = "fix_or_cancel"
            return current, "Đơn đang sai chỗ nào ạ? Anh chị muốn hủy đơn, hay để nhân viên sửa giúp?"
        return current, _order_readback(current)

    if step == "fix_or_cancel":
        if intent == "cancel" or intent == "no":
            current["step"] = "done"
            current["outcome"] = "declined"
            current["note"] = collapse(text)
            return current, "Tôi đã ghi nhận anh chị không nhận đơn này. Xin chào anh chị."
        current["step"] = "done"
        current["outcome"] = "handoff"
        current["note"] = collapse(text)
        return current, "Tôi không tự sửa đơn. Tôi chuyển nhân viên nghe lại địa chỉ, hàng và tiền thu hộ."

    current["step"] = "done"
    current["outcome"] = "handoff"
    current["note"] = collapse(text)
    return current, "Tôi chuyển nhân viên xử lý tiếp."


def parse_turns(transcript: str) -> list[dict[str, str]]:
    turns: list[dict[str, str]] = []
    for raw in (transcript or "").splitlines():
        line = collapse(raw)
        if not line:
            continue
        head = fold(line.split(":", 1)[0]) if ":" in line else ""
        role = ""
        body = line
        if head in {"nv", "nhan vien", "shop", "toi"}:
            role = "agent"
            body = collapse(line.split(":", 1)[1])
        elif head in {"khach", "kh"}:
            role = "customer"
            body = collapse(line.split(":", 1)[1])
        if not body:
            continue
        turns.append({"role": role or "unknown", "text": body})
    return turns


def objection_candidates(transcript: str) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()
    markers = ("khong", "dat qua", "mac", "suy nghi", "goi lai", "de xem", "khong can", "de toi hoi")
    for turn in parse_turns(transcript):
        if turn["role"] not in {"customer", "unknown"}:
            continue
        folded = fold(turn["text"])
        if not any(marker in folded for marker in markers):
            continue
        snippet = redact_phones(turn["text"])[:240]
        key = fold(snippet)
        if key in seen:
            continue
        seen.add(key)
        found.append(snippet)
    return found


def sales_window_start(now: datetime) -> str:
    return (now - timedelta(hours=24)).astimezone(timezone.utc).isoformat()
