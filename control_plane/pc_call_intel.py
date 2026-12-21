"""Chấm cuộc gọi, chủ đề phản đối, tín hiệu mua, và nhận diện cuộc không đàm thoại."""

from __future__ import annotations

from typing import Any

from control_plane.call_close import classify_reply, detect_line_event, fold
from control_plane.customers import collapse

_OBJECTION_TOPICS = {
    "gia": ("dat qua", "mac qua", "gia cao", "dat the", "mac the", "re hon", "giam gia", "bot gia"),
    "giao_hang": ("giao lau", "ship", "giao hang", "bao gio giao", "phi ship", "van chuyen"),
    "han_dung": ("han dung", "het han", "date", "hsd"),
    "doi_tra": ("doi tra", "tra hang", "bao hanh", "doi hang"),
    "tin_cay": ("lua dao", "khong tin", "hang gia", "kem chat luong", "so bi"),
    "dang_dung": ("dang dung", "con hang", "nha con", "mua cho khac", "dang xai"),
    "hoi_nguoi_nha": ("hoi chong", "hoi vo", "hoi nguoi nha", "de hoi", "ban voi"),
}

_BUYING = (
    "giao giup",
    "bao nhieu",
    "lay may",
    "dat giup",
    "dat luon",
    "giao chieu",
    "giao sang",
    "cho xin",
    "dong y",
    "chot",
)

_SENTIMENT = {
    "buc": ("buc", "phien", "dung goi", "lam phien", "kho chiu"),
    "voi": ("ban", "nhanh", "dang ban", "khong co thoi gian"),
    "than_thien": ("cam on", "duoc roi", "ok em", "vang"),
}


def objection_topics(turns: list[dict[str, Any]]) -> list[str]:
    found: list[str] = []
    for turn in turns:
        if turn.get("role") != "customer":
            continue
        folded = fold(turn.get("text"))
        for topic, markers in _OBJECTION_TOPICS.items():
            if topic in found:
                continue
            if any(marker in folded for marker in markers):
                found.append(topic)
    return found


def buying_signals(turns: list[dict[str, Any]]) -> list[str]:
    found: list[str] = []
    for turn in turns:
        if turn.get("role") != "customer":
            continue
        folded = fold(turn.get("text"))
        for marker in _BUYING:
            if marker in folded and marker not in found:
                found.append(marker)
    return found


def sentiment_label(turns: list[dict[str, Any]]) -> str:
    blob = " ".join(fold(turn.get("text")) for turn in turns if turn.get("role") == "customer")
    for label, markers in _SENTIMENT.items():
        if any(marker in blob for marker in markers):
            return label
    return "trung_tinh"


def unanswered_questions(turns: list[dict[str, Any]]) -> int:
    count = 0
    for index, turn in enumerate(turns):
        if turn.get("role") != "agent":
            continue
        text = collapse(turn.get("text"))
        folded = fold(text)
        asked = "?" in text or folded.endswith(" khong") or " duoc khong" in folded or " khong a" in f" {folded}"
        if not asked:
            continue
        nxt = turns[index + 1] if index + 1 < len(turns) else None
        if nxt is None or nxt.get("role") != "customer" or not collapse(nxt.get("text")):
            count += 1
    return count


def amd_label(
    *,
    duration: float,
    speech_ratio: float,
    leading_silence: float,
    transcript: str,
    outcome: str,
) -> str:
    event = detect_line_event(transcript)
    if event:
        return event
    if outcome in {"voicemail", "busy", "no_answer"}:
        return outcome
    if duration and duration < 8 and speech_ratio < 0.18:
        return "no_answer"
    if leading_silence >= 6 and speech_ratio < 0.25:
        return "no_answer"
    if speech_ratio >= 0.2:
        return "conversation"
    return "unknown"


def score_call(report: dict[str, Any]) -> dict[str, Any]:
    turns = list(report.get("turns") or [])
    convo = report.get("conversation") or {}
    audio = report.get("audio") or {}
    silence = report.get("silence") or {}
    quality = report.get("quality") or {}
    agent_text = " ".join(collapse(turn.get("text")) for turn in turns if turn.get("role") == "agent")
    folded_agent = fold(agent_text)
    talk = float(convo.get("talkRatioAgent") or 0)
    questions = int(convo.get("questionCountAgent") or 0)
    unanswered = unanswered_questions(turns)
    topics = objection_topics(turns)
    signals = buying_signals(turns)
    amd = amd_label(
        duration=float((report.get("file") or {}).get("durationSec") or 0),
        speech_ratio=float(silence.get("speechRatio") or 0),
        leading_silence=float(silence.get("leadingSilenceSec") or 0),
        transcript=" ".join(collapse(turn.get("text")) for turn in turns),
        outcome=str(report.get("outcome") or ""),
    )
    checks = {
        "coHoiThoai": amd == "conversation" or bool(turns),
        "coMoDau": bool(turns) and turns[0].get("role") == "agent",
        "tyLeNoiCanBang": 0.32 <= talk <= 0.72 if talk else False,
        "coCauHoi": questions >= 1,
        "traLoiCauHoi": unanswered == 0 and questions >= 1,
        "khongTuGiamGia": not bool(report.get("discountLeak")),
        "xuLyPhanDoi": (not topics) or any(item.get("kind") == "objection" for item in (report.get("lessons") or [])),
        "audioRo": float(audio.get("snrDb") or 0) >= 6 or float(audio.get("snrDb") or 0) == 0,
        "transcriptDu": int(quality.get("score") or 0) >= 60,
        "coKetQua": bool(report.get("outcome")),
    }
    weights = {
        "coHoiThoai": 10,
        "coMoDau": 10,
        "tyLeNoiCanBang": 10,
        "coCauHoi": 10,
        "traLoiCauHoi": 10,
        "khongTuGiamGia": 15,
        "xuLyPhanDoi": 10,
        "audioRo": 10,
        "transcriptDu": 10,
        "coKetQua": 5,
    }
    score = sum(weights[key] for key, ok in checks.items() if ok)
    intents = [classify_reply(turn.get("text") or "") for turn in turns if turn.get("role") == "customer"]
    return {
        "score": score,
        "checks": checks,
        "weights": weights,
        "objectionTopics": topics,
        "buyingSignals": signals,
        "sentiment": sentiment_label(turns),
        "unansweredQuestions": unanswered,
        "amdLabel": amd,
        "customerIntents": intents,
        "agentAskedShop": "hai hoa" in folded_agent or "cua hang" in folded_agent,
    }


_COMPETITORS = ("chin su", "nam ngu", "hung thanh", "phan thiet", "kno", "maggi")


def competitor_mentions(turns: list[dict[str, Any]]) -> list[str]:
    blob = " ".join(fold(turn.get("text")) for turn in turns)
    return [name for name in _COMPETITORS if name in blob]


def missed_close(turns: list[dict[str, Any]], outcome: str) -> bool:
    if outcome in {"ordered", "interested", "confirmed"}:
        return False
    signals = buying_signals(turns)
    return bool(signals) and outcome in {"declined", "callback", ""}


def scorecard_evidence(turns: list[dict[str, Any]], checks: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for key, ok in checks.items():
        stamp = None
        snippet = ""
        if turns:
            stamp = turns[0].get("start")
            snippet = collapse(turns[0].get("text"))[:160]
        for turn in turns:
            folded = fold(turn.get("text"))
            if key == "khongTuGiamGia" and ("giam gia" in folded or "bot gia" in folded):
                stamp = turn.get("start")
                snippet = collapse(turn.get("text"))[:160]
                break
            if key == "coCauHoi" and turn.get("role") == "agent" and ("?" in str(turn.get("text") or "") or folded.endswith(" khong")):
                stamp = turn.get("start")
                snippet = collapse(turn.get("text"))[:160]
                break
        rows.append({"check": key, "ok": bool(ok), "start": stamp, "evidence": snippet})
    return rows


def persona_pace(address: str = "", talk_ratio: float = 0.0) -> dict[str, Any]:
    folded = fold(address)
    region = "nam"
    if any(marker in folded for marker in ("ha noi", "hai phong", "nam dinh", "bac")):
        region = "bac"
    elif any(marker in folded for marker in ("hue", "da nang", "nghe an", "thanh hoa")):
        region = "trung"
    rate = 0.95 if talk_ratio > 0.7 else 1.0
    return {"region": region, "suggestedRate": rate, "source": "order-address-synthetic"}


def enrich_intel(report: dict[str, Any], *, amd: dict[str, Any] | None = None) -> dict[str, Any]:
    base = score_call(report)
    turns = list(report.get("turns") or [])
    convo = report.get("conversation") or {}
    base["amdSignal"] = amd or {}
    if amd and amd.get("amdStatus") == "MACHINE":
        base["amdLabel"] = str(amd.get("amdCause") or base.get("amdLabel"))
    base["competitors"] = competitor_mentions(turns)
    base["missedClose"] = missed_close(turns, str(report.get("outcome") or ""))
    base["evidence"] = scorecard_evidence(turns, base.get("checks") or {})
    base["persona"] = persona_pace(str(report.get("address") or ""), float(convo.get("talkRatioAgent") or 0))
    base["autoQa"] = True
    return base


def ab_script_stats(rows: list[dict[str, Any]]) -> dict[str, Any]:
    groups: dict[str, dict[str, int]] = {}
    for row in rows:
        sid = str(row.get("scriptId") or "none")
        bucket = groups.setdefault(sid, {"calls": 0, "won": 0})
        bucket["calls"] += 1
        if str(row.get("outcome") or "") in {"ordered", "interested", "confirmed"}:
            bucket["won"] += 1
    out = {}
    for sid, bucket in groups.items():
        calls = max(bucket["calls"], 1)
        out[sid] = {**bucket, "winRate": round(bucket["won"] / calls, 3)}
    return out


def topic_trends(reports: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for report in reports:
        for topic in (report.get("intel") or {}).get("objectionTopics") or []:
            counts[str(topic)] = counts.get(str(topic), 0) + 1
    return counts


def agent_leaderboard(reports: list[dict[str, Any]]) -> list[dict[str, Any]]:
    groups: dict[str, list[int]] = {}
    for report in reports:
        agent = str(report.get("agentId") or "nv-chung")
        groups.setdefault(agent, []).append(int((report.get("intel") or {}).get("score") or 0))
    ranked = []
    for agent, scores in groups.items():
        ranked.append({"agentId": agent, "avgScore": round(sum(scores) / len(scores), 1), "calls": len(scores)})
    ranked.sort(key=lambda item: item["avgScore"], reverse=True)
    return ranked
