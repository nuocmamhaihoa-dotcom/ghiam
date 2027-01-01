from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from meta_public.content_library.analyze import summarize_posts
from meta_public.content_library.eligibility import EligibilityAnswer, evaluate
from meta_public.content_library.mock_data import search_mock_posts
from meta_public.content_library.notebook import render_notebook
from meta_public.content_library.query_builder import FacebookPostSearch
from meta_public.demo import seed_demo
from meta_public.graph.client import MetaGraphClient
from meta_public.graph.pages import normalize_page_ref, read_page_refs
from meta_public.graph.sync import comment_key, sync_page_posts
from meta_public.settings import MetaGraphSettings, get_graph_settings
from meta_public.storage.models import MetaPageComment, MetaPagePost


class MetaPublicTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db = Path(self._tmp.name) / "meta.db"
        os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{self.db}"
        os.environ["DATA_DIR"] = self._tmp.name
        os.environ["META_GRAPH_ACCESS_TOKEN"] = "test-token"
        os.environ["META_GRAPH_API_VERSION"] = "v27.0"
        os.environ["META_GRAPH_AUTO_SYNC"] = "0"
        os.environ["META_GRAPH_AUTO_DEMO"] = "0"
        os.environ["META_GRAPH_PAGES_FILE"] = str(Path(self._tmp.name) / "missing-pages.txt")

    def tearDown(self) -> None:
        self._tmp.cleanup()
        os.environ.pop("META_GRAPH_ACCESS_TOKEN", None)
        os.environ.pop("META_GRAPH_AUTO_SYNC", None)
        os.environ.pop("META_GRAPH_AUTO_DEMO", None)
        os.environ.pop("META_GRAPH_PAGES_FILE", None)

    def test_settings_read_prefixed_env(self) -> None:
        settings = get_graph_settings()
        self.assertEqual(settings.access_token, "test-token")
        self.assertEqual(settings.api_version, "v27.0")
        self.assertEqual(settings.resolved_token, "test-token")

    def test_app_token_fallback(self) -> None:
        settings = MetaGraphSettings(access_token="", app_id="123", app_secret="secret")
        self.assertEqual(settings.resolved_token, "123|secret")

    def test_normalize_page_ref(self) -> None:
        self.assertEqual(normalize_page_ref("https://www.facebook.com/demo.thanhpho"), "demo.thanhpho")
        self.assertEqual(normalize_page_ref("https://www.facebook.com/profile.php?id=10001"), "10001")
        self.assertEqual(
            normalize_page_ref("https://www.facebook.com/pages/Thanh-Pho/10001"),
            "10001",
        )
        refs = read_page_refs("# comment\n\nhttps://facebook.com/abc\nabc\n")
        self.assertEqual(refs, ["abc"])

    def test_comment_key_without_id(self) -> None:
        key = comment_key("10001_1", {"created_time": "2026-01-01T00:00:00+0000", "message": "xin chao"})
        self.assertTrue(key.startswith("h:"))
        self.assertEqual(key, comment_key("10001_1", {"created_time": "2026-01-01T00:00:00+0000", "message": "xin chao"}))

    async def test_sync_page_posts_and_comments(self) -> None:
        from fb_poller.storage.db import init_db, session_scope
        from fb_poller.config import get_settings
        from sqlalchemy import func, select

        def handler(request: httpx.Request) -> httpx.Response:
            path = request.url.path
            if path.endswith("/demo.page"):
                return httpx.Response(
                    200,
                    json={"id": "10001", "name": "Demo", "username": "demo.page", "link": "https://facebook.com/demo.page"},
                )
            if path.endswith("/10001/published_posts"):
                return httpx.Response(
                    200,
                    json={
                        "data": [
                            {
                                "id": "10001_9001",
                                "message": "Thong bao giao thong",
                                "created_time": "2026-12-28T01:15:00+0000",
                                "permalink_url": "https://www.facebook.com/10001_9001",
                                "comments": {"summary": {"total_count": 1}},
                                "reactions": {"summary": {"total_count": 4}},
                                "shares": {"count": 2},
                            }
                        ]
                    },
                )
            if path.endswith("/10001_9001/comments"):
                return httpx.Response(
                    200,
                    json={
                        "data": [
                            {
                                "message": "Da nhan thong bao",
                                "created_time": "2026-12-28T01:20:00+0000",
                                "like_count": 1,
                            }
                        ]
                    },
                )
            return httpx.Response(404, json={"error": {"message": f"unexpected {path}", "code": 100}})

        await init_db(get_settings())
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as http_client:
            client = MetaGraphClient(get_graph_settings(), http_client=http_client)
            async with session_scope() as session:
                run = await sync_page_posts(session, get_graph_settings(), "demo.page", client=client)
            self.assertEqual(run.status, "ok")
            self.assertEqual(run.posts_fetched, 1)
            self.assertEqual(run.comments_fetched, 1)

        async with session_scope() as session:
            posts = await session.scalar(select(func.count()).select_from(MetaPagePost))
            comments = await session.scalar(select(func.count()).select_from(MetaPageComment))
        self.assertEqual(posts, 1)
        self.assertEqual(comments, 1)

    async def test_demo_ui_lists_posts_and_comments(self) -> None:
        from fb_poller.config import get_settings
        from fb_poller.storage.db import init_db, session_scope
        from meta_public.web import app

        await init_db(get_settings())
        async with session_scope() as session:
            await seed_demo(session)

        with TestClient(app) as client:
            home = client.get("/")
            self.assertEqual(home.status_code, 200)
            self.assertIn("Bài viết Page công khai", home.text)
            self.assertEqual(client.get("/assets/app.js").status_code, 200)
            status = client.get("/api/status").json()
            self.assertGreaterEqual(status["posts"], 3)
            posts = client.get("/api/posts", params={"q": "buyt"}).json()["data"]
            self.assertEqual(len(posts), 1)
            by_comment = client.get("/api/posts", params={"q": "Cho Mo"}).json()["data"]
            self.assertEqual(len(by_comment), 1)
            detail = client.get("/api/posts/10002_8001").json()
            self.assertIn("buyt", detail["message"])
            self.assertGreaterEqual(len(detail["comments"]), 2)
            exported = client.get("/api/export.csv")
            self.assertEqual(exported.status_code, 200)
            self.assertIn("10002_8001", exported.text)

    def test_ui_can_manage_pages_and_plan_library_queries(self) -> None:
        from fb_poller.config import get_settings
        from fb_poller.storage.db import init_db
        from meta_public.web import app
        import asyncio

        asyncio.run(init_db(get_settings()))
        with TestClient(app) as client:
            added = client.post("/api/pages", json={"text": "https://www.facebook.com/demo.page.moi"})
            self.assertEqual(added.status_code, 200)
            self.assertIn("demo.page.moi", added.json()["inserted"])
            pages = client.get("/api/pages").json()["data"]
            self.assertTrue(any(row["page_id"] == "demo.page.moi" for row in pages))
            deleted = client.delete("/api/pages/demo.page.moi")
            self.assertEqual(deleted.status_code, 200)

            plan = client.post("/api/cl/plan", json={"q": "giao & thong", "since": 1, "until": 2})
            self.assertEqual(plan.status_code, 200)
            job_id = plan.json()["id"]
            notebook = client.get(f"/api/cl/jobs/{job_id}/notebook")
            self.assertEqual(notebook.status_code, 200)
            self.assertIn("facebook/posts/preview", notebook.text)
            recorded = client.post(f"/api/cl/jobs/{job_id}/record", json={"matched": 4, "notes": "4 bai"})
            self.assertEqual(recorded.json()["result_count"], 4)

            eligibility = client.post(
                "/api/cl/eligibility",
                json={
                    "academic_or_nonprofit": False,
                    "public_interest_research": True,
                    "can_use_sre": True,
                    "will_not_export_raw": True,
                    "sanctioned_jurisdiction": False,
                },
            )
            self.assertFalse(eligibility.json()["eligible_to_apply"])
            mock = client.post("/api/cl/mock", json={"q": "ha noi"})
            self.assertGreaterEqual(mock.json()["matched"], 1)

    def test_content_library_mock_and_notebook(self) -> None:
        summary = summarize_posts(search_mock_posts("ha noi"))
        self.assertGreaterEqual(summary["matched"], 1)
        self.assertIn("by_day", summary)
        notebook = render_notebook(FacebookPostSearch(q="ha & noi", since=1, until=2))
        self.assertIn("facebook/posts/preview", notebook)
        self.assertIn("Không tải raw post", notebook)
        self.assertNotIn("rows.json", notebook)

    def test_startup_seeds_demo_when_empty(self) -> None:
        from meta_public.web import app

        os.environ.pop("META_GRAPH_ACCESS_TOKEN", None)
        os.environ["META_GRAPH_AUTO_DEMO"] = "1"
        os.environ["META_GRAPH_AUTO_SYNC"] = "0"
        with TestClient(app) as client:
            status = client.get("/api/status").json()
            self.assertGreaterEqual(status["posts"], 3)
            self.assertTrue(status["automation"]["bootstrap"]["seeded_demo"])
            skipped = client.post("/api/automation/sync").json()
            self.assertEqual(skipped["skipped"], "missing_token")

    def test_eligibility_blocks_commercial_use(self) -> None:
        result = evaluate(
            EligibilityAnswer(
                academic_or_nonprofit=False,
                public_interest_research=True,
                can_use_sre=True,
                will_not_export_raw=True,
                sanctioned_jurisdiction=False,
            )
        )
        self.assertFalse(result["eligible_to_apply"])
        self.assertTrue(result["blockers"])


if __name__ == "__main__":
    unittest.main()
