from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from fb_poller.storage.models import Base


class MetaPage(Base):
    """Fanpage theo dõi qua Graph API."""

    __tablename__ = "meta_pages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    page_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    graph_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    username: Mapped[str | None] = mapped_column(String(256), nullable=True)
    name: Mapped[str | None] = mapped_column(String(512), nullable=True)
    link: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    fan_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sync_cursor: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_post_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class MetaPagePost(Base):
    """Bài viết công khai lấy từ /published_posts."""

    __tablename__ = "meta_page_posts"
    __table_args__ = (UniqueConstraint("graph_post_id", name="uq_meta_graph_post_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    graph_post_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    page_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    message: Mapped[str | None] = mapped_column(Text, nullable=True)
    story: Mapped[str | None] = mapped_column(Text, nullable=True)
    permalink_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    full_picture: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    status_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    comment_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    reaction_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    share_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    comments_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    raw_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class MetaPageComment(Base):
    """Comment công khai trên bài Page. PPCA có thể không trả về comment id."""

    __tablename__ = "meta_page_comments"
    __table_args__ = (UniqueConstraint("comment_key", name="uq_meta_comment_key"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    comment_key: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    graph_comment_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    graph_post_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    page_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    parent_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    message: Mapped[str | None] = mapped_column(Text, nullable=True)
    like_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    comment_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    raw_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class MetaSyncRun(Base):
    __tablename__ = "meta_sync_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    page_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    posts_fetched: Mapped[int] = mapped_column(Integer, default=0)
    comments_fetched: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(32), default="running")
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)


class ContentLibraryJob(Base):
    """Metadata truy vấn Content Library. Không lưu nội dung bài viết raw."""

    __tablename__ = "meta_cl_jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    query: Mapped[str] = mapped_column(Text, nullable=False)
    since_unix: Mapped[int | None] = mapped_column(Integer, nullable=True)
    until_unix: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="planned")
    result_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    notebook_path: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
