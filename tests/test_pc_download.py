"""Router phục vụ bộ cài Windows từ dist/ — dùng trên hub cũ, không đụng desk."""

from __future__ import annotations

import unittest

from fastapi import FastAPI
from fastapi.testclient import TestClient

from control_plane.pc_download import router


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


class PcDownloadRouterTests(unittest.TestCase):
    def test_exe_is_windows_installer(self) -> None:
        client = _client()
        response = client.get("/tai/pc.exe")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.content.startswith(b"MZ"))
        self.assertGreater(len(response.content), 1_000_000)
        disposition = response.headers.get("content-disposition", "")
        self.assertIn("ghiam-phan-mem-pc-setup-", disposition)
        self.assertIn(".exe", disposition)
        alias = client.get("/tai/cai-dat-pc.exe")
        self.assertEqual(alias.status_code, 200)
        self.assertTrue(alias.content.startswith(b"MZ"))

    def test_zip_is_pk_archive(self) -> None:
        client = _client()
        response = client.get("/tai/pc.zip")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.content.startswith(b"PK"))
        self.assertGreater(len(response.content), 1000)
        alias = client.get("/tai/phan-mem-pc.zip")
        self.assertEqual(alias.status_code, 200)
        self.assertTrue(alias.content.startswith(b"PK"))

    def test_guide_page_has_download_buttons(self) -> None:
        client = _client()
        page = client.get("/tai-pc")
        self.assertEqual(page.status_code, 200)
        self.assertIn("/tai/pc.exe", page.text)
        self.assertIn("/tai/pc.zip", page.text)
        self.assertIn("Tải bộ cài Windows", page.text)

    def test_software_info_reports_installer(self) -> None:
        client = _client()
        body = client.get("/v1/pc/software").json()
        self.assertEqual(body.get("downloadExe"), "/tai/pc.exe")
        self.assertEqual(body.get("download"), "/tai/pc.zip")
        self.assertIn("ghiam-phan-mem-pc-setup-", (body.get("installer") or {}).get("name") or "")
        self.assertGreater((body.get("installer") or {}).get("bytes") or 0, 1_000_000)
