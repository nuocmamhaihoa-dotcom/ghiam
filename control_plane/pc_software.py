"""Một phần mềm PC: mở là tự chạy phân tích, theo dõi, đồng bộ hub, cập nhật bản mới."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
import webbrowser
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from control_plane.customers import collapse
from control_plane.delivery import GITHUB_PC_ZIP_RAW, GITHUB_VERSION_RAW
from control_plane.pc_lab_stats import (
    empty_download,
    format_bytes,
    has_ity_credentials,
    ingest_recordings,
    lab_dashboard,
    software_verdict,
)
from control_plane.pc_voice_lab import (
    load_config,
    load_state,
    probe_pc,
    backfill_clone_reports,
    run_lab,
    sync_reports_to_hub,
)
from control_plane.voice_ops import scan_new_recordings

ROOT = Path(__file__).resolve().parents[1]
VERSION_FILE = ROOT / "VERSION"
DEFAULT_HUB_URL = "http://14.225.198.188:8088"
PRESERVE_RELATIVE = (
    "pc-call-lab.json",
    "data",
    "logs",
    ".env",
    "control_data",
    "pc_agent/windows/config.json",
    "pc_agent/windows/state",
    "data/pc-voice-lab",
    "data/recordings-in",
    "models",
)
AUTO_JOBS = (
    {"id": "config", "name": "Tạo file kết nối pc-call-lab.json nếu chưa có"},
    {"id": "venv", "name": "Cài Python venv và thư viện (lần đầu)"},
    {"id": "ffmpeg", "name": "Kiểm tra ffmpeg trên máy"},
    {"id": "update", "name": "Kiểm tra và cập nhật phiên bản mới nhất"},
    {"id": "hub", "name": "Kết nối VPS hub"},
    {"id": "ity", "name": "Tự tải ghi âm về ổ đĩa PC (ITY / VPS / file sẵn có)"},
    {"id": "analyze", "name": "Phân tích ghi âm, cắt giọng NV, tái tạo câu"},
    {"id": "sync", "name": "Đẩy báo cáo, clip, render lên VPS"},
    {"id": "watch", "name": "Theo dõi thư mục ghi âm mới và chạy lại"},
    {"id": "desk", "name": "Mở bàn gọi chốt đơn trên trình duyệt"},
)
LOG_LIMIT = 240
_CHECK_CACHE: dict[str, dict[str, Any]] = {}
_CHECK_TTL_SEC = 60.0


def read_version(root: Path | None = None) -> str:
    path = (root or ROOT) / "VERSION"
    if not path.is_file():
        return "0.0.0"
    first = path.read_text(encoding="utf-8").splitlines()
    return collapse(first[0] if first else "") or "0.0.0"


def parse_version(text: str) -> tuple[int, int, int]:
    core = collapse(text).lstrip("v").split("-")[0]
    parts: list[int] = []
    for item in core.split("."):
        try:
            parts.append(int(item))
        except ValueError:
            parts.append(0)
    while len(parts) < 3:
        parts.append(0)
    return int(parts[0]), int(parts[1]), int(parts[2])


def version_ahead(remote: str, local: str) -> bool:
    return parse_version(remote) > parse_version(local)


def software_jobs() -> list[dict[str, Any]]:
    return [{**item, "automatic": True} for item in AUTO_JOBS]


def _ity_account_count() -> list[tuple[str, str]]:
    try:
        from control_plane.pc_lab_stats import _ity_accounts

        return list(_ity_accounts() or [])
    except Exception:  # noqa: BLE001
        return []


def _utc() -> str:
    return datetime.now(timezone.utc).isoformat()


def _run(cmd: list[str], *, cwd: Path, timeout: int = 120) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=str(cwd),
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def git_available() -> bool:
    return shutil.which("git") is not None


def git_info(root: Path) -> dict[str, Any]:
    if not git_available() or not (root / ".git").exists():
        return {"ok": False, "reason": "not_git", "branch": "", "head": "", "clean": True}
    branch = collapse(_run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=root).stdout)
    head = collapse(_run(["git", "rev-parse", "HEAD"], cwd=root).stdout)
    status = _run(["git", "status", "--porcelain"], cwd=root)
    return {
        "ok": True,
        "branch": branch or "main",
        "head": head[:12],
        "headFull": head,
        "clean": not collapse(status.stdout),
        "dirty": collapse(status.stdout),
    }


def load_local_env(root: Path | None = None) -> None:
    """Nạp .env cạnh phần mềm. Không ghi đè biến Windows đã có."""
    path = (root or ROOT) / ".env"
    if not path.is_file():
        return
    try:
        from dotenv import load_dotenv

        load_dotenv(path, override=False)
        return
    except Exception:  # noqa: BLE001
        pass
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if not key or key in os.environ:
            continue
        os.environ[key] = value.strip().strip('"').strip("'")


def _write_env_values(path: Path, updates: dict[str, str]) -> None:
    existing: dict[str, str] = {}
    order: list[str] = []
    if path.is_file():
        for raw in path.read_text(encoding="utf-8").splitlines():
            if not raw.strip() or raw.strip().startswith("#") or "=" not in raw:
                continue
            key, value = raw.split("=", 1)
            key = key.strip()
            if key and key not in existing:
                order.append(key)
            existing[key] = value
    for key, value in updates.items():
        if key not in existing:
            order.append(key)
        existing[key] = value
        os.environ[key] = value
    path.write_text("".join(f"{key}={existing[key]}\n" for key in order), encoding="utf-8")


def save_connect_settings(
    root: Path | None = None,
    *,
    hub_url: str = "",
    hub_token: str = "",
    ity_username: str = "",
    ity_password: str = "",
    ity_username_2: str = "",
    ity_password_2: str = "",
) -> dict[str, Any]:
    """Lưu kết nối trên máy. Mật khẩu ITY chỉ vào .env, không vào JSON."""
    base = root or ROOT
    cfg = ensure_config(base)
    target = Path(str(cfg.get("_configPath") or (base / "pc-call-lab.json")))
    saved: dict[str, Any] = {}
    if target.is_file():
        try:
            saved = json.loads(target.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            saved = {}
    hub = collapse(hub_url) or collapse(saved.get("hubUrl") or "") or DEFAULT_HUB_URL
    saved["hubUrl"] = hub
    token = collapse(hub_token)
    if token:
        saved["hubToken"] = token
    target.write_text(json.dumps(saved, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    env_updates: dict[str, str] = {}
    if collapse(ity_username) and ity_password:
        env_updates["ITY_USERNAME"] = collapse(ity_username)
        env_updates["ITY_PASSWORD"] = ity_password
    if collapse(ity_username_2) and ity_password_2:
        env_updates["ITY_USERNAME_2"] = collapse(ity_username_2)
        env_updates["ITY_PASSWORD_2"] = ity_password_2
    if env_updates:
        _write_env_values(base / ".env", env_updates)
    load_local_env(base)
    return ensure_config(base)


def ensure_config(root: Path | None = None) -> dict[str, Any]:
    base = root or ROOT
    load_local_env(base)
    try:
        from control_plane.pc_voice_lab import ensure_ffmpeg_on_path

        ensure_ffmpeg_on_path()
    except Exception:  # noqa: BLE001
        pass
    target = base / "pc-call-lab.json"
    example = base / "pc-call-lab.example.json"
    if not target.is_file() and example.is_file():
        shutil.copyfile(example, target)
    cfg = load_config(target if target.is_file() else None)
    cfg.setdefault("autoUpdate", True)
    cfg.setdefault("autoDownload", True)
    cfg.setdefault("watchIntervalSec", 8)
    cfg.setdefault("downloadIntervalSec", 60)
    cfg.setdefault("hubPullLimit", 20000)
    cfg.setdefault("ityDirection", "all")
    cfg.setdefault("ityWorkers", 4)
    cfg.setdefault("ityPageSize", 200)
    cfg.setdefault("pcPort", 8103)
    cfg.setdefault("openBrowser", True)
    cfg.setdefault("syncToHub", True)
    if not collapse(cfg.get("hubUrl") or ""):
        cfg["hubUrl"] = DEFAULT_HUB_URL
        if target.is_file():
            try:
                saved = json.loads(target.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                saved = {}
            saved["hubUrl"] = DEFAULT_HUB_URL
            target.write_text(json.dumps(saved, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    recordings = Path(str(cfg.get("recordingsDir") or "data/recordings-in"))
    output = Path(str(cfg.get("outputDir") or "data/pc-voice-lab"))
    if not recordings.is_absolute():
        recordings = base / recordings
    if not output.is_absolute():
        output = base / output
    recordings.mkdir(parents=True, exist_ok=True)
    output.mkdir(parents=True, exist_ok=True)
    (base / "logs").mkdir(parents=True, exist_ok=True)
    cfg["_recordingsDir"] = str(recordings)
    cfg["_outputDir"] = str(output)
    cfg["_configPath"] = str(target)
    return cfg


def connect_hub(hub_url: str, token: str = "") -> dict[str, Any]:
    hub = collapse(hub_url).rstrip("/")
    if not hub:
        return {"ok": False, "reason": "no_hub", "version": ""}
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    version = ""
    status = 0
    reason = ""
    try:
        resp = httpx.get(f"{hub}/health", headers=headers, timeout=8.0)
        status = resp.status_code
        body = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {}
        version = str(body.get("softwareVersion") or body.get("version") or "")
        if resp.status_code >= 400:
            reason = f"health_{resp.status_code}"
    except Exception as exc:  # noqa: BLE001
        reason = str(exc)[:200]
    if not version:
        try:
            info = httpx.get(f"{hub}/v1/pc/software", headers=headers, timeout=8.0)
            if info.status_code < 400:
                payload = info.json() if info.headers.get("content-type", "").startswith("application/json") else {}
                version = str(payload.get("version") or "")
                status = info.status_code
                reason = ""
        except Exception as exc:  # noqa: BLE001
            if not reason:
                reason = str(exc)[:200]
    return {
        "ok": bool(version) or (status and status < 400),
        "status": status,
        "version": version,
        "desk": hub + "/",
        "reason": reason,
    }


def check_update(
    root: Path | None = None,
    *,
    hub_url: str = "",
    token: str = "",
    skip_cache: bool = False,
) -> dict[str, Any]:
    base = root or ROOT
    cache_key = str(base)
    now = time.time()
    hit = _CHECK_CACHE.get(cache_key)
    if not skip_cache and hit and now - float(hit.get("at") or 0) < _CHECK_TTL_SEC:
        return dict(hit.get("data") or {})
    local = read_version(base)
    info = git_info(base)
    result: dict[str, Any] = {
        "available": False,
        "localVersion": local,
        "remoteVersion": local,
        "behind": 0,
        "source": "none",
        "clean": bool(info.get("clean", True)),
        "branch": str(info.get("branch") or ""),
        "reason": "",
    }

    def _store() -> dict[str, Any]:
        _CHECK_CACHE[cache_key] = {"at": now, "data": dict(result)}
        return result

    if info.get("ok"):
        fetch = _run(["git", "fetch", "origin"], cwd=base, timeout=20)
        branch = str(info.get("branch") or "main")
        remote_ref = f"origin/{branch}"
        remote_head = collapse(_run(["git", "rev-parse", remote_ref], cwd=base).stdout)
        if not remote_head:
            show = collapse(_run(["git", "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"], cwd=base).stdout)
            if show:
                remote_head = collapse(_run(["git", "rev-parse", show], cwd=base).stdout)
                remote_ref = show
        behind_out = _run(["git", "rev-list", "--count", f"HEAD..{remote_ref}"], cwd=base)
        try:
            behind = int(collapse(behind_out.stdout) or "0")
        except ValueError:
            behind = 0
        result["behind"] = behind
        result["source"] = "git"
        result["remoteCommit"] = remote_head[:12]
        result["localCommit"] = str(info.get("head") or "")
        if fetch.returncode != 0 and not remote_head:
            result["reason"] = collapse(fetch.stderr)[:200] or "fetch_failed"
        if behind > 0:
            result["available"] = True
            result["remoteVersion"] = collapse(_run(["git", "show", f"{remote_ref}:VERSION"], cwd=base).stdout) or local
            return _store()
    try:
        gh = httpx.get(GITHUB_VERSION_RAW, timeout=8.0, follow_redirects=True)
        if gh.status_code < 400:
            remote_gh = collapse((gh.text or "").splitlines()[0] if gh.text else "")
            if remote_gh and version_ahead(remote_gh, local):
                result["available"] = True
                result["remoteVersion"] = remote_gh
                result["source"] = "github"
                result["manifest"] = {"packageUrl": GITHUB_PC_ZIP_RAW, "downloadPage": "/tai-pc"}
                return _store()
    except Exception as exc:  # noqa: BLE001
        if not result["reason"]:
            result["reason"] = str(exc)[:160]
    hub_url = collapse(hub_url) or DEFAULT_HUB_URL
    hub = connect_hub(hub_url, token) if hub_url else {"ok": False}
    remote_ver = str(hub.get("version") or "")
    if remote_ver and version_ahead(remote_ver, local):
        result["available"] = True
        result["remoteVersion"] = remote_ver
        result["source"] = "hub" if result["source"] == "none" else result["source"]
        result["manifest"] = {"packageUrl": "/tai/pc.zip", "downloadPage": "/tai-pc"}
        return _store()
    if hub_url:
        try:
            headers = {"Authorization": f"Bearer {token}"} if token else {}
            resp = httpx.get(f"{hub_url.rstrip('/')}/v1/updates/manifest", headers=headers, timeout=8.0)
            if resp.status_code < 400:
                data = resp.json()
                agent = str((data.get("agent") or {}).get("version") or "")
                poller = str((data.get("poller") or {}).get("version") or "")
                remote = poller or agent
                package_url = str((data.get("agent") or {}).get("package_url") or "/tai/pc.zip")
                result["manifest"] = {"agent": agent, "poller": poller, "packageUrl": package_url}
                if remote and (version_ahead(remote, local) or result.get("behind")):
                    result["available"] = True
                    result["remoteVersion"] = remote
                    result["source"] = "manifest"
        except Exception as exc:  # noqa: BLE001
            if not result["reason"]:
                result["reason"] = str(exc)[:160]
    if hub_url:
        man = result.get("manifest")
        if not isinstance(man, dict):
            man = {}
        man.setdefault("packageUrl", "/tai/pc.zip")
        man.setdefault("downloadPage", "/tai-pc")
        result["manifest"] = man
    return _store()


def _copy_preserve(root: Path, backup: Path) -> None:
    for rel in PRESERVE_RELATIVE:
        src = root / rel
        if not src.exists():
            continue
        dest = backup / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        if src.is_dir():
            shutil.copytree(src, dest, dirs_exist_ok=True)
        else:
            shutil.copy2(src, dest)


def _restore_preserve(root: Path, backup: Path) -> None:
    if not backup.is_dir():
        return
    for rel in PRESERVE_RELATIVE:
        src = backup / rel
        if not src.exists():
            continue
        dest = root / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        if src.is_dir():
            shutil.copytree(src, dest, dirs_exist_ok=True)
        else:
            shutil.copy2(src, dest)


def _pip_install(root: Path) -> dict[str, Any]:
    py = root / ".venv" / "Scripts" / "python.exe"
    if not py.is_file():
        py = root / ".venv" / "bin" / "python"
    if not py.is_file():
        return {"ok": True, "skipped": True, "reason": "no_venv"}
    exe = str(py)
    req = root / "requirements-pc.txt"
    if not req.is_file():
        req = root / "requirements.txt"
    if not req.is_file():
        return {"ok": True, "skipped": True}
    needed = [
        line.strip()
        for line in req.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    if not needed:
        return {"ok": True, "skipped": True}
    done = _run([exe, "-m", "pip", "install", "-r", str(req)], cwd=root, timeout=300)
    return {"ok": done.returncode == 0, "code": done.returncode, "err": collapse(done.stderr)[:240]}


def apply_git_update(root: Path) -> dict[str, Any]:
    info = git_info(root)
    if not info.get("ok"):
        return {"ok": False, "reason": "not_git"}
    branch = str(info.get("branch") or "main")
    backup = Path(tempfile.mkdtemp(prefix="ghiam-preserve-"))
    try:
        _copy_preserve(root, backup)
        for rel in PRESERVE_RELATIVE:
            _run(["git", "checkout", "--", rel.replace("\\", "/")], cwd=root)
        pulled = _run(["git", "pull", "--ff-only", "origin", branch], cwd=root, timeout=180)
        if pulled.returncode != 0:
            return {"ok": False, "reason": collapse(pulled.stderr or pulled.stdout)[:300] or "git_pull_failed"}
        _restore_preserve(root, backup)
        pip = _pip_install(root)
        return {
            "ok": True,
            "engine": "git",
            "branch": branch,
            "version": read_version(root),
            "pip": pip,
            "log": collapse(pulled.stdout)[:300],
        }
    finally:
        shutil.rmtree(backup, ignore_errors=True)


def _zip_source(extract: Path) -> Path:
    children = [item for item in extract.iterdir()]
    if len(children) == 1 and children[0].is_dir():
        return children[0]
    return extract


def _backup_code(root: Path, backup: Path) -> None:
    skip = {item.split("/")[0] for item in PRESERVE_RELATIVE}
    skip.update({".git", ".venv", "runtime", "data", "logs"})
    for item in root.iterdir():
        if item.name in skip:
            continue
        dest = backup / item.name
        if item.is_dir():
            shutil.copytree(item, dest, dirs_exist_ok=True)
        elif item.is_file():
            shutil.copy2(item, dest)


def apply_zip_update(root: Path, zip_path: Path, *, expected_version: str = "") -> dict[str, Any]:
    if not zip_path.is_file():
        return {"ok": False, "reason": "zip_missing"}
    backup = Path(tempfile.mkdtemp(prefix="ghiam-preserve-"))
    code_backup = Path(tempfile.mkdtemp(prefix="ghiam-code-"))
    extract = Path(tempfile.mkdtemp(prefix="ghiam-extract-"))
    before = read_version(root)
    try:
        if not zipfile.is_zipfile(zip_path):
            return {"ok": False, "reason": "zip_invalid"}
        with zipfile.ZipFile(zip_path) as archive:
            bad = archive.testzip()
            if bad:
                return {"ok": False, "reason": f"zip_corrupt:{bad}"}
            archive.extractall(extract)
        source = _zip_source(extract)
        if not (source / "VERSION").is_file() or not (source / "control_plane").is_dir():
            return {"ok": False, "reason": "zip_incomplete"}
        packed = (source / "VERSION").read_text(encoding="utf-8").strip()
        if expected_version and packed and packed != expected_version:
            return {"ok": False, "reason": f"zip_version_{packed}"}
        _copy_preserve(root, backup)
        _backup_code(root, code_backup)
        skip = {item.split("/")[0] for item in PRESERVE_RELATIVE}
        skip.update({".git", ".venv", "runtime"})
        for item in source.iterdir():
            if item.name in skip:
                continue
            dest = root / item.name
            if item.is_dir():
                if dest.exists():
                    shutil.rmtree(dest)
                shutil.copytree(item, dest)
            else:
                shutil.copy2(item, dest)
        _restore_preserve(root, backup)
        after = read_version(root)
        if expected_version and after != expected_version:
            raise RuntimeError(f"version_mismatch:{after}")
        if not after or after == "0.0.0":
            raise RuntimeError("version_missing")
        pip = _pip_install(root)
        return {
            "ok": True,
            "engine": "zip",
            "version": after,
            "previousVersion": before,
            "pip": pip,
            "preserved": [rel for rel in PRESERVE_RELATIVE if (root / rel).exists()],
        }
    except Exception as exc:  # noqa: BLE001
        _backup_code_restore(root, code_backup)
        _restore_preserve(root, backup)
        return {"ok": False, "reason": str(exc)[:200], "version": read_version(root), "previousVersion": before}
    finally:
        shutil.rmtree(backup, ignore_errors=True)
        shutil.rmtree(code_backup, ignore_errors=True)
        shutil.rmtree(extract, ignore_errors=True)


def _backup_code_restore(root: Path, backup: Path) -> None:
    if not backup.is_dir():
        return
    for item in backup.iterdir():
        dest = root / item.name
        if item.is_dir():
            if dest.exists():
                shutil.rmtree(dest, ignore_errors=True)
            shutil.copytree(item, dest)
        elif item.is_file():
            shutil.copy2(item, dest)


def schedule_restart(root: Path) -> bool:
    """Tắt tiến trình hiện tại rồi mở lại phần mềm. Không chạy trong lúc test."""
    if os.environ.get("PC_SOFTWARE_AUTOSTART", "1") == "0":
        return False
    if os.name != "nt":
        return False
    launcher = root / "MO-PHAN-MEM-PC.vbs"
    if not launcher.is_file():
        launcher = root / "MO-PHAN-MEM-PC.bat"
    if not launcher.is_file():
        return False
    command = (
        "Start-Sleep -Seconds 2; "
        f"Start-Process -FilePath '{launcher}' -WorkingDirectory '{root}'"
    )
    subprocess.Popen(
        ["powershell.exe", "-NoProfile", "-WindowStyle", "Hidden", "-Command", command],
        cwd=str(root),
        close_fds=True,
    )

    def _exit() -> None:
        time.sleep(1.0)
        os._exit(0)

    threading.Thread(target=_exit, name="pc-restart", daemon=True).start()
    return True


def apply_update(
    root: Path | None = None,
    *,
    hub_url: str = "",
    token: str = "",
    force: bool = False,
) -> dict[str, Any]:
    base = root or ROOT
    check = check_update(base, hub_url=hub_url, token=token, skip_cache=True)
    if not check.get("available"):
        return {"ok": True, "updated": False, "reason": "already_latest", "check": check}
    hub_url = collapse(hub_url) or DEFAULT_HUB_URL
    git_error = ""
    if check.get("source") == "git" and git_info(base).get("ok"):
        if check.get("clean") or force:
            pulled = apply_git_update(base)
            if pulled.get("ok"):
                return {**pulled, "updated": True, "check": check}
            git_error = str(pulled.get("reason") or "git_pull_failed")
        else:
            git_error = "working_tree_dirty"
    urls = _update_urls(hub_url, check)
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    last_error = git_error or "no_update_source"
    expected = str(check.get("remoteVersion") or "")
    for url in urls:
        for attempt in range(3):
            dest = Path(tempfile.mkdtemp(prefix="ghiam-pkg-")) / "package.zip"
            try:
                _download_zip(url, dest, headers=headers)
                if dest.stat().st_size < 1000 or not zipfile.is_zipfile(dest):
                    last_error = "zip_invalid"
                    continue
                zipped = apply_zip_update(base, dest, expected_version=expected)
                if zipped.get("ok"):
                    return {**zipped, "updated": True, "check": check, "packageUrl": url, "attempt": attempt + 1}
                last_error = str(zipped.get("reason") or "zip_apply_failed")
            except Exception as exc:  # noqa: BLE001
                last_error = str(exc)[:200]
            finally:
                shutil.rmtree(dest.parent, ignore_errors=True)
            time.sleep(1.0 + attempt)
    return {"ok": False, "updated": False, "reason": last_error, "check": check}


def _update_urls(hub_url: str, check: dict[str, Any]) -> list[str]:
    urls: list[str] = []
    hub = collapse(hub_url).rstrip("/")
    if hub:
        urls.append(hub + "/tai/pc.zip")
        urls.append(hub + "/tai/phan-mem-pc.zip")
    package_url = str(((check.get("manifest") or {}).get("packageUrl")) or "")
    if package_url.startswith("http"):
        urls.append(package_url)
    elif package_url.startswith("/") and hub:
        urls.append(hub + package_url)
    if GITHUB_PC_ZIP_RAW not in urls:
        urls.append(GITHUB_PC_ZIP_RAW)
    seen: set[str] = set()
    ordered: list[str] = []
    for url in urls:
        if url and url not in seen:
            seen.add(url)
            ordered.append(url)
    return ordered


def _download_zip(url: str, dest: Path, *, headers: dict[str, str]) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    with httpx.stream("GET", url, headers=headers, timeout=300.0, follow_redirects=True) as resp:
        resp.raise_for_status()
        with dest.open("wb") as handle:
            for chunk in resp.iter_bytes():
                handle.write(chunk)
    with dest.open("rb") as handle:
        magic = handle.read(2)
    if magic != b"PK":
        raise RuntimeError("tai_ve_khong_phai_zip")


def maybe_import_ity(recordings_dir: Path, cfg: dict[str, Any]) -> dict[str, Any]:
    if not cfg.get("autoDownload", True):
        return {"ok": True, "skipped": True, "reason": "autoDownload=false"}
    if not has_ity_credentials():
        return {"ok": True, "skipped": True, "reason": "missing_ity_env"}
    recordings_dir.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("ITY_DOWNLOAD_DIR", str(recordings_dir))
    try:
        from control_plane.pc_lab_stats import download_ity_recordings

        result = download_ity_recordings(recordings_dir, cfg)
        return {"ok": bool(result.get("ok")), **result}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "reason": str(exc)[:200]}


class PcSoftware:
    def __init__(self, root: Path | None = None) -> None:
        self.root = root or ROOT
        self.log: list[str] = []
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.started_at = _utc()
        self.jobs: dict[str, Any] = {item["id"]: {"id": item["id"], "name": item["name"], "ok": False, "detail": "chưa chạy"} for item in AUTO_JOBS}
        self.last_summary: dict[str, Any] = {}
        self.last_sync: dict[str, Any] = {}
        self.last_update: dict[str, Any] = {}
        self.hub: dict[str, Any] = {}
        self.pc: dict[str, Any] = {}
        self.cfg: dict[str, Any] = {}
        self.watching = False
        self.busy = False
        self.downloading = False
        self.restart_needed = False
        self.download: dict[str, Any] = empty_download()
        self.lab: dict[str, Any] = {}
        self.last_ingest_at = 0.0
        self._last_download_note = 0

    def note(self, message: str) -> None:
        line = f"{_utc()} {message}"
        with self.lock:
            self.log.append(line)
            self.log = self.log[-LOG_LIMIT:]
        log_file = self.root / "logs" / "pc-software.log"
        try:
            log_file.parent.mkdir(parents=True, exist_ok=True)
            with log_file.open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")
        except OSError:
            pass

    def set_job(self, job_id: str, *, ok: bool, detail: str = "") -> None:
        with self.lock:
            current = self.jobs.get(job_id) or {"id": job_id, "name": job_id}
            current["ok"] = ok
            current["detail"] = detail
            current["at"] = _utc()
            self.jobs[job_id] = current

    def snapshot(self) -> dict[str, Any]:
        cfg = self.cfg or {}
        with self.lock:
            logs = list(self.log[-40:])
            jobs = list(self.jobs.values())
            lab = dict(self.lab)
            download = dict(self.download)
            downloading = self.downloading
        download["running"] = bool(downloading or download.get("running"))
        ity = {
            "configured": has_ity_credentials(),
            "accounts": len(_ity_account_count()),
        }
        body = {
            "ok": True,
            "name": "Phần mềm PC ghi âm — chốt đơn",
            "version": read_version(self.root),
            "startedAt": self.started_at,
            "watching": self.watching,
            "busy": self.busy,
            "downloading": downloading,
            "restartNeeded": self.restart_needed,
            "pc": self.pc,
            "hub": self.hub,
            "ity": ity,
            "jobs": jobs,
            "catalog": software_jobs(),
            "lastSummary": self.last_summary,
            "lastSync": self.last_sync,
            "lastUpdate": self.last_update,
            "lastIngestAt": self.last_ingest_at or None,
            "lab": lab,
            "download": download,
            "log": logs,
            "recordingsDir": cfg.get("_recordingsDir") or "",
            "outputDir": cfg.get("_outputDir") or "",
            "hubUrl": collapse(cfg.get("hubUrl") or os.environ.get("GHIAM_HUB_URL") or ""),
            "hubTokenSet": bool(collapse(cfg.get("hubToken") or os.environ.get("GHIAM_TOKEN") or os.environ.get("CONTROL_TOKEN") or "")),
            "deskUrl": str(self.hub.get("desk") or ""),
            "port": int(cfg.get("pcPort") or 8103),
        }
        body["verdict"] = software_verdict(
            lab=lab,
            download=download,
            pc=self.pc,
            hub=self.hub,
            ity=ity,
            busy=self.busy,
            watching=self.watching,
        )
        return body

    def refresh_lab(self) -> dict[str, Any]:
        cfg = self.cfg or ensure_config(self.root)
        self.cfg = cfg
        recordings = Path(str(cfg["_recordingsDir"]))
        output = Path(str(cfg["_outputDir"]))
        with self.lock:
            download = dict(self.download)
            download["running"] = self.downloading
        dashboard = lab_dashboard(recordings, output, download=download)
        with self.lock:
            self.lab = dashboard
        return dashboard

    def _on_download_progress(self, state: dict[str, Any]) -> None:
        with self.lock:
            self.download = dict(state)
            self.download["running"] = True
            downloaded = int(state.get("downloaded") or 0)
        if downloaded and downloaded - self._last_download_note >= 25:
            self._last_download_note = downloaded
            self.note(
                f"Đang tải về PC: {downloaded} file mới, {int(state.get('skipped') or 0)} đã có, "
                f"{format_bytes(int(state.get('bytes') or 0))}."
            )
        listed = int(state.get("listed") or 0)
        current = collapse(state.get("current") or "")
        self.set_job(
            "ity",
            ok=True,
            detail=(
                f"{state.get('phase') or 'tải'}: mới {downloaded}, đã có {int(state.get('skipped') or 0)}, "
                f"lỗi {int(state.get('failed') or 0)}"
                + (f", trên {listed}" if listed else "")
                + (f" · {current}" if current else "")
            ),
        )

    def boot(self, *, apply_updates: bool = True, open_browser: bool = False) -> dict[str, Any]:
        self.note("Mở phần mềm — bắt đầu chạy tự động.")
        self.cfg = ensure_config(self.root)
        self.set_job("config", ok=True, detail=str(self.cfg.get("_configPath") or ""))
        self.set_job("venv", ok=True, detail="venv sẵn sàng khi mở bằng file .bat")
        self.pc = probe_pc()
        self.set_job("ffmpeg", ok=bool(self.pc.get("ffmpeg")), detail="ffmpeg OK" if self.pc.get("ffmpeg") else "Chưa thấy ffmpeg — phần mềm sẽ tự tải bản Windows nếu máy có mạng")
        hub_url = collapse(self.cfg.get("hubUrl") or os.environ.get("GHIAM_HUB_URL") or "")
        token = collapse(self.cfg.get("hubToken") or os.environ.get("GHIAM_TOKEN") or os.environ.get("CONTROL_TOKEN") or "")
        if apply_updates and self.cfg.get("autoUpdate", True):
            try:
                check = check_update(self.root, hub_url=hub_url, token=token)
                self.last_update = {"check": check, "at": _utc()}
                if check.get("available") and check.get("clean"):
                    self.note("Có bản mới — đang cập nhật tự động.")
                    applied = apply_update(self.root, hub_url=hub_url, token=token)
                    self.last_update = applied
                    self.set_job("update", ok=bool(applied.get("ok")), detail=str(applied.get("reason") or applied.get("engine") or ""))
                    if applied.get("updated"):
                        self.restart_needed = True
                        self.note("Đã cập nhật. Đang tự mở lại phần mềm, giữ dữ liệu cũ.")
                        schedule_restart(self.root)
                        return self.snapshot()
                else:
                    self.set_job("update", ok=True, detail="đã là bản mới nhất" if not check.get("available") else "chưa cập nhật tự động")
            except Exception as exc:  # noqa: BLE001
                self.set_job("update", ok=False, detail=str(exc)[:160])
                self.note(f"Kiểm tra cập nhật lỗi: {exc}")
        else:
            self.set_job("update", ok=True, detail="bỏ qua lúc khởi động")
        self.hub = connect_hub(hub_url, token) if hub_url else {"ok": False, "reason": "no_hub"}
        self.set_job("hub", ok=bool(self.hub.get("ok")) or not hub_url, detail="đã nối hub" if self.hub.get("ok") else (str(self.hub.get("reason") or "chưa điền hubUrl")))
        self.refresh_lab()
        if self.cfg.get("autoDownload", True):
            self.set_job("ity", ok=True, detail="đang tải ghi âm về ổ đĩa PC…")
        else:
            self.set_job("ity", ok=True, detail="autoDownload=false — dùng file đã có trên đĩa")
        if open_browser or (self.cfg.get("openBrowser") and os.environ.get("PC_SOFTWARE_OPEN_BROWSER") != "0"):
            self._open_pages()
        return self.snapshot()

    def ingest_now(self, *, background: bool = False) -> dict[str, Any]:
        with self.lock:
            if self.downloading:
                return {"ok": True, "busy": True, "download": dict(self.download)}
            self.downloading = True
            self.download = empty_download()
            self.download["running"] = True
            self.download["phase"] = "listing"
            self._last_download_note = 0
        if background:
            threading.Thread(target=self._ingest_run, name="pc-ingest", daemon=True).start()
            return {"ok": True, "started": True, "download": dict(self.download)}
        return self._ingest_run()

    def _ingest_run(self) -> dict[str, Any]:
        cfg = self.cfg or ensure_config(self.root)
        self.cfg = cfg
        recordings = Path(str(cfg["_recordingsDir"]))
        hub_url = collapse(cfg.get("hubUrl") or os.environ.get("GHIAM_HUB_URL") or "")
        token = collapse(cfg.get("hubToken") or os.environ.get("GHIAM_TOKEN") or os.environ.get("CONTROL_TOKEN") or "")
        self.note("Đang tải ghi âm về ổ đĩa trên PC.")
        try:
            result = ingest_recordings(
                recordings,
                cfg,
                hub_url=hub_url,
                token=token,
                progress=self._on_download_progress,
            )
            with self.lock:
                self.download = dict(result)
                self.download["running"] = False
            self.last_ingest_at = time.time()
            downloaded = int(result.get("downloaded") or 0)
            skipped = int(result.get("skipped") or 0)
            failed = int(result.get("failed") or 0)
            listed = int(result.get("listed") or 0)
            sources = ", ".join(result.get("sources") or []) or "disk"
            detail = (
                f"nguồn {sources}: tải mới {downloaded}, đã có {skipped}, lỗi {failed}"
                + (f", trên {listed} file" if listed else "")
                + f", {format_bytes(int(result.get('bytes') or 0))}"
            )
            if result.get("error") and downloaded == 0 and skipped == 0:
                self.set_job("ity", ok=False, detail=str(result.get("error"))[:180])
            else:
                self.set_job("ity", ok=failed == 0 or downloaded > 0 or skipped > 0, detail=detail)
            self.note("Tải xong. " + detail)
            self.refresh_lab()
            return {"ok": True, **result}
        except Exception as exc:  # noqa: BLE001
            with self.lock:
                self.download["running"] = False
                self.download["phase"] = "error"
                self.download["error"] = str(exc)[:200]
            self.set_job("ity", ok=False, detail=str(exc)[:180])
            self.note(f"Tải ghi âm lỗi: {exc}")
            self.refresh_lab()
            return {"ok": False, "reason": str(exc)[:200], "download": dict(self.download)}
        finally:
            with self.lock:
                self.downloading = False
                self.download["running"] = False

    def run_cycle(self) -> dict[str, Any]:
        if self.busy:
            return {"ok": False, "reason": "busy"}
        self.busy = True
        try:
            cfg = self.cfg or ensure_config(self.root)
            self.cfg = cfg
            self.pc = probe_pc()
            recordings = Path(str(cfg["_recordingsDir"]))
            output = Path(str(cfg["_outputDir"]))
            if not self.pc.get("ffmpeg"):
                self.set_job("analyze", ok=False, detail="Cần ffmpeg để phân tích ghi âm")
                self.note("Bỏ qua phân tích vì chưa có ffmpeg.")
            else:
                self.note("Đang phân tích ghi âm trên PC.")

                def _progress(done: int, total: int, name: str) -> None:
                    if done == 1 or done % 5 == 0 or done == total:
                        self.set_job("analyze", ok=True, detail=f"đang phân tích {done}/{total} · {name}")
                        self.refresh_lab()

                summary = run_lab(
                    cfg,
                    recordings_dir=recordings,
                    output_dir=output,
                    on_progress=_progress,
                    batch_limit=int(cfg.get("analyzeBatch") or 8),
                )
                upgraded = backfill_clone_reports(recordings, output, limit=40)
                if upgraded:
                    self.note(f"Đã đo thêm chỉ số tái tạo giọng cho {upgraded} file cũ.")
                self.last_summary = summary
                self.refresh_lab()
                lab = self.lab or {}
                n_new = int(summary.get("newRecordings") or 0)
                n_all = int(lab.get("filesAnalyzed") or summary.get("recordings") or 0)
                pending = int(lab.get("filesPending") or 0)
                self.set_job(
                    "analyze",
                    ok=True,
                    detail=f"mới {n_new}, đã phân tích {n_all}, chờ {pending}, điểm TB {lab.get('avgCallScore') or summary.get('avgCallScore') or 0}",
                )
            hub_url = collapse(cfg.get("hubUrl") or os.environ.get("GHIAM_HUB_URL") or "")
            token = collapse(cfg.get("hubToken") or os.environ.get("GHIAM_TOKEN") or os.environ.get("CONTROL_TOKEN") or "")
            if hub_url and cfg.get("syncToHub", True):
                self.note("Đang đẩy kết quả lên VPS.")
                pushed = sync_reports_to_hub(output, hub_url, token)
                self.last_sync = pushed
                self.set_job("sync", ok=not pushed.get("failed"), detail=json.dumps({k: pushed.get(k) for k in ("uploaded", "research", "renders", "failed") if k in pushed}, ensure_ascii=False))
            else:
                self.set_job("sync", ok=True, detail="chưa có hubUrl — lưu trên PC")
            self.set_job("watch", ok=True, detail="đang theo dõi thư mục ghi âm")
            self.set_job("desk", ok=True, detail=str(self.hub.get("desk") or "bàn local"))
            self.refresh_lab()
            self.note("Xong một vòng phân tích.")
            return {"ok": True, "summary": self.last_summary, "lab": self.lab, "sync": self.last_sync}
        except Exception as exc:  # noqa: BLE001
            self.set_job("analyze", ok=False, detail=str(exc)[:200])
            self.note(f"Lỗi: {exc}")
            return {"ok": False, "reason": str(exc)[:200]}
        finally:
            try:
                self.refresh_lab()
            except Exception:  # noqa: BLE001
                pass
            self.busy = False

    def download_loop(self) -> None:
        self.note("Luồng tải ghi âm chạy liên tục, không chờ phân tích.")
        while not self.stop.is_set():
            try:
                cfg = self.cfg or ensure_config(self.root)
                self.cfg = cfg
                if cfg.get("autoDownload", True) and not self.downloading:
                    self.ingest_now(background=False)
            except Exception as exc:  # noqa: BLE001
                self.note(f"Luồng tải lỗi: {exc}")
            pause = min(15.0, max(3.0, float((self.cfg or {}).get("downloadIntervalSec") or 8)))
            self.stop.wait(pause)

    def analyze_loop(self) -> None:
        self.watching = True
        self.note("Luồng phân tích chạy liên tục, không chờ tải xong.")
        while not self.stop.is_set():
            try:
                cfg = self.cfg or ensure_config(self.root)
                self.cfg = cfg
                recordings = Path(str(cfg["_recordingsDir"]))
                seen = load_state(Path(str(cfg["_outputDir"])) / "state.json")
                fresh = scan_new_recordings(recordings, seen)
                lab = self.refresh_lab()
                pending = int(lab.get("filesPending") or 0)
                clone_pending = int(lab.get("clonePending") or 0)
                if fresh or pending or clone_pending or not self.last_summary:
                    if fresh:
                        self.note(f"Có {len(fresh)} file mới trên đĩa — phân tích ngay, tải vẫn chạy.")
                    self.run_cycle()
                    analyzed_now = int((self.last_summary or {}).get("newRecordings") or 0)
                    if analyzed_now <= 0:
                        self.stop.wait(1.0)
                    continue
                self.refresh_lab()
            except Exception as exc:  # noqa: BLE001
                self.note(f"Luồng phân tích lỗi: {exc}")
            self.stop.wait(max(1.0, float((self.cfg or {}).get("watchIntervalSec") or 2)))
        self.watching = False

    def watch_loop(self, interval: float = 8.0) -> None:
        """Giữ tên cũ: chạy phân tích liên tục. Tải nằm ở luồng riêng."""
        self.analyze_loop()

    def start_background(self) -> None:
        if self.watching:
            return
        threading.Thread(target=self.download_loop, name="pc-download", daemon=True).start()
        threading.Thread(target=self.analyze_loop, name="pc-analyze", daemon=True).start()

    def update_now(self, *, force: bool = True) -> dict[str, Any]:
        cfg = self.cfg or ensure_config(self.root)
        hub_url = collapse(cfg.get("hubUrl") or os.environ.get("GHIAM_HUB_URL") or "")
        token = collapse(cfg.get("hubToken") or os.environ.get("GHIAM_TOKEN") or os.environ.get("CONTROL_TOKEN") or "")
        self.note("Bấm cập nhật phiên bản mới nhất.")
        applied = apply_update(self.root, hub_url=hub_url, token=token, force=force)
        self.last_update = applied
        self.set_job("update", ok=bool(applied.get("ok")), detail=str(applied.get("reason") or applied.get("engine") or "xong"))
        if applied.get("updated"):
            self.restart_needed = True
            restarted = schedule_restart(self.root)
            applied["restarting"] = restarted
            self.note("Đã cài bản mới. Đang tự mở lại, giữ dữ liệu cũ.")
        elif applied.get("ok"):
            self.note("Đang dùng bản mới nhất.")
        else:
            self.note(f"Cập nhật chưa xong: {applied.get('reason')}")
        return applied

    def _open_pages(self) -> None:
        if os.environ.get("PC_SOFTWARE_OPEN_BROWSER") == "0":
            return
        port = int(self.cfg.get("pcPort") or 8103)
        webbrowser.open(f"http://127.0.0.1:{port}/")
        desk = str(self.hub.get("desk") or "")
        if desk:
            webbrowser.open(desk)

    def stop_watch(self) -> None:
        self.stop.set()


SOFTWARE = PcSoftware()
