from __future__ import annotations

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

from fb_poller.config import ROOT


class MetaGraphSettings(BaseSettings):
    """Hướng 2 — Graph API cho Page công khai (PPCA hoặc Page bạn quản lý)."""

    model_config = SettingsConfigDict(
        env_file=str(ROOT / ".env"),
        env_file_encoding="utf-8",
        env_prefix="META_GRAPH_",
        extra="ignore",
    )

    api_version: str = "v27.0"
    access_token: str = ""
    app_id: str = ""
    app_secret: str = ""

    max_retries: int = 5
    backoff_base_sec: float = 2.0
    request_timeout_sec: float = 60.0

    pages_file: Path = ROOT / "data" / "meta_pages.txt"
    default_post_limit: int = 100
    max_posts_per_page_per_run: int = 500
    incremental_post_limit: int = 100
    max_comments_per_post: int = 200
    comment_posts_per_sync: int = 25

    ui_host: str = "127.0.0.1"
    ui_port: int = 8091
    ui_token: str = ""

    auto_sync: bool = True
    auto_demo: bool = True
    sync_interval_sec: int = 900
    ui_refresh_sec: int = 20

    @property
    def resolved_token(self) -> str:
        token = (self.access_token or "").strip()
        if token:
            return token
        app_id = (self.app_id or "").strip()
        secret = (self.app_secret or "").strip()
        if app_id and secret:
            return f"{app_id}|{secret}"
        return ""

    @property
    def app_token(self) -> str:
        app_id = (self.app_id or "").strip()
        secret = (self.app_secret or "").strip()
        if app_id and secret:
            return f"{app_id}|{secret}"
        return ""


class ContentLibrarySettings(BaseSettings):
    """Hướng 3 — lập kế hoạch local; truy vấn thật chỉ chạy trong Meta SRE."""

    model_config = SettingsConfigDict(
        env_file=str(ROOT / ".env"),
        env_file_encoding="utf-8",
        env_prefix="META_CL_",
        extra="ignore",
    )

    environment: str = "sre"
    export_dir: Path = ROOT / "data" / "content_library_exports"
    max_results_per_query: int = 100_000
    search_path: str = "facebook/posts/preview"


def get_graph_settings() -> MetaGraphSettings:
    return MetaGraphSettings()


def get_content_library_settings() -> ContentLibrarySettings:
    settings = ContentLibrarySettings()
    settings.export_dir.mkdir(parents=True, exist_ok=True)
    return settings
