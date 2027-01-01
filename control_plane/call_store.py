"""Kho cuộc gọi xác nhận đơn: ghi âm, phiên gọi, đồng ý và danh sách không gọi."""

from __future__ import annotations

import hashlib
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
              created_at TEXT NOT NULL,
              sha256 TEXT NOT NULL DEFAULT ''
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
            CREATE TABLE IF NOT EXISTS desk_scripts (
              id TEXT PRIMARY KEY,
              name TEXT NOT NULL,
              purpose TEXT NOT NULL DEFAULT 'close_order',
              source TEXT NOT NULL DEFAULT '',
              active INTEGER NOT NULL DEFAULT 0,
              notes TEXT NOT NULL DEFAULT '',
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS desk_script_rows (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              script_id TEXT NOT NULL,
              sort_order INTEGER NOT NULL,
              phase TEXT NOT NULL,
              step_key TEXT NOT NULL,
              intent TEXT NOT NULL DEFAULT '',
              agent_text TEXT NOT NULL DEFAULT '',
              customer_replies TEXT NOT NULL DEFAULT '[]',
              branch_yes TEXT NOT NULL DEFAULT '',
              branch_no TEXT NOT NULL DEFAULT '',
              playbook_kind TEXT NOT NULL DEFAULT '',
              FOREIGN KEY(script_id) REFERENCES desk_scripts(id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_desk_script_rows_script ON desk_script_rows(script_id);
            CREATE TABLE IF NOT EXISTS call_analyses (
              recording_id TEXT PRIMARY KEY,
              quality INTEGER NOT NULL DEFAULT 0,
              status TEXT NOT NULL DEFAULT 'needs_review',
              outcome TEXT NOT NULL DEFAULT '',
              aligned INTEGER NOT NULL DEFAULT 0,
              notes TEXT NOT NULL DEFAULT '',
              turns_json TEXT NOT NULL DEFAULT '[]',
              created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS call_lessons (
              id TEXT PRIMARY KEY,
              recording_id TEXT NOT NULL,
              kind TEXT NOT NULL,
              phase TEXT NOT NULL DEFAULT '',
              customer_text TEXT NOT NULL DEFAULT '',
              agent_text TEXT NOT NULL DEFAULT '',
              intent TEXT NOT NULL DEFAULT '',
              outcome TEXT NOT NULL DEFAULT '',
              quality INTEGER NOT NULL DEFAULT 0,
              status TEXT NOT NULL DEFAULT 'needs_review',
              created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_call_lessons_kind ON call_lessons(kind, status);
            CREATE TABLE IF NOT EXISTS voice_clips (
              id TEXT PRIMARY KEY,
              recording_id TEXT NOT NULL,
              role TEXT NOT NULL,
              text TEXT NOT NULL DEFAULT '',
              stored_name TEXT NOT NULL DEFAULT '',
              start_sec REAL NOT NULL DEFAULT 0,
              end_sec REAL NOT NULL DEFAULT 0,
              duration REAL NOT NULL DEFAULT 0,
              outcome TEXT NOT NULL DEFAULT '',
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
            CREATE TABLE IF NOT EXISTS voice_audit (
              id TEXT PRIMARY KEY,
              action TEXT NOT NULL,
              actor TEXT NOT NULL DEFAULT '',
              detail TEXT NOT NULL DEFAULT '',
              created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS voice_agent_consents (
              agent_id TEXT PRIMARY KEY,
              role TEXT NOT NULL DEFAULT 'agent',
              agreed INTEGER NOT NULL DEFAULT 0,
              scope TEXT NOT NULL DEFAULT 'clip-and-clone',
              agreed_at TEXT NOT NULL DEFAULT '',
              revoked INTEGER NOT NULL DEFAULT 0,
              challenge_phrase TEXT NOT NULL DEFAULT '',
              challenge_ok INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS voice_playback_log (
              id TEXT PRIMARY KEY,
              session_id TEXT NOT NULL DEFAULT '',
              source TEXT NOT NULL DEFAULT '',
              clip_id TEXT NOT NULL DEFAULT '',
              text TEXT NOT NULL DEFAULT '',
              created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS voice_stt_corrections (
              id TEXT PRIMARY KEY,
              machine_text TEXT NOT NULL DEFAULT '',
              human_text TEXT NOT NULL DEFAULT '',
              recording_id TEXT NOT NULL DEFAULT '',
              created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS voice_mos (
              id TEXT PRIMARY KEY,
              clip_id TEXT NOT NULL DEFAULT '',
              score INTEGER NOT NULL DEFAULT 0,
              note TEXT NOT NULL DEFAULT '',
              created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS pc_research (
              id TEXT PRIMARY KEY,
              kind TEXT NOT NULL,
              source TEXT NOT NULL DEFAULT 'pc',
              recording_id TEXT NOT NULL DEFAULT '',
              key TEXT NOT NULL DEFAULT '',
              sha256 TEXT NOT NULL DEFAULT '',
              payload TEXT NOT NULL,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL
            );
            CREATE UNIQUE INDEX IF NOT EXISTS idx_pc_research_kind_key ON pc_research(kind, key);
            CREATE INDEX IF NOT EXISTS idx_pc_research_recording ON pc_research(recording_id, kind);
            CREATE TABLE IF NOT EXISTS pc_voice_renders (
              id TEXT PRIMARY KEY,
              text_norm TEXT NOT NULL DEFAULT '',
              agent_id TEXT NOT NULL DEFAULT '',
              stored_name TEXT NOT NULL,
              engine TEXT NOT NULL DEFAULT '',
              coverage REAL NOT NULL DEFAULT 0,
              pitch_hz REAL NOT NULL DEFAULT 0,
              rate REAL NOT NULL DEFAULT 1,
              sha256 TEXT NOT NULL DEFAULT '',
              created_at TEXT NOT NULL,
              purpose TEXT NOT NULL DEFAULT '',
              phase TEXT NOT NULL DEFAULT '',
              order_key TEXT NOT NULL DEFAULT ''
            );
            CREATE INDEX IF NOT EXISTS idx_pc_renders_text ON pc_voice_renders(text_norm, agent_id);
            CREATE INDEX IF NOT EXISTS idx_pc_renders_order ON pc_voice_renders(order_key, purpose);
            """
        )
        for stmt in (
            "ALTER TABLE voice_clips ADD COLUMN agent_id TEXT NOT NULL DEFAULT ''",
            "ALTER TABLE voice_clips ADD COLUMN quality INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE voice_clips ADD COLUMN phase TEXT NOT NULL DEFAULT ''",
            "ALTER TABLE call_recordings ADD COLUMN sha256 TEXT NOT NULL DEFAULT ''",
            "ALTER TABLE voice_agent_consents ADD COLUMN challenge_phrase TEXT NOT NULL DEFAULT ''",
            "ALTER TABLE voice_agent_consents ADD COLUMN challenge_ok INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE pc_voice_renders ADD COLUMN purpose TEXT NOT NULL DEFAULT ''",
            "ALTER TABLE pc_voice_renders ADD COLUMN phase TEXT NOT NULL DEFAULT ''",
            "ALTER TABLE pc_voice_renders ADD COLUMN order_key TEXT NOT NULL DEFAULT ''",
        ):
            try:
                conn.execute(stmt)
            except sqlite3.OperationalError:
                pass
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


def update_session_state(db_path: Path, session_id: str, state: dict[str, Any]) -> dict[str, Any] | None:
    init_db(db_path)
    stamp = utcnow()
    with connect(db_path) as conn:
        row = conn.execute("SELECT id FROM call_sessions WHERE id = ?", (session_id,)).fetchone()
        if row is None:
            return None
        conn.execute(
            "UPDATE call_sessions SET state_json = ?, updated_at = ? WHERE id = ?",
            (json.dumps(state, ensure_ascii=False), stamp, session_id),
        )
        conn.commit()
    return get_session(db_path, session_id)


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
    sha256: str = "",
) -> dict[str, Any]:
    init_db(db_path)
    digest = collapse(sha256)[:64]
    if digest:
        existing = get_recording_by_sha(db_path, digest)
        if existing:
            return existing
    recording_id = uuid.uuid4().hex
    stamp = utcnow()
    with connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO call_recordings
              (id, original_name, stored_name, byte_size, transcript, outcome, phone, purpose, created_at, sha256)
            VALUES (?, ?, ?, ?, ?, '', ?, ?, ?, ?)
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
                digest,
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


def count_recordings(db_path: Path) -> int:
    init_db(db_path)
    with connect(db_path) as conn:
        row = conn.execute("SELECT COUNT(*) AS n FROM call_recordings").fetchone()
    return int(row["n"] if row is not None else 0)


def list_recordings(db_path: Path, limit: int = 200, offset: int = 0) -> list[dict[str, Any]]:
    init_db(db_path)
    with connect(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM call_recordings ORDER BY created_at DESC LIMIT ? OFFSET ?",
            (max(1, int(limit)), max(0, int(offset))),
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


def _script_row_public(row: sqlite3.Row) -> dict[str, Any]:
    try:
        replies = json.loads(row["customer_replies"] or "[]")
    except json.JSONDecodeError:
        replies = []
    if not isinstance(replies, list):
        replies = []
    return {
        "id": int(row["id"]),
        "sortOrder": int(row["sort_order"]),
        "phase": row["phase"],
        "stepKey": row["step_key"],
        "intent": row["intent"],
        "agentText": row["agent_text"],
        "customerReplies": [collapse(item) for item in replies if collapse(str(item))],
        "branchYes": row["branch_yes"],
        "branchNo": row["branch_no"],
        "playbookKind": row["playbook_kind"],
    }


def _script_meta(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "name": row["name"],
        "purpose": row["purpose"],
        "source": row["source"],
        "active": bool(row["active"]),
        "notes": row["notes"],
        "createdAt": row["created_at"],
        "updatedAt": row["updated_at"],
    }


def list_scripts(db_path: Path, limit: int = 100) -> list[dict[str, Any]]:
    init_db(db_path)
    with connect(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM desk_scripts ORDER BY updated_at DESC LIMIT ?",
            (max(1, int(limit)),),
        ).fetchall()
    return [_script_meta(row) for row in rows]


def get_script(db_path: Path, script_id: str) -> dict[str, Any] | None:
    init_db(db_path)
    with connect(db_path) as conn:
        row = conn.execute("SELECT * FROM desk_scripts WHERE id = ?", (script_id,)).fetchone()
    if row is None:
        return None
    return _script_meta(row)


def list_script_rows(db_path: Path, script_id: str) -> list[dict[str, Any]]:
    init_db(db_path)
    with connect(db_path) as conn:
        rows = conn.execute(
            """
            SELECT * FROM desk_script_rows
            WHERE script_id = ?
            ORDER BY sort_order ASC, id ASC
            """,
            (script_id,),
        ).fetchall()
    return [_script_row_public(row) for row in rows]


def create_script(
    db_path: Path,
    *,
    name: str,
    purpose: str = "close_order",
    source: str = "",
    notes: str = "",
    rows: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    from control_plane.script_builder import _normalize_rows

    init_db(db_path)
    script_id = uuid.uuid4().hex
    stamp = utcnow()
    title = collapse(name) or "Kịch bản mới"
    with connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO desk_scripts (id, name, purpose, source, active, notes, created_at, updated_at)
            VALUES (?, ?, ?, ?, 0, ?, ?, ?)
            """,
            (
                script_id,
                title[:120],
                purpose if purpose in {"close_order"} else "close_order",
                collapse(source)[:80],
                collapse(notes)[:500],
                stamp,
                stamp,
            ),
        )
        conn.commit()
    replace_script_rows(db_path, script_id, rows or [])
    meta = get_script(db_path, script_id) or {}
    meta["rows"] = list_script_rows(db_path, script_id)
    return meta


def update_script_meta(
    db_path: Path,
    script_id: str,
    *,
    name: str | None = None,
    notes: str | None = None,
) -> dict[str, Any] | None:
    init_db(db_path)
    stamp = utcnow()
    fields: list[str] = []
    values: list[Any] = []
    if name is not None:
        fields.append("name = ?")
        values.append(collapse(name)[:120])
    if notes is not None:
        fields.append("notes = ?")
        values.append(collapse(notes)[:500])
    if not fields:
        return get_script(db_path, script_id)
    fields.append("updated_at = ?")
    values.append(stamp)
    values.append(script_id)
    with connect(db_path) as conn:
        conn.execute(f"UPDATE desk_scripts SET {', '.join(fields)} WHERE id = ?", values)
        conn.commit()
    meta = get_script(db_path, script_id)
    if meta:
        meta["rows"] = list_script_rows(db_path, script_id)
    return meta


def replace_script_rows(db_path: Path, script_id: str, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    from control_plane.script_builder import _normalize_rows

    init_db(db_path)
    if get_script(db_path, script_id) is None:
        return []
    normalized = _normalize_rows(rows)
    with connect(db_path) as conn:
        conn.execute("DELETE FROM desk_script_rows WHERE script_id = ?", (script_id,))
        for row in normalized:
            conn.execute(
                """
                INSERT INTO desk_script_rows (
                  script_id, sort_order, phase, step_key, intent, agent_text,
                  customer_replies, branch_yes, branch_no, playbook_kind
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    script_id,
                    int(row["sortOrder"]),
                    row["phase"],
                    row["stepKey"],
                    row["intent"],
                    row["agentText"],
                    json.dumps(row["customerReplies"], ensure_ascii=False),
                    row["branchYes"],
                    row["branchNo"],
                    row["playbookKind"],
                ),
            )
        conn.execute("UPDATE desk_scripts SET updated_at = ? WHERE id = ?", (utcnow(), script_id))
        conn.commit()
    return list_script_rows(db_path, script_id)


def delete_script(db_path: Path, script_id: str) -> bool:
    init_db(db_path)
    desk = desk_settings(db_path)
    with connect(db_path) as conn:
        conn.execute("DELETE FROM desk_script_rows WHERE script_id = ?", (script_id,))
        cursor = conn.execute("DELETE FROM desk_scripts WHERE id = ?", (script_id,))
        conn.commit()
        deleted = cursor.rowcount > 0
    if deleted and desk.get("activeScriptId") == script_id:
        save_desk_settings(db_path, {"activeScriptId": ""})
        set_active_script(db_path, "")
    return deleted


def set_active_script(db_path: Path, script_id: str) -> dict[str, Any] | None:
    init_db(db_path)
    with connect(db_path) as conn:
        conn.execute("UPDATE desk_scripts SET active = 0")
        if script_id:
            row = conn.execute("SELECT id FROM desk_scripts WHERE id = ?", (script_id,)).fetchone()
            if row is None:
                return None
            conn.execute("UPDATE desk_scripts SET active = 1 WHERE id = ?", (script_id,))
        conn.commit()
    save_desk_settings(db_path, {"activeScriptId": script_id or ""})
    if not script_id:
        return {"id": "", "active": False}
    meta = get_script(db_path, script_id)
    if meta:
        meta["rows"] = list_script_rows(db_path, script_id)
    return meta


def get_active_script(db_path: Path) -> dict[str, Any] | None:
    init_db(db_path)
    desk = desk_settings(db_path)
    script_id = collapse(str(desk.get("activeScriptId") or ""))
    if not script_id:
        with connect(db_path) as conn:
            row = conn.execute(
                "SELECT * FROM desk_scripts WHERE active = 1 ORDER BY updated_at DESC LIMIT 1"
            ).fetchone()
        if row is None:
            return None
        script_id = row["id"]
    meta = get_script(db_path, script_id)
    if meta is None:
        return None
    meta["rows"] = list_script_rows(db_path, script_id)
    return meta


def replace_analysis(
    db_path: Path,
    recording_id: str,
    *,
    quality: int,
    status: str,
    outcome: str,
    aligned: bool,
    notes: list[str],
    turns: list[dict[str, Any]],
) -> dict[str, Any]:
    init_db(db_path)
    stamp = utcnow()
    with connect(db_path) as conn:
        conn.execute("DELETE FROM call_lessons WHERE recording_id = ?", (recording_id,))
        conn.execute("DELETE FROM voice_clips WHERE recording_id = ?", (recording_id,))
        conn.execute(
            """
            INSERT INTO call_analyses
              (recording_id, quality, status, outcome, aligned, notes, turns_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(recording_id) DO UPDATE SET
              quality = excluded.quality,
              status = excluded.status,
              outcome = excluded.outcome,
              aligned = excluded.aligned,
              notes = excluded.notes,
              turns_json = excluded.turns_json,
              created_at = excluded.created_at
            """,
            (
                recording_id,
                int(quality),
                status,
                outcome or "",
                1 if aligned else 0,
                json.dumps(notes, ensure_ascii=False),
                json.dumps(turns, ensure_ascii=False),
                stamp,
            ),
        )
        conn.commit()
    return get_analysis(db_path, recording_id) or {}


def get_analysis(db_path: Path, recording_id: str) -> dict[str, Any] | None:
    init_db(db_path)
    with connect(db_path) as conn:
        row = conn.execute("SELECT * FROM call_analyses WHERE recording_id = ?", (recording_id,)).fetchone()
    if row is None:
        return None
    try:
        notes = json.loads(row["notes"] or "[]")
    except json.JSONDecodeError:
        notes = []
    try:
        turns = json.loads(row["turns_json"] or "[]")
    except json.JSONDecodeError:
        turns = []
    return {
        "recordingId": row["recording_id"],
        "quality": int(row["quality"]),
        "status": row["status"],
        "outcome": row["outcome"],
        "aligned": bool(row["aligned"]),
        "notes": notes if isinstance(notes, list) else [],
        "turns": turns if isinstance(turns, list) else [],
        "createdAt": row["created_at"],
    }


def add_lesson(db_path: Path, lesson: dict[str, Any]) -> dict[str, Any]:
    init_db(db_path)
    lesson_id = uuid.uuid4().hex
    stamp = utcnow()
    with connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO call_lessons
              (id, recording_id, kind, phase, customer_text, agent_text, intent, outcome, quality, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                lesson_id,
                str(lesson.get("recordingId") or ""),
                str(lesson.get("kind") or "offer"),
                str(lesson.get("phase") or ""),
                collapse(str(lesson.get("customerText") or ""))[:240],
                collapse(str(lesson.get("agentText") or ""))[:500],
                str(lesson.get("intent") or "")[:40],
                str(lesson.get("outcome") or ""),
                int(lesson.get("quality") or 0),
                str(lesson.get("status") or "needs_review"),
                stamp,
            ),
        )
        conn.commit()
    return get_lesson(db_path, lesson_id) or {}


def get_lesson(db_path: Path, lesson_id: str) -> dict[str, Any] | None:
    init_db(db_path)
    with connect(db_path) as conn:
        row = conn.execute("SELECT * FROM call_lessons WHERE id = ?", (lesson_id,)).fetchone()
    if row is None:
        return None
    return _lesson(row)


def _lesson(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "recordingId": row["recording_id"],
        "kind": row["kind"],
        "phase": row["phase"],
        "customerText": row["customer_text"],
        "agentText": row["agent_text"],
        "intent": row["intent"],
        "outcome": row["outcome"],
        "quality": int(row["quality"]),
        "status": row["status"],
        "createdAt": row["created_at"],
    }


def list_lessons(db_path: Path, *, status: str = "", limit: int = 80) -> list[dict[str, Any]]:
    init_db(db_path)
    with connect(db_path) as conn:
        if status:
            rows = conn.execute(
                "SELECT * FROM call_lessons WHERE status = ? ORDER BY quality DESC, created_at DESC LIMIT ?",
                (status, max(1, int(limit))),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM call_lessons ORDER BY created_at DESC LIMIT ?",
                (max(1, int(limit)),),
            ).fetchall()
    return [_lesson(row) for row in rows]


def set_lesson_status(db_path: Path, lesson_id: str, status: str) -> dict[str, Any] | None:
    init_db(db_path)
    if status not in {"ready", "approved", "needs_review", "rejected"}:
        return get_lesson(db_path, lesson_id)
    with connect(db_path) as conn:
        conn.execute("UPDATE call_lessons SET status = ? WHERE id = ?", (status, lesson_id))
        conn.commit()
    return get_lesson(db_path, lesson_id)


def approve_recording_lessons(db_path: Path, recording_id: str) -> int:
    init_db(db_path)
    with connect(db_path) as conn:
        cursor = conn.execute(
            "UPDATE call_lessons SET status = 'approved' WHERE recording_id = ? AND status != 'rejected'",
            (recording_id,),
        )
        conn.execute(
            "UPDATE call_analyses SET status = 'approved' WHERE recording_id = ?",
            (recording_id,),
        )
        conn.commit()
        return int(cursor.rowcount or 0)


def usable_lessons(db_path: Path, limit: int = 200) -> list[dict[str, Any]]:
    init_db(db_path)
    with connect(db_path) as conn:
        rows = conn.execute(
            """
            SELECT * FROM call_lessons
            WHERE status IN ('ready', 'approved') AND agent_text != ''
            ORDER BY quality DESC, created_at DESC
            LIMIT ?
            """,
            (max(1, int(limit)),),
        ).fetchall()
    return [_lesson(row) for row in rows]


def add_voice_clip(db_path: Path, clip: dict[str, Any]) -> dict[str, Any]:
    init_db(db_path)
    clip_id = uuid.uuid4().hex
    stamp = utcnow()
    with connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO voice_clips
              (id, recording_id, role, text, stored_name, start_sec, end_sec, duration, outcome, created_at, agent_id, quality, phase)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                clip_id,
                str(clip.get("recordingId") or ""),
                "agent",
                collapse(str(clip.get("text") or ""))[:500],
                str(clip.get("storedName") or ""),
                float(clip.get("start") or 0),
                float(clip.get("end") or 0),
                float(clip.get("duration") or 0),
                str(clip.get("outcome") or ""),
                stamp,
                collapse(str(clip.get("agentId") or ""))[:80],
                int(clip.get("quality") or 0),
                collapse(str(clip.get("phase") or ""))[:40],
            ),
        )
        conn.commit()
    return get_voice_clip(db_path, clip_id) or {}


def get_voice_clip(db_path: Path, clip_id: str) -> dict[str, Any] | None:
    init_db(db_path)
    with connect(db_path) as conn:
        row = conn.execute("SELECT * FROM voice_clips WHERE id = ?", (clip_id,)).fetchone()
    if row is None:
        return None
    return _clip(row)


def _clip(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "recordingId": row["recording_id"],
        "role": row["role"],
        "text": row["text"],
        "storedName": row["stored_name"],
        "start": float(row["start_sec"]),
        "end": float(row["end_sec"]),
        "duration": float(row["duration"]),
        "outcome": row["outcome"],
        "createdAt": row["created_at"],
        "agentId": row["agent_id"] if "agent_id" in row.keys() else "",
        "quality": int(row["quality"]) if "quality" in row.keys() else 0,
        "phase": row["phase"] if "phase" in row.keys() else "",
    }


def list_voice_clips(db_path: Path, limit: int = 5000) -> list[dict[str, Any]]:
    init_db(db_path)
    with connect(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM voice_clips WHERE role = 'agent' ORDER BY created_at DESC LIMIT ?",
            (max(1, int(limit)),),
        ).fetchall()
    return [_clip(row) for row in rows]


def delete_recording_clips(db_path: Path, recording_id: str) -> list[str]:
    names = voice_clip_files(db_path, recording_id)
    init_db(db_path)
    with connect(db_path) as conn:
        conn.execute("DELETE FROM voice_clips WHERE recording_id = ?", (recording_id,))
        conn.commit()
    return names


def voice_clip_files(db_path: Path, recording_id: str) -> list[str]:
    init_db(db_path)
    with connect(db_path) as conn:
        rows = conn.execute(
            "SELECT stored_name FROM voice_clips WHERE recording_id = ?",
            (recording_id,),
        ).fetchall()
    return [str(row["stored_name"]) for row in rows if row["stored_name"]]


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
    "activeScriptId": "",
    "agentId": "",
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
    current["activeScriptId"] = collapse(str(current.get("activeScriptId") or ""))[:64]
    current["agentId"] = collapse(str(current.get("agentId") or ""))[:80]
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
    keys = row.keys()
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
        "sha256": row["sha256"] if "sha256" in keys else "",
    }


def add_voice_audit(db_path: Path, action: str, detail: str = "", actor: str = "operator") -> dict[str, Any]:
    init_db(db_path)
    item_id = uuid.uuid4().hex
    stamp = utcnow()
    with connect(db_path) as conn:
        conn.execute(
            "INSERT INTO voice_audit (id, action, actor, detail, created_at) VALUES (?, ?, ?, ?, ?)",
            (item_id, collapse(action)[:80], collapse(actor)[:80], collapse(detail)[:500], stamp),
        )
        conn.commit()
    return {"id": item_id, "action": action, "detail": detail, "createdAt": stamp}


def save_agent_consent(
    db_path: Path,
    agent_id: str,
    *,
    agreed: bool,
    scope: str = "clip-and-clone",
    challenge_phrase: str = "",
    challenge_ok: bool = False,
) -> dict[str, Any]:
    init_db(db_path)
    stamp = utcnow()
    with connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO voice_agent_consents
              (agent_id, role, agreed, scope, agreed_at, revoked, challenge_phrase, challenge_ok)
            VALUES (?, 'agent', ?, ?, ?, 0, ?, ?)
            ON CONFLICT(agent_id) DO UPDATE SET
              agreed = excluded.agreed,
              scope = excluded.scope,
              agreed_at = excluded.agreed_at,
              revoked = 0,
              challenge_phrase = excluded.challenge_phrase,
              challenge_ok = excluded.challenge_ok
            """,
            (
                collapse(agent_id)[:80],
                1 if agreed else 0,
                collapse(scope)[:80],
                stamp,
                collapse(challenge_phrase)[:400],
                1 if challenge_ok else 0,
            ),
        )
        conn.commit()
    return get_agent_consent(db_path, agent_id) or {}


def get_agent_consent(db_path: Path, agent_id: str) -> dict[str, Any] | None:
    init_db(db_path)
    with connect(db_path) as conn:
        row = conn.execute("SELECT * FROM voice_agent_consents WHERE agent_id = ?", (collapse(agent_id),)).fetchone()
    if row is None:
        return None
    keys = set(row.keys())
    return {
        "agentId": row["agent_id"],
        "role": row["role"],
        "agreed": bool(row["agreed"]),
        "scope": row["scope"],
        "agreedAt": row["agreed_at"],
        "revoked": bool(row["revoked"]),
        "challengePhrase": row["challenge_phrase"] if "challenge_phrase" in keys else "",
        "challengeOk": bool(row["challenge_ok"]) if "challenge_ok" in keys else False,
    }


def add_playback_log(db_path: Path, *, session_id: str, source: str, clip_id: str, text: str) -> None:
    init_db(db_path)
    with connect(db_path) as conn:
        conn.execute(
            "INSERT INTO voice_playback_log (id, session_id, source, clip_id, text, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (uuid.uuid4().hex, session_id, source, clip_id, collapse(text)[:400], utcnow()),
        )
        conn.commit()


def add_stt_correction(db_path: Path, machine: str, human: str, recording_id: str = "") -> dict[str, Any]:
    init_db(db_path)
    item_id = uuid.uuid4().hex
    stamp = utcnow()
    with connect(db_path) as conn:
        conn.execute(
            "INSERT INTO voice_stt_corrections (id, machine_text, human_text, recording_id, created_at) VALUES (?, ?, ?, ?, ?)",
            (item_id, collapse(machine)[:500], collapse(human)[:500], recording_id, stamp),
        )
        conn.commit()
    return {"id": item_id, "machine": machine, "human": human, "createdAt": stamp}


def get_recording_by_sha(db_path: Path, sha256: str) -> dict[str, Any] | None:
    digest = collapse(sha256)[:64]
    if not digest:
        return None
    init_db(db_path)
    with connect(db_path) as conn:
        try:
            row = conn.execute("SELECT * FROM call_recordings WHERE sha256 = ? LIMIT 1", (digest,)).fetchone()
        except sqlite3.OperationalError:
            return None
    if row is None:
        return None
    return _recording(row)


def set_recording_sha(db_path: Path, recording_id: str, sha256: str) -> None:
    digest = collapse(sha256)[:64]
    if not digest:
        return
    init_db(db_path)
    with connect(db_path) as conn:
        try:
            conn.execute("UPDATE call_recordings SET sha256 = ? WHERE id = ?", (digest, recording_id))
            conn.commit()
        except sqlite3.OperationalError:
            pass


def save_pc_analysis(
    db_path: Path,
    recording_id: str,
    *,
    quality: int,
    status: str,
    outcome: str,
    aligned: bool,
    notes: list[str],
    turns: list[dict[str, Any]],
) -> dict[str, Any]:
    init_db(db_path)
    stamp = utcnow()
    with connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO call_analyses
              (recording_id, quality, status, outcome, aligned, notes, turns_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(recording_id) DO UPDATE SET
              quality = excluded.quality,
              status = excluded.status,
              outcome = excluded.outcome,
              aligned = excluded.aligned,
              notes = excluded.notes,
              turns_json = excluded.turns_json,
              created_at = excluded.created_at
            """,
            (
                recording_id,
                int(quality),
                status,
                outcome or "",
                1 if aligned else 0,
                json.dumps(notes, ensure_ascii=False),
                json.dumps(turns, ensure_ascii=False),
                stamp,
            ),
        )
        conn.commit()
    return get_analysis(db_path, recording_id) or {}


def count_lessons_for_recording(db_path: Path, recording_id: str) -> int:
    init_db(db_path)
    with connect(db_path) as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM call_lessons WHERE recording_id = ?",
            (recording_id,),
        ).fetchone()
    return int(row["n"] if row else 0)


def upsert_pc_research(
    db_path: Path,
    *,
    kind: str,
    key: str,
    payload: Any,
    recording_id: str = "",
    sha256: str = "",
    source: str = "pc",
) -> dict[str, Any]:
    init_db(db_path)
    kind_key = collapse(kind)[:40] or "report"
    item_key = collapse(key)[:180] or kind_key
    stamp = utcnow()
    blob = json.dumps(payload, ensure_ascii=False)
    item_id = hashlib.sha256(f"{kind_key}|{item_key}".encode("utf-8")).hexdigest()[:32]
    with connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO pc_research
              (id, kind, source, recording_id, key, sha256, payload, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
              payload = excluded.payload,
              sha256 = excluded.sha256,
              recording_id = excluded.recording_id,
              source = excluded.source,
              updated_at = excluded.updated_at
            """,
            (
                item_id,
                kind_key,
                collapse(source)[:40] or "pc",
                recording_id,
                item_key,
                collapse(sha256)[:64],
                blob,
                stamp,
                stamp,
            ),
        )
        conn.commit()
    return get_pc_research(db_path, item_id) or {"id": item_id, "kind": kind_key, "key": item_key}


def get_pc_research(db_path: Path, item_id: str) -> dict[str, Any] | None:
    init_db(db_path)
    with connect(db_path) as conn:
        row = conn.execute("SELECT * FROM pc_research WHERE id = ?", (item_id,)).fetchone()
    if row is None:
        return None
    return _research(row)


def list_pc_research(db_path: Path, *, kind: str = "", limit: int = 200) -> list[dict[str, Any]]:
    init_db(db_path)
    with connect(db_path) as conn:
        if kind:
            rows = conn.execute(
                "SELECT * FROM pc_research WHERE kind = ? ORDER BY updated_at DESC LIMIT ?",
                (collapse(kind)[:40], max(1, int(limit))),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM pc_research ORDER BY updated_at DESC LIMIT ?",
                (max(1, int(limit)),),
            ).fetchall()
    return [_research(row) for row in rows]


def _research(row: sqlite3.Row) -> dict[str, Any]:
    try:
        payload = json.loads(row["payload"] or "{}")
    except json.JSONDecodeError:
        payload = {}
    return {
        "id": row["id"],
        "kind": row["kind"],
        "source": row["source"],
        "recordingId": row["recording_id"],
        "key": row["key"],
        "sha256": row["sha256"],
        "payload": payload,
        "createdAt": row["created_at"],
        "updatedAt": row["updated_at"],
    }


def upsert_voice_render(
    db_path: Path,
    *,
    text_norm: str,
    agent_id: str,
    stored_name: str,
    engine: str,
    coverage: float,
    pitch_hz: float,
    rate: float,
    sha256: str = "",
    purpose: str = "",
    phase: str = "",
    order_key: str = "",
) -> dict[str, Any]:
    init_db(db_path)
    stamp = utcnow()
    norm = collapse(text_norm)[:400]
    agent = collapse(agent_id)[:80]
    item_id = hashlib.sha256(f"{norm}|{agent}".encode("utf-8")).hexdigest()[:32]
    with connect(db_path) as conn:
        existing = conn.execute("SELECT id FROM pc_voice_renders WHERE id = ?", (item_id,)).fetchone()
        if existing:
            conn.execute(
                """
                UPDATE pc_voice_renders
                SET stored_name = ?, engine = ?, coverage = ?, pitch_hz = ?, rate = ?, sha256 = ?,
                    created_at = ?, purpose = ?, phase = ?, order_key = ?
                WHERE id = ?
                """,
                (
                    stored_name,
                    collapse(engine)[:40],
                    float(coverage),
                    float(pitch_hz),
                    float(rate),
                    collapse(sha256)[:64],
                    stamp,
                    collapse(purpose)[:40],
                    collapse(phase)[:40],
                    collapse(order_key)[:40],
                    item_id,
                ),
            )
        else:
            conn.execute(
                """
                INSERT INTO pc_voice_renders
                  (id, text_norm, agent_id, stored_name, engine, coverage, pitch_hz, rate, sha256, created_at, purpose, phase, order_key)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    item_id,
                    norm,
                    agent,
                    stored_name,
                    collapse(engine)[:40],
                    float(coverage),
                    float(pitch_hz),
                    float(rate),
                    collapse(sha256)[:64],
                    stamp,
                    collapse(purpose)[:40],
                    collapse(phase)[:40],
                    collapse(order_key)[:40],
                ),
            )
        conn.commit()
    return get_voice_render(db_path, item_id) or {}


def get_voice_render(db_path: Path, render_id: str) -> dict[str, Any] | None:
    init_db(db_path)
    with connect(db_path) as conn:
        row = conn.execute("SELECT * FROM pc_voice_renders WHERE id = ?", (render_id,)).fetchone()
    if row is None:
        return None
    return _render_row(row)


def get_voice_render_by_text(db_path: Path, text_norm: str, agent_id: str = "") -> dict[str, Any] | None:
    init_db(db_path)
    with connect(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM pc_voice_renders WHERE text_norm = ? AND agent_id = ? ORDER BY created_at DESC LIMIT 1",
            (collapse(text_norm)[:400], collapse(agent_id)[:80]),
        ).fetchone()
    if row is None:
        return None
    return _render_row(row)


def _render_row(row: sqlite3.Row) -> dict[str, Any]:
    keys = set(row.keys())
    return {
        "id": row["id"],
        "textNorm": row["text_norm"],
        "agentId": row["agent_id"],
        "storedName": row["stored_name"],
        "engine": row["engine"],
        "coverage": float(row["coverage"]),
        "pitchHz": float(row["pitch_hz"]),
        "rate": float(row["rate"]),
        "sha256": row["sha256"],
        "createdAt": row["created_at"],
        "purpose": row["purpose"] if "purpose" in keys else "",
        "phase": row["phase"] if "phase" in keys else "",
        "orderKey": row["order_key"] if "order_key" in keys else "",
    }


def list_voice_renders(db_path: Path, *, order_key: str = "", limit: int = 200) -> list[dict[str, Any]]:
    init_db(db_path)
    with connect(db_path) as conn:
        if collapse(order_key):
            rows = conn.execute(
                "SELECT * FROM pc_voice_renders WHERE order_key = ? ORDER BY created_at DESC LIMIT ?",
                (collapse(order_key)[:40], limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM pc_voice_renders ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
    return [_render_row(row) for row in rows]


def add_mos_score(db_path: Path, clip_id: str, score: int, note: str = "") -> dict[str, Any]:
    init_db(db_path)
    item_id = uuid.uuid4().hex
    stamp = utcnow()
    with connect(db_path) as conn:
        conn.execute(
            "INSERT INTO voice_mos (id, clip_id, score, note, created_at) VALUES (?, ?, ?, ?, ?)",
            (item_id, clip_id, max(1, min(5, int(score))), collapse(note)[:240], stamp),
        )
        conn.commit()
    return {"id": item_id, "clipId": clip_id, "score": score, "createdAt": stamp}


def list_mos_scores(db_path: Path, *, clip_id: str = "", limit: int = 100) -> list[int]:
    init_db(db_path)
    with connect(db_path) as conn:
        if collapse(clip_id):
            rows = conn.execute(
                "SELECT score FROM voice_mos WHERE clip_id = ? ORDER BY created_at DESC LIMIT ?",
                (clip_id, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT score FROM voice_mos ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
    return [int(row["score"]) for row in rows]
