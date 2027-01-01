from __future__ import annotations

import json

from sqlalchemy.ext.asyncio import AsyncSession

from meta_public.content_library.notebook import write_notebook
from meta_public.content_library.query_builder import FacebookPostSearch, build_params
from meta_public.settings import get_content_library_settings
from meta_public.storage.models import ContentLibraryJob


async def create_plan(
    session: AsyncSession,
    *,
    q: str,
    since: int | None = None,
    until: int | None = None,
) -> ContentLibraryJob:
    search = FacebookPostSearch(q=q, since=since, until=until)
    params = build_params(search)
    settings = get_content_library_settings()
    stamp = params.get("since") or "all"
    notebook = settings.export_dir / f"cl_query_{stamp}.py"
    write_notebook(search, notebook, settings)
    plan_path = settings.export_dir / "last_query_plan.json"
    plan_path.write_text(json.dumps(params, ensure_ascii=False, indent=2), encoding="utf-8")
    job = ContentLibraryJob(
        query=q,
        since_unix=since,
        until_unix=until,
        status="planned",
        notebook_path=str(notebook),
        notes=str(plan_path),
    )
    session.add(job)
    await session.flush()
    return job
