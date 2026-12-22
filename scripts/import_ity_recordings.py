#!/usr/bin/env python3
"""Tải ghi âm từ ITY Report (cms-report.ity.vn) và đẩy vào hub gọi chốt đơn (ghiam).

Mật khẩu: dùng biến môi trường, không ghi vào repo.

  export ITY_USERNAME=c89394
  export ITY_PASSWORD='...'
  export GHIAM_HUB_URL=https://your-vps:8088   # hoặc http://127.0.0.1:8091
  export GHIAM_TOKEN=...                        # CONTROL_TOKEN (Bearer), tùy chọn nếu hub không bật token

  .venv/bin/python scripts/import_ity_recordings.py --analyze-all

Nhiều tài khoản: chạy lần lượt với ITY_USERNAME khác hoặc dùng --accounts-file (mỗi dòng user:pass).
"""

from __future__ import annotations

import argparse
import json
import os
import ssl
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import httpx

# recordingfile.ity.vn không gửi chứng chỉ trung gian, và file chỉ trả WAV khi có header của trang báo cáo.
ITY_RECORDING_API_KEY = os.environ.get("ITY_RECORDING_API_KEY") or "a687e5de-e579-4da7-9823-4a562bf8d43d"
ITY_RECORDING_REFERER = "https://cms-report.ity.vn/"

ITY_API = os.environ.get("ITY_API_BASE", "https://be-report.ity.vn/api/v1")
ITY_LOGIN = f"{ITY_API}/auth/login"
ITY_LIST = f"{ITY_API}/cdr-recording-call"
ITY_URL = f"{ITY_API}/cdr-url-recording"

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_STATE = ROOT / "data" / "ity_import_state.json"


def _hub_url() -> str:
    return (os.environ.get("GHIAM_HUB_URL") or os.environ.get("CONTROL_HUB_URL") or "http://127.0.0.1:8088").rstrip("/")


def _hub_headers() -> dict[str, str]:
    token = os.environ.get("GHIAM_TOKEN") or os.environ.get("CONTROL_TOKEN") or ""
    if token:
        return {"Authorization": f"Bearer {token}"}
    return {}


def load_state(path: Path) -> set[str]:
    if not path.is_file():
        return set()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return set(data.get("uniqueids") or [])
    except json.JSONDecodeError:
        return set()


def save_state(path: Path, uniqueids: set[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"uniqueids": sorted(uniqueids)}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def ity_login(client: httpx.Client, username: str, password: str) -> str:
    resp = client.post(ITY_LOGIN, json={"username": username, "password": password})
    resp.raise_for_status()
    body = resp.json()
    if body.get("code") != 200:
        raise RuntimeError(body.get("message") or "Đăng nhập ITY thất bại.")
    token = (body.get("data") or {}).get("token")
    if not token:
        raise RuntimeError("ITY không trả token.")
    return str(token)


def list_recordings_page(
    client: httpx.Client,
    token: str,
    *,
    page: int,
    limit: int,
    direction: str,
    searchby: str,
) -> tuple[list[dict[str, Any]], int]:
    headers = {"authorization": f"Token {token}"}
    params: dict[str, Any] = {
        "page": page,
        "limit": limit,
        "searchby": searchby,
    }
    if direction and direction != "all":
        params["direction"] = direction
    resp = client.get(ITY_LIST, params=params, headers=headers)
    resp.raise_for_status()
    body = resp.json()
    rows = list(body.get("data") or [])
    total = int(body.get("count") or 0)
    return rows, total


def recording_download_url(client: httpx.Client, token: str, row: dict[str, Any]) -> str:
    headers = {"authorization": f"Token {token}"}
    payload = {
        "call_date": row.get("calldate"),
        "recording_file": row.get("file"),
        "billsec": row.get("billsec"),
        "uniqueid": row.get("uniqueid"),
    }
    resp = client.post(ITY_URL, json=payload, headers=headers)
    resp.raise_for_status()
    body = resp.json()
    url = (body.get("data") or "").strip()
    if not url:
        raise RuntimeError(f"Không lấy được URL ghi âm cho {row.get('uniqueid')}")
    return url


def hub_upload(
    client: httpx.Client,
    *,
    audio_bytes: bytes,
    filename: str,
    phone: str,
    purpose: str,
) -> dict[str, Any]:
    hub = _hub_url()
    files = {"file": (filename, audio_bytes, "audio/wav")}
    data = {"phone": phone, "purpose": purpose}
    resp = client.post(f"{hub}/v1/calls/recordings", files=files, data=data, headers=_hub_headers())
    resp.raise_for_status()
    return resp.json()


def ity_ssl_context() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    extra = Path(__file__).resolve().with_name("ity-recording-ca.pem")
    if extra.is_file():
        ctx.load_verify_locations(cafile=str(extra))
    return ctx


def ity_client() -> httpx.Client:
    timeout = httpx.Timeout(120.0, connect=60.0)
    return httpx.Client(timeout=timeout, follow_redirects=True, verify=ity_ssl_context())


class EmptyRecording(RuntimeError):
    """ITY trả WAV 44 byte, chỉ có header, không có mẫu âm thanh."""


def download_audio(client: httpx.Client, url: str, *, retries: int = 4) -> bytes:
    last_exc: Exception | None = None
    headers = {
        "x-api-key": ITY_RECORDING_API_KEY,
        "referer": ITY_RECORDING_REFERER,
    }
    for attempt in range(max(1, retries)):
        try:
            resp = client.get(url, headers=headers, timeout=120.0)
            resp.raise_for_status()
            data = resp.content
            if data[:4] == b"RIFF" and len(data) <= 44:
                raise EmptyRecording("ITY trả file ghi âm trống, không có tiếng")
            if len(data) < 100 or data[:4] != b"RIFF":
                raise RuntimeError("file ghi âm không phải WAV")
            return data
        except EmptyRecording:
            raise
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            time.sleep(min(30, 2**attempt))
    raise RuntimeError(f"Không tải được ghi âm sau {retries} lần: {last_exc}")


def hub_analyze_all(client: httpx.Client) -> dict[str, Any]:
    hub = _hub_url()
    resp = client.post(f"{hub}/v1/calls/recordings/analyze-all", headers=_hub_headers())
    resp.raise_for_status()
    return resp.json()


def parse_accounts_file(path: Path) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if ":" not in line:
            raise ValueError(f"Dòng không hợp lệ (cần user:pass): {line[:40]}")
        user, pwd = line.split(":", 1)
        pairs.append((user.strip(), pwd))
    return pairs


def accounts_from_env() -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    seen: set[str] = set()

    def add(user: str, pwd: str) -> None:
        name = (user or "").strip()
        secret = pwd or ""
        if name and secret and name not in seen:
            seen.add(name)
            found.append((name, secret))

    add(
        os.environ.get("ITY_USERNAME") or os.environ.get("ITY_USER") or "",
        os.environ.get("ITY_PASSWORD") or os.environ.get("ITY_PASS") or "",
    )
    add(
        os.environ.get("ITY_USERNAME_2") or os.environ.get("ITY_USER_2") or "",
        os.environ.get("ITY_PASSWORD_2") or os.environ.get("ITY_PASS_2") or "",
    )
    accounts_file = os.environ.get("ITY_ACCOUNTS_FILE") or ""
    if accounts_file:
        path = Path(accounts_file)
        if path.is_file():
            for user, pwd in parse_accounts_file(path):
                add(user, pwd)
    return found


def row_has_talk(row: dict[str, Any]) -> bool:
    try:
        billsec = int(row.get("billsec") or 0)
    except (TypeError, ValueError):
        billsec = 0
    status = str(row.get("status") or "").upper()
    return billsec > 0 or status == "ANSWERED"


def sort_download_jobs(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Cuộc gọi có thoại đi trước, mới nhất trước, để file dùng được về sớm."""
    ordered = list(rows)
    ordered.sort(key=lambda row: str(row.get("calldate") or ""), reverse=True)
    ordered.sort(key=lambda row: 0 if row_has_talk(row) else 1)
    return ordered


def list_all_recordings(
    client: httpx.Client,
    token: str,
    *,
    direction: str,
    page_size: int,
) -> tuple[list[dict[str, Any]], int]:
    rows_all: list[dict[str, Any]] = []
    seen: set[str] = set()
    page = 1
    total = 0
    limit = max(1, min(int(page_size or 200), 500))
    while True:
        rows, total = list_recordings_page(
            client,
            token,
            page=page,
            limit=limit,
            direction=direction,
            searchby="destination",
        )
        if not rows:
            break
        for row in rows:
            uid = str(row.get("uniqueid") or "")
            if not uid or uid in seen:
                continue
            seen.add(uid)
            rows_all.append(row)
        if page * limit >= total:
            break
        page += 1
    return rows_all, total


def download_ity_to_folder(
    folder: Path,
    *,
    direction: str = "all",
    max_records: int = 0,
    page_size: int = 200,
    retries: int = 4,
    sleep_ms: int = 0,
    workers: int = 4,
    accounts: list[tuple[str, str]] | None = None,
    progress: Any = None,
) -> dict[str, int]:
    """Tải WAV ITY về thư mục local. Không đẩy hub."""
    accounts = list(accounts or accounts_from_env())
    if not accounts:
        raise RuntimeError("Thiếu ITY_USERNAME / ITY_PASSWORD.")
    folder.mkdir(parents=True, exist_ok=True)
    state_path = folder / "ity_download_state.json"
    state = load_state(state_path)
    imported = skipped = failed = empty = 0
    listed = 0
    total_bytes = 0
    lock = threading.Lock()
    worker_count = max(1, min(int(workers or 1), 8))

    def emit(*, current: str = "", phase: str = "downloading", total: int = 0) -> None:
        if progress is None:
            return
        payload = {
            "source": "ity",
            "phase": phase,
            "account": current and current.split(":", 1)[0] or "",
            "listed": listed or total,
            "downloaded": imported,
            "imported": imported,
            "skipped": skipped,
            "failed": failed,
            "empty": empty,
            "bytes": total_bytes,
            "current": current,
            "total": listed or total,
        }
        progress(payload)

    def save_one(username: str, token: str, row: dict[str, Any]) -> str:
        uid = str(row.get("uniqueid") or "")
        dest = folder / f"{uid}.wav"
        meta = folder / f"{uid}.json"
        with ity_client() as client:
            url = recording_download_url(client, token, row)
            audio = download_audio(client, url, retries=retries)
        dest.write_bytes(audio)
        meta.write_text(
            json.dumps(
                {
                    "uniqueid": uid,
                    "phone": row.get("destination") or row.get("source") or "",
                    "calldate": row.get("calldate"),
                    "billsec": row.get("billsec"),
                    "status": row.get("status"),
                    "direction": row.get("direction") or direction,
                    "account": username,
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        if sleep_ms > 0:
            time.sleep(sleep_ms / 1000.0)
        return f"{dest.name}:{len(audio)}"

    with ity_client() as client:
        for username, password in accounts:
            token = ity_login(client, username, password)
            emit(current=username, phase="listing")
            rows, total = list_all_recordings(client, token, direction=direction, page_size=page_size)
            listed += int(total or len(rows))
            jobs: list[dict[str, Any]] = []
            for row in rows:
                uid = str(row.get("uniqueid") or "")
                dest = folder / f"{uid}.wav"
                if uid in state or dest.is_file():
                    skipped += 1
                    continue
                jobs.append(row)
            jobs = sort_download_jobs(jobs)
            if max_records > 0:
                jobs = jobs[: max(0, max_records - imported)]
            emit(current=username, phase="downloading", total=total)

            def _finish(kind: str, uid: str, detail: str = "") -> None:
                nonlocal imported, failed, empty, total_bytes
                with lock:
                    if kind == "saved":
                        name, size_text = detail.split(":", 1)
                        imported += 1
                        total_bytes += int(size_text)
                        state.add(uid)
                        print(f"[{username}] lưu {name} ({size_text} bytes)", flush=True)
                        emit(current=name, total=total)
                    elif kind == "empty":
                        empty += 1
                        state.add(uid)
                        print(f"[{username}] bỏ qua {uid}: ghi âm trống", flush=True)
                        emit(current=uid, total=total)
                    else:
                        failed += 1
                        print(f"[{username}] ! {uid}: {detail}", file=sys.stderr, flush=True)
                        emit(current=uid, total=total)
                    if (imported + empty) % 25 == 0:
                        save_state(state_path, state)

            if worker_count == 1 or len(jobs) <= 1:
                for row in jobs:
                    uid = str(row.get("uniqueid") or "")
                    try:
                        detail = save_one(username, token, row)
                        _finish("saved", uid, detail)
                    except EmptyRecording:
                        _finish("empty", uid)
                    except Exception as exc:  # noqa: BLE001
                        _finish("failed", uid, str(exc))
                    if max_records > 0 and imported >= max_records:
                        break
            else:
                with ThreadPoolExecutor(max_workers=worker_count) as pool:
                    futures = {pool.submit(save_one, username, token, row): row for row in jobs}
                    for future in as_completed(futures):
                        row = futures[future]
                        uid = str(row.get("uniqueid") or "")
                        try:
                            detail = future.result()
                            _finish("saved", uid, detail)
                        except EmptyRecording:
                            _finish("empty", uid)
                        except Exception as exc:  # noqa: BLE001
                            _finish("failed", uid, str(exc))
            if max_records > 0 and imported >= max_records:
                break
    save_state(state_path, state)
    emit(phase="idle")
    return {
        "imported": imported,
        "downloaded": imported,
        "skipped": skipped,
        "failed": failed,
        "empty": empty,
        "total": listed,
        "listed": listed,
        "bytes": total_bytes,
    }


def hub_existing_names(client: httpx.Client) -> set[str]:
    names: set[str] = set()
    offset = 0
    while offset < 200000:
        resp = client.get(
            f"{_hub_url()}/v1/calls/recordings",
            params={"limit": 500, "offset": offset},
            headers=_hub_headers(),
            timeout=60.0,
        )
        resp.raise_for_status()
        body = resp.json()
        items = list(body.get("items") or [])
        for item in items:
            name = str(item.get("originalName") or "").strip()
            if name:
                names.add(name)
        if len(items) < 500:
            break
        offset += len(items)
    return names


def ingest_folder_to_hub(folder: Path, *, purpose: str = "close_order") -> dict[str, int]:
    """Đưa WAV đã tải lên hub, bỏ file đã có theo tên gốc."""
    uploaded = skipped = failed = 0
    with httpx.Client(timeout=httpx.Timeout(120.0, connect=20.0), follow_redirects=True) as client:
        have = hub_existing_names(client)
        for wav in sorted(folder.glob("*.wav")):
            if wav.name in have or wav.stat().st_size <= 44:
                skipped += 1
                continue
            phone = ""
            meta_path = wav.with_suffix(".json")
            if meta_path.is_file():
                try:
                    meta = json.loads(meta_path.read_text(encoding="utf-8"))
                    phone = str(meta.get("phone") or "")
                except json.JSONDecodeError:
                    phone = ""
            try:
                hub_upload(
                    client,
                    audio_bytes=wav.read_bytes(),
                    filename=wav.name,
                    phone=phone,
                    purpose=purpose,
                )
                uploaded += 1
                have.add(wav.name)
            except Exception as exc:  # noqa: BLE001
                failed += 1
                print(f"hub ! {wav.name}: {exc}", file=sys.stderr, flush=True)
    return {"uploaded": uploaded, "skipped": skipped, "failed": failed}


def import_account(
    client: httpx.Client,
    username: str,
    password: str,
    *,
    state: set[str],
    args: argparse.Namespace,
) -> tuple[int, int, int]:
    token = ity_login(client, username, password)
    imported = skipped = failed = 0
    page = 1
    total = 0
    max_pages = args.max_pages
    if args.max_records > 0:
        max_pages = max(max_pages, (args.max_records + args.page_size - 1) // args.page_size)

    while True:
        rows, total = list_recordings_page(
            client,
            token,
            page=page,
            limit=args.page_size,
            direction=args.direction,
            searchby=args.searchby,
        )
        if not rows:
            break
        for row in rows:
            uid = str(row.get("uniqueid") or "")
            if not uid:
                continue
            if uid in state:
                skipped += 1
                continue
            if args.max_records > 0 and imported >= args.max_records:
                return imported, skipped, failed
            try:
                url = recording_download_url(client, token, row)
                audio = download_audio(client, url, retries=args.retries)
                fname = str(row.get("file") or f"{uid}.wav")
                phone = str(row.get("destination") or row.get("source") or "")
                rec = hub_upload(
                    client,
                    audio_bytes=audio,
                    filename=fname,
                    phone=phone,
                    purpose=args.purpose,
                )
                state.add(uid)
                imported += 1
                rid = rec.get("id") or rec.get("recordingId") or ""
                print(
                    f"[{username}] + {uid} -> hub {rid} ({len(audio)} bytes) "
                    f"{row.get('calldate')} {phone}",
                    flush=True,
                )
                if args.analyze_each and rid:
                    client.post(
                        f"{_hub_url()}/v1/calls/recordings/{rid}/analyze",
                        headers=_hub_headers(),
                        timeout=120,
                    )
            except EmptyRecording:
                skipped += 1
                state.add(uid)
                print(f"[{username}] bỏ qua {uid}: ghi âm trống", flush=True)
            except Exception as exc:  # noqa: BLE001 — log và tiếp tục batch
                failed += 1
                print(f"[{username}] ! {uid}: {exc}", file=sys.stderr, flush=True)
            if args.sleep_ms > 0:
                time.sleep(args.sleep_ms / 1000.0)
        if page * args.page_size >= total:
            break
        page += 1
        if max_pages and page > max_pages:
            break
    print(f"[{username}] tổng ITY: {total}, đã nhập phiên này: {imported}, bỏ qua: {skipped}, lỗi: {failed}")
    return imported, skipped, failed


def export_manifest(
    client: httpx.Client,
    username: str,
    password: str,
    out_path: Path,
    *,
    args: argparse.Namespace,
) -> int:
    """Chỉ lấy metadata + URL (chạy được trên VPS). Tải bytes nên chạy trên PC VN."""
    token = ity_login(client, username, password)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    written = 0
    page = 1
    total = 0
    with out_path.open("a", encoding="utf-8") as fh:
        while True:
            rows, total = list_recordings_page(
                client,
                token,
                page=page,
                limit=args.page_size,
                direction=args.direction,
                searchby=args.searchby,
            )
            if not rows:
                break
            for row in rows:
                if args.max_records > 0 and written >= args.max_records:
                    print(f"Đã ghi {written} dòng manifest (giới hạn).")
                    return written
                try:
                    url = recording_download_url(client, token, row)
                    entry = {
                        "account": username,
                        "uniqueid": row.get("uniqueid"),
                        "calldate": row.get("calldate"),
                        "destination": row.get("destination"),
                        "source": row.get("source"),
                        "file": row.get("file"),
                        "billsec": row.get("billsec"),
                        "status": row.get("status"),
                        "url": url,
                    }
                    fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
                    written += 1
                except Exception as exc:  # noqa: BLE001
                    print(f"[{username}] manifest ! {row.get('uniqueid')}: {exc}", file=sys.stderr)
                if args.sleep_ms > 0:
                    time.sleep(args.sleep_ms / 1000.0)
            if page * args.page_size >= total:
                break
            page += 1
    print(f"[{username}] manifest: {written} dòng / {total} cuộc gọi ITY -> {out_path}")
    return written


def import_from_manifest(client: httpx.Client, manifest: Path, state: set[str], args: argparse.Namespace) -> tuple[int, int, int]:
    imported = skipped = failed = 0
    for line in manifest.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        entry = json.loads(line)
        uid = str(entry.get("uniqueid") or "")
        if not uid or uid in state:
            skipped += 1
            continue
        if args.max_records > 0 and imported >= args.max_records:
            break
        try:
            url = str(entry.get("url") or "")
            audio = download_audio(client, url, retries=args.retries)
            fname = str(entry.get("file") or f"{uid}.wav")
            phone = str(entry.get("destination") or entry.get("source") or "")
            rec = hub_upload(
                client,
                audio_bytes=audio,
                filename=fname,
                phone=phone,
                purpose=args.purpose,
            )
            state.add(uid)
            imported += 1
            rid = rec.get("id") or ""
            print(f"manifest + {uid} -> {rid} ({len(audio)} bytes)", flush=True)
        except EmptyRecording:
            skipped += 1
            state.add(uid)
            print(f"manifest bỏ qua {uid}: ghi âm trống", flush=True)
        except Exception as exc:  # noqa: BLE001
            failed += 1
            print(f"manifest ! {uid}: {exc}", file=sys.stderr, flush=True)
    return imported, skipped, failed


def main() -> int:
    parser = argparse.ArgumentParser(description="Nhập ghi âm ITY vào hub gọi chốt đơn ghiam")
    parser.add_argument("--accounts-file", type=Path, help="File user:pass (mỗi dòng), không commit file này")
    parser.add_argument("--state-file", type=Path, default=DEFAULT_STATE)
    parser.add_argument("--page-size", type=int, default=200)
    parser.add_argument("--max-pages", type=int, default=0, help="0 = hết dữ liệu")
    parser.add_argument("--max-records", type=int, default=0, help="0 = không giới hạn")
    parser.add_argument("--direction", default="all", choices=("outgoing", "incoming", "all"))
    parser.add_argument("--searchby", default="destination")
    parser.add_argument("--purpose", default="close_order")
    parser.add_argument("--sleep-ms", type=int, default=0, help="Nghỉ giữa mỗi file để tránh nghẽn")
    parser.add_argument("--workers", type=int, default=4, help="Số file tải song song")
    parser.add_argument("--download-dir", type=Path, help="Chỉ tải WAV về thư mục này, không đẩy hub")
    parser.add_argument("--ingest-hub", action="store_true", help="Sau khi tải, đưa file mới lên hub")
    parser.add_argument("--watch-sec", type=int, default=0, help="Lặp lại sau N giây. 0 = chạy một lần")
    parser.add_argument("--analyze-each", action="store_true", help="Gọi analyze sau từng file (chậm)")
    parser.add_argument("--analyze-all", action="store_true", help="Sau khi tải xong, analyze-all trên hub")
    parser.add_argument("--retries", type=int, default=4, help="Số lần thử tải file WAV")
    parser.add_argument(
        "--export-manifest",
        type=Path,
        metavar="FILE.jsonl",
        help="Chỉ xuất manifest (URL + metadata); không tải WAV. Có thể chạy trên VPS.",
    )
    parser.add_argument(
        "--import-manifest",
        type=Path,
        metavar="FILE.jsonl",
        help="Tải WAV từ manifest đã xuất (nên chạy trên PC có mạng VN).",
    )
    args = parser.parse_args()

    accounts: list[tuple[str, str]] = []
    if args.accounts_file:
        accounts = parse_accounts_file(args.accounts_file)
    else:
        accounts = accounts_from_env()
    if not accounts:
        print("Thiếu ITY_USERNAME / ITY_PASSWORD hoặc --accounts-file", file=sys.stderr)
        return 2

    if args.accounts_file:
        for user, pwd in accounts:
            if not os.environ.get("ITY_USERNAME"):
                os.environ["ITY_USERNAME"] = user
                os.environ["ITY_PASSWORD"] = pwd
            elif user != os.environ.get("ITY_USERNAME") and not os.environ.get("ITY_USERNAME_2"):
                os.environ["ITY_USERNAME_2"] = user
                os.environ["ITY_PASSWORD_2"] = pwd

    if args.download_dir:
        folder = args.download_dir
        while True:
            failed = 0
            try:
                result = download_ity_to_folder(
                    folder,
                    direction=args.direction,
                    max_records=args.max_records,
                    page_size=args.page_size,
                    retries=args.retries,
                    sleep_ms=args.sleep_ms,
                    workers=args.workers,
                    accounts=accounts,
                )
                failed = int(result.get("failed") or 0)
                print(json.dumps(result, ensure_ascii=False), flush=True)
                if args.ingest_hub:
                    ingested = ingest_folder_to_hub(folder, purpose=args.purpose)
                    print(json.dumps(ingested, ensure_ascii=False), flush=True)
                    failed += int(ingested.get("failed") or 0)
            except Exception as exc:  # noqa: BLE001
                failed = 1
                print(f"vòng tải ITY lỗi: {exc}", file=sys.stderr, flush=True)
            if args.watch_sec <= 0:
                return 0 if failed == 0 else 1
            time.sleep(max(15, args.watch_sec))

    state = load_state(args.state_file)
    timeout = httpx.Timeout(120.0, connect=60.0)
    total_imported = total_skipped = total_failed = 0

    with ity_client() as client:
        if args.export_manifest:
            for user, pwd in accounts:
                export_manifest(client, user, pwd, args.export_manifest, args=args)
            return 0
        if args.import_manifest:
            imp, sk, fail = import_from_manifest(client, args.import_manifest, state, args)
            total_imported, total_skipped, total_failed = imp, sk, fail
            save_state(args.state_file, state)
            if args.analyze_all and total_imported > 0:
                hub_analyze_all(client)
            print(f"Manifest xong: nhập {total_imported}, bỏ qua {total_skipped}, lỗi {total_failed}")
            return 0 if total_failed == 0 else 1

        for user, pwd in accounts:
            imp, sk, fail = import_account(client, user, pwd, state=state, args=args)
            total_imported += imp
            total_skipped += sk
            total_failed += fail
            save_state(args.state_file, state)

        if args.analyze_all and total_imported > 0:
            print("Đang chạy analyze-all trên hub...", flush=True)
            try:
                summary = hub_analyze_all(client)
                print(json.dumps(summary, ensure_ascii=False, indent=2))
            except Exception as exc:  # noqa: BLE001
                print(f"analyze-all lỗi: {exc}", file=sys.stderr)
                return 1

    save_state(args.state_file, state)
    print(
        f"Xong. nhập mới: {total_imported}, bỏ qua (đã có): {total_skipped}, lỗi: {total_failed}. "
        f"State: {args.state_file}"
    )
    return 0 if total_failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())