"""Khớp câu gần nghĩa, ghép slot, chọn clip theo giai đoạn và kết quả thắng."""

from __future__ import annotations

from typing import Any

from control_plane.call_close import fold
from control_plane.call_learn import match_voice_clip
from control_plane.customers import collapse
from control_plane.vi_normalize import normalize_for_match
from control_plane.voice_itn import inverse_text_normalize

_SYNONYM = {
    "dat": "mua",
    "lay": "mua",
    "chot": "mua",
    "ship": "giao",
    "mac": "dat",
    "re": "giam",
}

SUCCESS = {"ordered", "interested", "confirmed"}


def _ngrams(text: str, n: int = 3) -> set[str]:
    blob = fold(text).replace(" ", "")
    if len(blob) < n:
        return {blob} if blob else set()
    return {blob[i : i + n] for i in range(len(blob) - n + 1)}


def semantic_score(left: str, right: str) -> float:
    a = normalize_for_match(left)
    b = normalize_for_match(right)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    ta = set(a.split())
    tb = set(b.split())
    ta = {_SYNONYM.get(tok, tok) for tok in ta}
    tb = {_SYNONYM.get(tok, tok) for tok in tb}
    jacc = len(ta & tb) / max(len(ta | tb), 1)
    ga, gb = _ngrams(a), _ngrams(b)
    gram = len(ga & gb) / max(len(ga | gb), 1)
    return round(0.62 * jacc + 0.38 * gram, 3)


def extract_slots(text: str) -> dict[str, Any]:
    itn = inverse_text_normalize(text)
    folded = fold(text)
    slots: dict[str, Any] = {
        "price": itn.get("money"),
        "quantity": itn.get("quantity"),
        "phone": itn.get("phone") or "",
        "date": itn.get("date") or "",
    }
    if "giao" in folded:
        slots["askDelivery"] = True
    return slots


def fill_slots(template: str, slots: dict[str, Any]) -> str:
    out = template or ""
    mapping = {
        "{price}": str(slots.get("price") or ""),
        "{quantity}": str(slots.get("quantity") or ""),
        "{name}": str(slots.get("name") or ""),
        "{product}": str(slots.get("product") or ""),
        "{address}": str(slots.get("address") or ""),
    }
    for key, value in mapping.items():
        if value:
            out = out.replace(key, value)
    return collapse(out)


def select_clip_semantic(
    clips: list[dict[str, Any]],
    text: str,
    *,
    agent_id: str = "",
    phase: str = "",
    threshold: float = 0.58,
) -> dict[str, Any] | None:
    pool = [clip for clip in clips if clip.get("role") == "agent"]
    if agent_id:
        same = [clip for clip in pool if collapse(str(clip.get("agentId") or "")) == agent_id]
        if same:
            pool = same
    if phase:
        phased = [clip for clip in pool if collapse(str(clip.get("phase") or "")) == phase]
        if phased:
            pool = phased
    won = [clip for clip in pool if str(clip.get("outcome") or "") in SUCCESS]
    ranked_pool = won or pool
    exact = match_voice_clip(ranked_pool, text)
    if exact:
        return exact
    best = None
    best_score = 0.0
    for clip in ranked_pool:
        score = semantic_score(text, str(clip.get("text") or ""))
        quality = int(clip.get("quality") or 0) / 400.0
        score = score + quality
        if score > best_score:
            best_score = score
            best = clip
    if best is not None and best_score >= threshold:
        return best
    return None


def slot_playback_plan(text: str, clip: dict[str, Any] | None, order: dict[str, Any] | None = None) -> dict[str, Any]:
    slots = extract_slots(text)
    order = order or {}
    slots.setdefault("name", order.get("name") or "")
    slots.setdefault("product", order.get("product") or order.get("orderContent") or "")
    if order.get("price") and not slots.get("price"):
        slots["price"] = order.get("price")
    filled = fill_slots(text, slots)
    return {
        "text": filled,
        "slots": slots,
        "clipId": (clip or {}).get("id") or "",
        "mode": "clip" if clip else "tts",
        "keepPriceFromOrder": True,
    }


def speculative_lines(script_rows: list[dict[str, Any]], current_step: str = "") -> list[str]:
    lines: list[str] = []
    for row in script_rows:
        step = collapse(str(row.get("step") or row.get("id") or ""))
        agent = collapse(str(row.get("agentText") or row.get("agent") or ""))
        if not agent:
            continue
        if current_step and step and step != current_step:
            nxt = collapse(str(row.get("branchYes") or row.get("next") or ""))
            if current_step not in {step, nxt}:
                continue
        lines.append(agent)
        if len(lines) >= 3:
            break
    return lines
