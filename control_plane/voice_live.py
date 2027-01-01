"""Nghe live: hết lượt nói, im lặng thích ứng, backchannel, ý định từng phần."""

from __future__ import annotations

import os
import platform
from typing import Any

from control_plane.call_close import classify_reply, fold
from control_plane.customers import collapse

_BACKCHANNEL = {"u", "uh", "da", "vang", "ok", "oke", "roi", "the", "ha", "a"}
_INCOMPLETE_TAIL = ("la", "thi", "so", "dia chi", "gom", "va", "nhung", "khoang")
_SLOT_HINT = ("dia chi", "so dien thoai", "may chai", "bao nhieu", "khi nao giao")


def is_backchannel(text: str) -> bool:
    folded = fold(text)
    tokens = folded.split()
    return bool(tokens) and len(tokens) <= 2 and all(tok in _BACKCHANNEL for tok in tokens)


def semantic_end_of_turn(text: str, *, silence_ms: int, asked_slot: str = "") -> dict[str, Any]:
    folded = fold(text)
    incomplete = any(folded.endswith(tail) for tail in _INCOMPLETE_TAIL)
    slot = asked_slot or next((hint for hint in _SLOT_HINT if hint in folded), "")
    need = 1400 if slot else 700
    if incomplete:
        need = max(need, 1600)
    done = (not incomplete) and silence_ms >= need and bool(collapse(text))
    if is_backchannel(text) and silence_ms < 900:
        done = False
    return {
        "endOfTurn": done,
        "incomplete": incomplete,
        "needSilenceMs": need,
        "slot": slot,
        "backchannel": is_backchannel(text),
    }


def adaptive_silence_seconds(agent_prompt: str, default: float = 8.0) -> float:
    folded = fold(agent_prompt)
    if any(hint in folded for hint in _SLOT_HINT) or "dia chi" in folded:
        return max(default, 12.0)
    if folded.endswith("khong") or "duoc khong" in folded:
        return min(default, 6.0)
    return default


def partial_intent(text: str) -> dict[str, Any]:
    intent = classify_reply(text)
    folded = fold(text)
    early = intent in {"stop", "yes", "no", "callback", "human"} or any(
        marker in folded for marker in ("dat giup", "dat luon", "dung goi")
    )
    return {"intent": intent, "actionable": early, "text": collapse(text)}


def should_barge_in(text: str, *, speaking: bool) -> dict[str, Any]:
    if not speaking:
        return {"bargeIn": False, "reason": "not_speaking"}
    if is_backchannel(text):
        return {"bargeIn": False, "reason": "backchannel"}
    if not collapse(text):
        return {"bargeIn": False, "reason": "empty"}
    return {"bargeIn": True, "reason": "customer_speech", "layers": ["media", "logic"]}


def loopback_capability() -> dict[str, Any]:
    system = platform.system().lower()
    wasapi = system == "windows"
    return {
        "os": system,
        "wasapiLoopback": wasapi,
        "hint": (
            "Windows: bắt WASAPI loopback loa đang phát Zoiper."
            if wasapi
            else "Máy này không phải Windows. Live loopback Zoiper chạy trên PC gọi."
        ),
        "envDevice": os.environ.get("GHIAM_LOOPBACK_DEVICE", ""),
    }
