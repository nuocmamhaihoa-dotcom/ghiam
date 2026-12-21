"""Kho cuộc gọi xác nhận đơn: ghi âm, phiên gọi, đồng ý và danh sách không gọi."""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from control_plane import db
from control_plane.customers import clean_phone, collapse


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def _as_int(value: Any, default: int) -> int:
    if value is None or value == "":
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA busy_timeout=8000;")
    return conn


def init_db(db_path: Path) -> None:
    with connect(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS shop_profile (
              id INTEGER PRIMARY KEY CHECK (id = 1),
              name TEXT NOT NULL DEFAULT '',
              address TEXT NOT NULL DEFAULT '',
              updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS call_recordings (
              id TEXT PRIMARY KEY,
              original_name TEXT NOT NULL,
              stored_name TEXT NOT NULL DEFAULT '',
              byte_size INTEGER NOT NULL DEFAULT 0,
              transcript TEXT NOT NULL DEFAULT '',
              outcome TEXT NOT NULL DEFAULT '',
              phone TEXT NOT NULL DEFAULT '',
              purpose TEXT NOT NULL DEFAULT '',
              created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS call_sessions (
              id TEXT PRIMARY KEY,
              customer_id TEXT NOT NULL DEFAULT '',
              phone TEXT NOT NULL DEFAULT '',
              purpose TEXT NOT NULL,
              status TEXT NOT NULL,
              outcome TEXT NOT NULL DEFAULT '',
              state_json TEXT NOT NULL,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS call_turns (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              session_id TEXT NOT NULL,
              role TEXT NOT NULL,
              text TEXT NOT NULL,
              at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS call_attempts (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              phone TEXT NOT NULL,
              purpose TEXT NOT NULL,
              allowed INTEGER NOT NULL,
              reason TEXT NOT NULL DEFAULT '',
              at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS call_dnc (
              phone TEXT PRIMARY KEY,
              reason TEXT NOT NULL DEFAULT '',
              at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS call_consents (
              phone TEXT NOT NULL,
              purpose TEXT NOT NULL,
              evidence TEXT NOT NULL DEFAULT '',
              granted_at TEXT NOT NULL,
              revoked_at TEXT NOT NULL DEFAULT '',
              PRIMARY KEY (phone, purpose)
            );
            CREATE TABLE IF NOT EXISTS playbook_lines (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              kind TEXT NOT NULL,
              text TEXT NOT NULL,
              source TEXT NOT NULL DEFAULT '',
              created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS desk_settings (
              id INTEGER PRIMARY KEY CHECK (id = 1),
              payload TEXT NOT NULL,
              updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS desk_leads (
              customer_id TEXT PRIMARY KEY,
              phone TEXT NOT NULL DEFAULT '',
              status TEXT NOT NULL DEFAULT 'new',
              attempts INTEGER NOT NULL DEFAULT 0,
              last_outcome TEXT NOT NULL DEFAULT '',
              last_session_id TEXT NOT NULL DEFAULT '',
              last_attempt_at TEXT NOT NULL DEFAULT '',
              next_attempt_at TEXT NOT NULL DEFAULT '',
              enrolled_at TEXT NOT NULL,
              updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS desk_orders (
              id TEXT PRIMARY KEY,
              customer_id TEXT NOT NULL,
              phone TEXT NOT NULL DEFAULT '',
              name TEXT NOT NULL DEFAULT '',
              product TEXT NOT NULL DEFAULT '',
              price TEXT NOT NULL DEFAULT '',
              status TEXT NOT NULL DEFAULT 'draft',
              session_id TEXT NOT NULL DEFAULT '',
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS desk_followups (
              id TEXT PRIMARY KEY,
              customer_id TEXT NOT NULL DEFAULT '',
              phone TEXT NOT NULL DEFAULT '',
              channel TEXT NOT NULL,
              body TEXT NOT NULL,
              status TEXT NOT NULL DEFAULT 'draft',
              session_id TEXT NOT NULL DEFAULT '',
              created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS desk_handoffs (
              id TEXT PRIMARY KEY,
              session_id TEXT NOT NULL,
              customer_id TEXT NOT NULL DEFAULT '',
              summary TEXT NOT NULL,
              created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS desk_scores (
              id TEXT PRIMARY KEY,
              session_id TEXT NOT NULL DEFAULT '',
              recording_id TEXT NOT NULL DEFAULT '',
              score INTEGER NOT NULL DEFAULT 0,
              detail_json TEXT NOT NULL DEFAULT '{}',
              created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS desk_zoiper_events (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              phone TEXT NOT NULL DEFAULT '',
              state TEXT NOT NULL DEFAULT '',
              direction TEXT NOT NULL DEFAULT '',
              raw TEXT NOT NULL DEFAULT '',
              at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_call_turns_session ON call_turns(session_id);
            CREATE INDEX IF NOT EXISTS idx_call_attempts_phone ON call_attempts(phone, purpose, at);
            CREATE INDEX IF NOT EXISTS idx_call_sessions_customer ON call_sessions(customer_id, updated_at);
            CREATE INDEX IF NOT EXISTS idx_desk_leads_status ON desk_leads(status, next_attempt_at);
            """
        )
        row = conn.execute("SELECT id FROM shop_profile WHERE id = 1").fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO shop_profile (id, name, address, updated_at) VALUES (1, '', '', ?)",
                (utcnow(),),
            )
        conn.commit()


def shop_profile(db_path: Path) -> dict[str, str]:
    init_db(db_path)
    with connect(db_path) as conn:
        row = conn.execute("SELECT name, address, updated_at FROM shop_profile WHERE id = 1").fetchone()
    return {
        "name": row["name"] if row else "",
        "address": row["address"] if row else "",
        "updatedAt": row["updated_at"] if row else "",
    }


def save_shop(db_path: Path, name: str, address: str) -> dict[str, str]:
    init_db(db_path)
    stamp = utcnow()
    with connect(db_path) as conn:
        conn.execute(
            "UPDATE shop_profile SET name = ?, address = ?, updated_at = ? WHERE id = 1",
            (collapse(name)[:160], collapse(address)[:240], stamp),
        )
        conn.commit()
    return shop_profile(db_path)


def on_dnc(db_path: Path, phone: str) -> bool:
    cleaned = clean_phone(phone)
    if not cleaned:
        return False
    init_db(db_path)
    with connect(db_path) as conn:
        row = conn.execute("SELECT phone FROM call_dnc WHERE phone = ?", (cleaned,)).fetchone()
    return row is not None


def add_dnc(db_path: Path, phone: str, reason: str) -> dict[str, str]:
    cleaned = clean_phone(phone)
    if not cleaned:
        raise ValueError("Số điện thoại không hợp lệ.")
    init_db(db_path)
    stamp = utcnow()
    with connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO call_dnc (phone, reason, at) VALUES (?, ?, ?)
            ON CONFLICT(phone) DO UPDATE SET reason = excluded.reason, at = excluded.at
            """,
            (cleaned, collapse(reason)[:240], stamp),
        )
        conn.commit()
    return {"phone": cleaned, "reason": collapse(reason)[:240], "at": stamp}


def list_dnc(db_path: Path) -> list[dict[str, str]]:
    init_db(db_path)
    with connect(db_path) as conn:
        rows = conn.execute("SELECT phone, reason, at FROM call_dnc ORDER BY at DESC").fetchall()
    return [{"phone": row["phone"], "reason": row["reason"], "at": row["at"]} for row in rows]


def save_consent(db_path: Path, phone: str, purpose: str, evidence: str) -> dict[str, str]:
    cleaned = clean_phone(phone)
    if not cleaned:
        raise ValueError("Số điện thoại không hợp lệ.")
    if purpose != "sales":
        raise ValueError("Hiện chỉ lưu đồng ý cho cuộc gọi chào bán.")
    if not collapse(evidence):
        raise ValueError("Cần ghi bằng chứng khách đã đồng ý.")
    init_db(db_path)
    stamp = utcnow()
    with connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO call_consents (phone, purpose, evidence, granted_at, revoked_at)
            VALUES (?, ?, ?, ?, '')
            ON CONFLICT(phone, purpose) DO UPDATE SET
              evidence = excluded.evidence,
              granted_at = excluded.granted_at,
              revoked_at = ''
            """,
            (cleaned, purpose, collapse(evidence)[:400], stamp),
        )
        conn.commit()
    return {"phone": cleaned, "purpose": purpose, "evidence": collapse(evidence)[:400], "grantedAt": stamp}


def has_consent(db_path: Path, phone: str, purpose: str) -> bool:
    cleaned = clean_phone(phone)
    if not cleaned:
        return False
    init_db(db_path)
    with connect(db_path) as conn:
        row = conn.execute(
            """
            SELECT phone FROM call_consents
            WHERE phone = ? AND purpose = ? AND revoked_at = ''
            """,
            (cleaned, purpose),
        ).fetchone()
    return row is not None


def count_sales_calls_since(db_path: Path, phone: str, since: str) -> int:
    cleaned = clean_phone(phone)
    init_db(db_path)
    with connect(db_path) as conn:
        row = conn.execute(
            """
            SELECT COUNT(*) AS n FROM call_attempts
            WHERE phone = ? AND purpose = 'sales' AND allowed = 1 AND at >= ?
            """,
            (cleaned, since),
        ).fetchone()
    return int(row["n"] if row else 0)


def record_attempt(db_path: Path, phone: str, purpose: str, allowed: bool, reason: str) -> None:
    init_db(db_path)
    with connect(db_path) as conn:
        conn.execute(
            "INSERT INTO call_attempts (phone, purpose, allowed, reason, at) VALUES (?, ?, ?, ?, ?)",
            (clean_phone(phone), purpose, 1 if allowed else 0, collapse(reason)[:240], utcnow()),
        )
        conn.commit()


def create_session(db_path: Path, customer_id: str, phone: str, purpose: str, state: dict[str, Any], opening: str) -> dict[str, Any]:
    init_db(db_path)
    session_id = uuid.uuid4().hex
    stamp = utcnow()
    status = "done" if state.get("step") == "done" else "open"
    with connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO call_sessions
              (id, customer_id, phone, purpose, status, outcome, state_json, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                session_id,
                customer_id,
                clean_phone(phone),
                purpose,
                status,
                str(state.get("outcome") or ""),
                json.dumps(state, ensure_ascii=False),
                stamp,
                stamp,
            ),
        )
        conn.execute(
            "INSERT INTO call_turns (session_id, role, text, at) VALUES (?, 'agent', ?, ?)",
            (session_id, opening, stamp),
        )
        conn.commit()
    return get_session(db_path, session_id)


def get_session(db_path: Path, session_id: str) -> dict[str, Any] | None:
    init_db(db_path)
    with connect(db_path) as conn:
        row = conn.execute("SELECT * FROM call_sessions WHERE id = ?", (session_id,)).fetchone()
        if row is None:
            return None
        turns = conn.execute(
            "SELECT role, text, at FROM call_turns WHERE session_id = ? ORDER BY id ASC",
            (session_id,),
        ).fetchall()
    return {
        "id": row["id"],
        "customerId": row["customer_id"],
        "phone": row["phone"],
        "purpose": row["purpose"],
        "status": row["status"],
        "outcome": row["outcome"],
        "state": json.loads(row["state_json"]),
        "createdAt": row["created_at"],
        "updatedAt": row["updated_at"],
        "turns": [{"role": turn["role"], "text": turn["text"], "at": turn["at"]} for turn in turns],
    }


def append_reply(db_path: Path, session_id: str, customer_text: str, state: dict[str, Any], agent_text: str) -> dict[str, Any] | None:
    init_db(db_path)
    stamp = utcnow()
    status = "done" if state.get("step") == "done" else "open"
    with connect(db_path) as conn:
        row = conn.execute("SELECT id FROM call_sessions WHERE id = ?", (session_id,)).fetchone()
        if row is None:
            return None
        conn.execute(
            "INSERT INTO call_turns (session_id, role, text, at) VALUES (?, 'customer', ?, ?)",
            (session_id, collapse(customer_text)[:1000], stamp),
        )
        conn.execute(
            "INSERT INTO call_turns (session_id, role, text, at) VALUES (?, 'agent', ?, ?)",
            (session_id, agent_text, stamp),
        )
        conn.execute(
            """
            UPDATE call_sessions
            SET status = ?, outcome = ?, state_json = ?, updated_at = ?
            WHERE id = ?
            """,
            (status, str(state.get("outcome") or ""), json.dumps(state, ensure_ascii=False), stamp, session_id),
        )
        conn.commit()
    return get_session(db_path, session_id)


def latest_outcomes(db_path: Path) -> dict[str, str]:
    init_db(db_path)
    with connect(db_path) as conn:
        rows = conn.execute(
            """
            SELECT customer_id, outcome FROM call_sessions
            WHERE customer_id != '' AND outcome != ''
            ORDER BY updated_at ASC
            """
        ).fetchall()
    latest: dict[str, str] = {}
    for row in rows:
        latest[row["customer_id"]] = row["outcome"]
    return latest


def add_recording(
    db_path: Path,
    *,
    original_name: str,
    stored_name: str,
    byte_size: int,
    transcript: str,
    phone: str,
    purpose: str,
) -> dict[str, Any]:
    init_db(db_path)
    recording_id = uuid.uuid4().hex
    stamp = utcnow()
    with connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO call_recordings
              (id, original_name, stored_name, byte_size, transcript, outcome, phone, purpose, created_at)
            VALUES (?, ?, ?, ?, ?, '', ?, ?, ?)
            """,
            (
                recording_id,
                collapse(original_name)[:180],
                stored_name,
                int(byte_size),
                transcript or "",
                clean_phone(phone),
                purpose if purpose in {"confirm_order", "sales", "close_order"} else "",
                stamp,
            ),
        )
        conn.commit()
    return get_recording(db_path, recording_id) or {}


def get_recording(db_path: Path, recording_id: str) -> dict[str, Any] | None:
    init_db(db_path)
    with connect(db_path) as conn:
        row = conn.execute("SELECT * FROM call_recordings WHERE id = ?", (recording_id,)).fetchone()
    if row is None:
        return None
    return _recording(row)


def list_recordings(db_path: Path, limit: int = 200) -> list[dict[str, Any]]:
    init_db(db_path)
    with connect(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM call_recordings ORDER BY created_at DESC LIMIT ?",
            (max(1, int(limit)),),
        ).fetchall()
    return [_recording(row) for row in rows]


def save_transcript(db_path: Path, recording_id: str, transcript: str) -> dict[str, Any] | None:
    init_db(db_path)
    with connect(db_path) as conn:
        conn.execute(
            "UPDATE call_recordings SET transcript = ? WHERE id = ?",
            (transcript or "", recording_id),
        )
        conn.commit()
    return get_recording(db_path, recording_id)


def label_recording(db_path: Path, recording_id: str, outcome: str) -> dict[str, Any] | None:
    init_db(db_path)
    with connect(db_path) as conn:
        conn.execute("UPDATE call_recordings SET outcome = ? WHERE id = ?", (outcome, recording_id))
        conn.commit()
    return get_recording(db_path, recording_id)


def add_playbook_line(db_path: Path, kind: str, text: str, source: str) -> None:
    cleaned = collapse(text)
    if not cleaned:
        return
    init_db(db_path)
    with connect(db_path) as conn:
        exists = conn.execute(
            "SELECT id FROM playbook_lines WHERE kind = ? AND text = ?",
            (kind, cleaned),
        ).fetchone()
        if exists is None:
            conn.execute(
                "INSERT INTO playbook_lines (kind, text, source, created_at) VALUES (?, ?, ?, ?)",
                (kind, cleaned[:240], collapse(source)[:80], utcnow()),
            )
            conn.commit()


def list_playbook(db_path: Path, limit: int = 500) -> list[dict[str, str]]:
    init_db(db_path)
    with connect(db_path) as conn:
        rows = conn.execute(
            "SELECT id, kind, text, source, created_at FROM playbook_lines ORDER BY id DESC LIMIT ?",
            (max(1, int(limit)),),
        ).fetchall()
    return [
        {
            "id": str(row["id"]),
            "kind": row["kind"],
            "text": row["text"],
            "source": row["source"],
            "createdAt": row["created_at"],
        }
        for row in rows
    ]


def overview_counts(db_path: Path) -> dict[str, int]:
    init_db(db_path)
    with connect(db_path) as conn:
        recordings = conn.execute("SELECT COUNT(*) AS n FROM call_recordings").fetchone()["n"]
        pending = conn.execute(
            "SELECT COUNT(*) AS n FROM call_recordings WHERE transcript = ''"
        ).fetchone()["n"]
        confirmed = conn.execute(
            "SELECT COUNT(*) AS n FROM call_sessions WHERE outcome = 'confirmed'"
        ).fetchone()["n"]
        open_sessions = conn.execute(
            "SELECT COUNT(*) AS n FROM call_sessions WHERE status = 'open'"
        ).fetchone()["n"]
        dnc = conn.execute("SELECT COUNT(*) AS n FROM call_dnc").fetchone()["n"]
    return {
        "recordings": int(recordings),
        "pendingTranscripts": int(pending),
        "confirmed": int(confirmed),
        "openSessions": int(open_sessions),
        "dnc": int(dnc),
    }


DEFAULT_DESK_SETTINGS = {
    "maxAttempts": 3,
    "retryMinutes": 30,
    "hourStart": 8,
    "hourEnd": 21,
    "autoEnroll": True,
    "voiceRegion": "bac",
    "speakAloud": True,
    "bargeIn": True,
    "followupChannel": "sms",
    "dialScheme": "zoiper",
    "dialPrefix": "",
    "sipDomain": "",
    "wrapUpSeconds": 8,
    "dialGapSeconds": 3,
    "autoDialOnImport": False,
    "zoiperAutoAdvance": True,
    "callMode": "ai_voice",
    "aiListen": True,
    "silenceSeconds": 8,
    "answerWaitSeconds": 6,
}


def desk_settings(db_path: Path) -> dict[str, Any]:
    init_db(db_path)
    with connect(db_path) as conn:
        row = conn.execute("SELECT payload FROM desk_settings WHERE id = 1").fetchone()
        if row is None:
            payload = dict(DEFAULT_DESK_SETTINGS)
            conn.execute(
                "INSERT INTO desk_settings (id, payload, updated_at) VALUES (1, ?, ?)",
                (json.dumps(payload, ensure_ascii=False), utcnow()),
            )
            conn.commit()
            return payload
    try:
        stored = json.loads(row["payload"])
    except json.JSONDecodeError:
        stored = {}
    merged = dict(DEFAULT_DESK_SETTINGS)
    if isinstance(stored, dict):
        merged.update(stored)
    return merged


def save_desk_settings(db_path: Path, patch: dict[str, Any]) -> dict[str, Any]:
    current = desk_settings(db_path)
    for key, value in patch.items():
        if key not in DEFAULT_DESK_SETTINGS:
            continue
        current[key] = value
    current["maxAttempts"] = max(1, min(8, _as_int(current.get("maxAttempts"), 3)))
    current["retryMinutes"] = max(5, min(24 * 60, _as_int(current.get("retryMinutes"), 30)))
    current["hourStart"] = max(0, min(23, _as_int(current.get("hourStart"), 8)))
    current["hourEnd"] = max(1, min(24, _as_int(current.get("hourEnd"), 21)))
    current["autoEnroll"] = bool(current.get("autoEnroll"))
    current["speakAloud"] = bool(current.get("speakAloud"))
    current["bargeIn"] = bool(current.get("bargeIn"))
    region = collapse(str(current.get("voiceRegion") or "bac")).lower()
    current["voiceRegion"] = region if region in {"bac", "trung", "nam"} else "bac"
    channel = collapse(str(current.get("followupChannel") or "sms")).lower()
    current["followupChannel"] = channel if channel in {"sms", "zalo"} else "sms"
    scheme = collapse(str(current.get("dialScheme") or "zoiper")).lower()
    current["dialScheme"] = scheme if scheme in {"zoiper", "tel", "callto", "sip"} else "zoiper"
    current["dialPrefix"] = collapse(str(current.get("dialPrefix") or ""))[:12]
    current["sipDomain"] = collapse(str(current.get("sipDomain") or ""))[:120]
    current["wrapUpSeconds"] = max(0, min(120, _as_int(current.get("wrapUpSeconds"), 8)))
    current["dialGapSeconds"] = max(0, min(60, _as_int(current.get("dialGapSeconds"), 3)))
    current["autoDialOnImport"] = bool(current.get("autoDialOnImport"))
    current["zoiperAutoAdvance"] = bool(current.get("zoiperAutoAdvance"))
    mode = collapse(str(current.get("callMode") or "ai_voice")).lower()
    current["callMode"] = mode if mode in {"operator", "ai_voice", "ai_text"} else "ai_voice"
    current["aiListen"] = bool(current.get("aiListen"))
    current["silenceSeconds"] = max(4, min(30, _as_int(current.get("silenceSeconds"), 8)))
    current["answerWaitSeconds"] = max(0, min(30, _as_int(current.get("answerWaitSeconds"), 6)))
    stamp = utcnow()
    with connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO desk_settings (id, payload, updated_at) VALUES (1, ?, ?)
            ON CONFLICT(id) DO UPDATE SET payload = excluded.payload, updated_at = excluded.updated_at
            """,
            (json.dumps(current, ensure_ascii=False), stamp),
        )
        conn.commit()
    return current


def upsert_lead(
    db_path: Path,
    customer_id: str,
    phone: str,
    *,
    status: str | None = None,
    attempts: int | None = None,
    last_outcome: str | None = None,
    last_session_id: str | None = None,
    last_attempt_at: str | None = None,
    next_attempt_at: str | None = None,
) -> dict[str, Any]:
    init_db(db_path)
    stamp = utcnow()
    with connect(db_path) as conn:
        row = conn.execute("SELECT * FROM desk_leads WHERE customer_id = ?", (customer_id,)).fetchone()
        if row is None:
            conn.execute(
                """
                INSERT INTO desk_leads
                  (customer_id, phone, status, attempts, last_outcome, last_session_id,
                   last_attempt_at, next_attempt_at, enrolled_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    customer_id,
                    clean_phone(phone),
                    status or "new",
                    int(attempts or 0),
                    last_outcome or "",
                    last_session_id or "",
                    last_attempt_at or "",
                    next_attempt_at or "",
                    stamp,
                    stamp,
                ),
            )
        else:
            conn.execute(
                """
                UPDATE desk_leads SET
                  phone = ?,
                  status = ?,
                  attempts = ?,
                  last_outcome = ?,
                  last_session_id = ?,
                  last_attempt_at = ?,
                  next_attempt_at = ?,
                  updated_at = ?
                WHERE customer_id = ?
                """,
                (
                    clean_phone(phone) or row["phone"],
                    status if status is not None else row["status"],
                    int(attempts if attempts is not None else row["attempts"]),
                    last_outcome if last_outcome is not None else row["last_outcome"],
                    last_session_id if last_session_id is not None else row["last_session_id"],
                    last_attempt_at if last_attempt_at is not None else row["last_attempt_at"],
                    next_attempt_at if next_attempt_at is not None else row["next_attempt_at"],
                    stamp,
                    customer_id,
                ),
            )
        conn.commit()
    return get_lead(db_path, customer_id) or {}


def get_lead(db_path: Path, customer_id: str) -> dict[str, Any] | None:
    init_db(db_path)
    with connect(db_path) as conn:
        row = conn.execute("SELECT * FROM desk_leads WHERE customer_id = ?", (customer_id,)).fetchone()
    return _lead(row) if row else None


def list_leads(db_path: Path) -> list[dict[str, Any]]:
    init_db(db_path)
    with connect(db_path) as conn:
        rows = conn.execute("SELECT * FROM desk_leads ORDER BY updated_at DESC").fetchall()
    return [_lead(row) for row in rows]


def save_order(db_path: Path, payload: dict[str, Any]) -> dict[str, Any]:
    init_db(db_path)
    order_id = str(payload.get("id") or uuid.uuid4().hex)
    stamp = utcnow()
    with connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO desk_orders
              (id, customer_id, phone, name, product, price, status, session_id, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
              status = excluded.status,
              updated_at = excluded.updated_at
            """,
            (
                order_id,
                str(payload.get("customerId") or ""),
                clean_phone(str(payload.get("phone") or "")),
                collapse(str(payload.get("name") or ""))[:160],
                collapse(str(payload.get("product") or ""))[:240],
                collapse(str(payload.get("price") or ""))[:40],
                str(payload.get("status") or "draft"),
                str(payload.get("sessionId") or ""),
                str(payload.get("createdAt") or stamp),
                stamp,
            ),
        )
        conn.commit()
    return get_order(db_path, order_id) or {}


def get_order(db_path: Path, order_id: str) -> dict[str, Any] | None:
    init_db(db_path)
    with connect(db_path) as conn:
        row = conn.execute("SELECT * FROM desk_orders WHERE id = ?", (order_id,)).fetchone()
    return _order(row) if row else None


def list_orders(db_path: Path, limit: int = 100) -> list[dict[str, Any]]:
    init_db(db_path)
    with connect(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM desk_orders ORDER BY created_at DESC LIMIT ?",
            (max(1, int(limit)),),
        ).fetchall()
    return [_order(row) for row in rows]


def save_followup(db_path: Path, payload: dict[str, Any]) -> dict[str, Any]:
    init_db(db_path)
    follow_id = uuid.uuid4().hex
    stamp = utcnow()
    with connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO desk_followups
              (id, customer_id, phone, channel, body, status, session_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                follow_id,
                str(payload.get("customerId") or ""),
                clean_phone(str(payload.get("phone") or "")),
                str(payload.get("channel") or "sms"),
                collapse(str(payload.get("body") or ""))[:500],
                str(payload.get("status") or "draft"),
                str(payload.get("sessionId") or ""),
                stamp,
            ),
        )
        conn.commit()
    return {
        "id": follow_id,
        "customerId": str(payload.get("customerId") or ""),
        "phone": clean_phone(str(payload.get("phone") or "")),
        "channel": str(payload.get("channel") or "sms"),
        "body": collapse(str(payload.get("body") or ""))[:500],
        "status": str(payload.get("status") or "draft"),
        "sessionId": str(payload.get("sessionId") or ""),
        "createdAt": stamp,
    }


def list_followups(db_path: Path, limit: int = 50) -> list[dict[str, Any]]:
    init_db(db_path)
    with connect(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM desk_followups ORDER BY created_at DESC LIMIT ?",
            (max(1, int(limit)),),
        ).fetchall()
    return [
        {
            "id": row["id"],
            "customerId": row["customer_id"],
            "phone": row["phone"],
            "channel": row["channel"],
            "body": row["body"],
            "status": row["status"],
            "sessionId": row["session_id"],
            "createdAt": row["created_at"],
        }
        for row in rows
    ]


def save_handoff(db_path: Path, session_id: str, customer_id: str, summary: str) -> dict[str, Any]:
    init_db(db_path)
    handoff_id = uuid.uuid4().hex
    stamp = utcnow()
    with connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO desk_handoffs (id, session_id, customer_id, summary, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (handoff_id, session_id, customer_id, collapse(summary)[:1200], stamp),
        )
        conn.commit()
    return {
        "id": handoff_id,
        "sessionId": session_id,
        "customerId": customer_id,
        "summary": collapse(summary)[:1200],
        "createdAt": stamp,
    }


def list_handoffs(db_path: Path, limit: int = 30) -> list[dict[str, Any]]:
    init_db(db_path)
    with connect(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM desk_handoffs ORDER BY created_at DESC LIMIT ?",
            (max(1, int(limit)),),
        ).fetchall()
    return [
        {
            "id": row["id"],
            "sessionId": row["session_id"],
            "customerId": row["customer_id"],
            "summary": row["summary"],
            "createdAt": row["created_at"],
        }
        for row in rows
    ]


def save_score(
    db_path: Path,
    *,
    session_id: str,
    recording_id: str,
    score: int,
    detail: dict[str, Any],
) -> dict[str, Any]:
    init_db(db_path)
    score_id = uuid.uuid4().hex
    stamp = utcnow()
    with connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO desk_scores (id, session_id, recording_id, score, detail_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (score_id, session_id, recording_id, int(score), json.dumps(detail, ensure_ascii=False), stamp),
        )
        conn.commit()
    return {
        "id": score_id,
        "sessionId": session_id,
        "recordingId": recording_id,
        "score": int(score),
        "detail": detail,
        "createdAt": stamp,
    }


def list_scores(db_path: Path, limit: int = 30) -> list[dict[str, Any]]:
    init_db(db_path)
    with connect(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM desk_scores ORDER BY created_at DESC LIMIT ?",
            (max(1, int(limit)),),
        ).fetchall()
    items: list[dict[str, Any]] = []
    for row in rows:
        try:
            detail = json.loads(row["detail_json"] or "{}")
        except json.JSONDecodeError:
            detail = {}
        items.append(
            {
                "id": row["id"],
                "sessionId": row["session_id"],
                "recordingId": row["recording_id"],
                "score": int(row["score"]),
                "detail": detail,
                "createdAt": row["created_at"],
            }
        )
    return items


def add_zoiper_event(db_path: Path, phone: str, state: str, direction: str, raw: str) -> dict[str, str]:
    init_db(db_path)
    stamp = utcnow()
    with connect(db_path) as conn:
        cursor = conn.execute(
            """
            INSERT INTO desk_zoiper_events (phone, state, direction, raw, at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (clean_phone(phone), collapse(state)[:40], collapse(direction)[:20], collapse(raw)[:400], stamp),
        )
        conn.commit()
        row_id = int(cursor.lastrowid or 0)
    return {
        "id": row_id,
        "phone": clean_phone(phone),
        "state": collapse(state)[:40],
        "direction": collapse(direction)[:20],
        "at": stamp,
    }


def list_zoiper_events(
    db_path: Path,
    limit: int = 20,
    *,
    phone: str = "",
    since_id: int = 0,
) -> list[dict[str, Any]]:
    init_db(db_path)
    cleaned = clean_phone(phone)
    with connect(db_path) as conn:
        if cleaned:
            rows = conn.execute(
                """
                SELECT id, phone, state, direction, at FROM desk_zoiper_events
                WHERE phone = ? AND id > ?
                ORDER BY id ASC
                LIMIT ?
                """,
                (cleaned, max(0, int(since_id)), max(1, int(limit))),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT id, phone, state, direction, at FROM desk_zoiper_events ORDER BY id DESC LIMIT ?",
                (max(1, int(limit)),),
            ).fetchall()
    items = [
        {
            "id": int(row["id"]),
            "phone": row["phone"],
            "state": row["state"],
            "direction": row["direction"],
            "at": row["at"],
        }
        for row in rows
    ]
    if not cleaned:
        return items
    return items


def find_customer_id_by_phone(customer_db: Path, phone: str) -> str:
    cleaned = clean_phone(phone)
    if not cleaned:
        return ""
    for row in db.iter_customers(customer_db):
        if clean_phone(row.get("phone")) == cleaned:
            return str(row.get("id") or "")
    return ""


def _lead(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "customerId": row["customer_id"],
        "phone": row["phone"],
        "status": row["status"],
        "attempts": int(row["attempts"]),
        "lastOutcome": row["last_outcome"],
        "lastSessionId": row["last_session_id"],
        "lastAttemptAt": row["last_attempt_at"],
        "nextAttemptAt": row["next_attempt_at"],
        "enrolledAt": row["enrolled_at"],
        "updatedAt": row["updated_at"],
    }


def _order(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "customerId": row["customer_id"],
        "phone": row["phone"],
        "name": row["name"],
        "product": row["product"],
        "price": row["price"],
        "status": row["status"],
        "sessionId": row["session_id"],
        "createdAt": row["created_at"],
        "updatedAt": row["updated_at"],
    }


def _recording(row: sqlite3.Row) -> dict[str, Any]:
    transcript = row["transcript"] or ""
    return {
        "id": row["id"],
        "originalName": row["original_name"],
        "storedName": row["stored_name"],
        "byteSize": int(row["byte_size"]),
        "hasAudio": bool(row["stored_name"]),
        "transcript": transcript,
        "hasTranscript": bool(collapse(transcript)),
        "outcome": row["outcome"],
        "phone": row["phone"],
        "purpose": row["purpose"],
        "createdAt": row["created_at"],
    }
