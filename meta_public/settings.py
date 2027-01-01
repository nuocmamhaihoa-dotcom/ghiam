from __future__ import annotations

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from fb_poller.config import ROOT


class MetaGraphSettings(BaseSettings):
    """Hướng 2 — Page Public Content Access qua Graph API."""

    model_config = SettingsConfigDict(
        env_file=str(ROOT / ".env"),
        env_file_encoding="utf-8",
        env_prefix="META_GRAPH_",
        extra="ignore",
    )

    api_version: str = Field(default="v21.0", alias="API_VERSION")
    access_token: str = Field(default="", alias="ACCESS_TOKEN")
    app_id: str = Field(default="", alias="APP_ID")
    app_secret: str = Field(default="", alias="APP_SECRET")

    # Rate limit / retry
    max_retries: int = Field(default=5, alias="MAX_RETRIES")
    backoff_base_sec: float = Field(default=2.0, alias="BACKOFF_BASE_SEC")
    request_timeout_sec: float = Field(default=60.0, alias="REQUEST_TIMEOUT_SEC")

    pages_file: Path = Field(default=ROOT / "data" / "meta_pages.txt", alias="PAGES_FILE")
    default_post_limit: int = Field(default=100, alias="DEFAULT_POST_LIMIT")
    max_posts_per_page_per_run: int = Field(default=500, alias="MAX_POSTS_PER_PAGE_PER_RUN")


class ContentLibrarySettings(BaseSettings):
    """Hướng 3 — chỉ chạy trong Meta Secure Research Environment (SRE)."""

    model_config = SettingsConfigDict(
        env_file=str(ROOT / ".env"),
        env_file_encoding="utf-8",
        env_prefix="META_CL_",
        extra="ignore",
    )

    # Trong SRE, client do Meta cấp — biến tên gợi ý theo tài liệu nội bộ SRE
    environment: str = Field(default="sre", alias="ENVIRONMENT")
    api_base: str = Field(default="", alias="API_BASE")
    export_dir: Path = Field(default=ROOT / "data" / "content_library_exports", alias="EXPORT_DIR")
    max_results_per_query: int = Field(default=100_000, alias="MAX_RESULTS_PER_QUERY")


def get_graph_settings() -> MetaGraphSettings:
    return MetaGraphSettings()


def get_content_library_settings() -> ContentLibrarySettings:
    settings = ContentLibrarySettings()
    settings.export_dir.mkdir(parents=True, exist_ok=True)
    return settings