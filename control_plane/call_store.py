"""Kho cuộc gọi xác nhận đơn: ghi âm, phiên gọi, đồng ý và danh sách không gọi."""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from control_plane.customers import clean_phone, collapse


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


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
            CREATE INDEX IF NOT EXISTS idx_call_turns_session ON call_turns(session_id);
            CREATE INDEX IF NOT EXISTS idx_call_attempts_phone ON call_attempts(phone, purpose, at);
            CREATE INDEX IF NOT EXISTS idx_call_sessions_customer ON call_sessions(customer_id, updated_at);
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


def list_playbook(db_path: Path) -> list[dict[str, str]]:
    init_db(db_path)
    with connect(db_path) as conn:
        rows = conn.execute(
            "SELECT id, kind, text, source, created_at FROM playbook_lines ORDER BY id DESC"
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
