from __future__ import annotations

import hashlib
import hmac
import os
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def derive_secret(secret: str, label: str) -> str:
    if not secret:
        return ""
    return hmac.new(secret.encode("utf-8"), label.encode("utf-8"), hashlib.sha256).hexdigest()[:32]


class ServerSettings:
    def __init__(self) -> None:
        self.host = os.environ.get("CONTROL_HOST", "0.0.0.0")
        self.port = int(os.environ.get("CONTROL_PORT", "8088"))
        self.token = os.environ.get("CONTROL_TOKEN", "")
        # Trang video tự điền mã này vào trình duyệt, nên nó chỉ mở được API video, không mở API quản trị cũ.
        self.page_token = os.environ.get("CONTROL_PAGE_TOKEN", "") or derive_secret(self.token, "video-page")
        self.data_dir = Path(os.environ.get("CONTROL_DATA_DIR", ROOT / "control_data"))
        self.packages_dir = Path(os.environ.get("CONTROL_PACKAGES_DIR", self.data_dir / "packages"))
        self.db_path = Path(os.environ.get("CONTROL_DB", self.data_dir / "server.db"))
        # 0 = không giới hạn dung lượng file tải lên.
        self.max_upload_mb = int(os.environ.get("CONTROL_MAX_UPLOAD_MB", "0"))
        self.video_db_path = Path(os.environ.get("CONTROL_VIDEO_DB", self.data_dir / "video.db"))
        self.video_dir = Path(os.environ.get("CONTROL_VIDEO_DIR", self.data_dir / "videos"))
        self.video_disk_gb = int(os.environ.get("CONTROL_VIDEO_DISK_GB", "80"))
        self.call_db_path = Path(os.environ.get("CONTROL_CALL_DB", self.data_dir / "calls.db"))
        self.call_audio_dir = Path(os.environ.get("CONTROL_CALL_AUDIO_DIR", self.data_dir / "call-audio"))
        self.workers = int(os.environ.get("CONTROL_UVICORN_WORKERS", "2"))
        self.limit_concurrency = int(os.environ.get("CONTROL_LIMIT_CONCURRENCY", "200"))
        self.backlog = int(os.environ.get("CONTROL_BACKLOG", "2048"))
        self.keep_alive = int(os.environ.get("CONTROL_KEEPALIVE", "75"))
        self.timeout_keep_alive = int(os.environ.get("CONTROL_TIMEOUT_KEEPALIVE", "300"))
        self.h11_max_incomplete_size = int(
            os.environ.get("CONTROL_H11_MAX_INCOMPLETE", str(16 * 1024 * 1024))
        )
        # Proxy health
        env_proxies = os.environ.get("CONTROL_PROXIES_FILE")
        if env_proxies:
            self.proxies_file = Path(env_proxies)
        else:
            cd_proxies = self.data_dir / "proxies_static.txt"
            repo_proxies = ROOT / "data" / "proxies_static.txt"
            deploy_proxies = ROOT / "deploy" / "vps" / "proxies_static.txt"
            if cd_proxies.exists():
                self.proxies_file = cd_proxies
            elif repo_proxies.exists():
                self.proxies_file = repo_proxies
            else:
                self.proxies_file = deploy_proxies
        self.proxy_check_interval_sec = int(os.environ.get("CONTROL_PROXY_CHECK_SEC", "300"))
        self.proxy_check_concurrency = int(os.environ.get("CONTROL_PROXY_CHECK_CONCURRENCY", "40"))
        self.proxy_check_timeout_sec = float(os.environ.get("CONTROL_PROXY_CHECK_TIMEOUT", "8"))
        self.proxy_check_url = os.environ.get("CONTROL_PROXY_CHECK_URL", "http://api.ipify.org")
        # Optional shared auth for host:port lines (ProxyVN packages)
        self.proxy_user = os.environ.get("CONTROL_PROXY_USER", "")
        self.proxy_pass = os.environ.get("CONTROL_PROXY_PASS", "")

    def upload_limit_bytes(self) -> int | None:
        if self.max_upload_mb <= 0:
            return None
        return self.max_upload_mb * 1024 * 1024

    def tmp_dir(self) -> Path:
        return self.data_dir / "tmp"

    def uploads_dir(self) -> Path:
        return self.data_dir / "uploads"

    def imports_dir(self) -> Path:
        return self.data_dir / "imports"

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.packages_dir.mkdir(parents=True, exist_ok=True)
        self.video_dir.mkdir(parents=True, exist_ok=True)
        self.call_audio_dir.mkdir(parents=True, exist_ok=True)
        (self.call_audio_dir / "voice").mkdir(parents=True, exist_ok=True)
        (self.data_dir / "sync").mkdir(parents=True, exist_ok=True)
        self.tmp_dir().mkdir(parents=True, exist_ok=True)
        self.uploads_dir().mkdir(parents=True, exist_ok=True)
        self.imports_dir().mkdir(parents=True, exist_ok=True)

    def cleanup_import_temps(self) -> None:
        """Xóa file tạm nạp khách còn sót khi lần trước bị tắt giữa chừng."""
        self.ensure_dirs()
        for folder in (self.tmp_dir(), self.uploads_dir()):
            for path in folder.glob("khach-sst-*"):
                try:
                    path.unlink()
                except OSError:
                    continue
            for path in folder.glob("khach-up-*"):
                try:
                    path.unlink()
                except OSError:
                    continue

    def use_disk_temp(self) -> None:
        self.ensure_dirs()
        os.environ["TMPDIR"] = str(self.tmp_dir())
        tempfile.tempdir = str(self.tmp_dir())


settings = ServerSettings()
settings.ensure_dirs()
