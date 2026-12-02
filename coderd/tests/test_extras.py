from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import threading

from worker.agent import run_turn
from worker.commands import seed_commands
from worker.extras import (
    load_pins,
    pin_add,
    render_doc_search,
    search_learn_docs,
    set_model_config,
    user_git_commit,
)
from worker.scene import plan_scene
from worker.tools import run_tool
from worker.workspace import Workspace


class ExtrasTests(unittest.TestCase):
    def test_pins_and_doc_search(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "work"
            seed_commands(root)
            hint = pin_add(root, "/ghim")
            self.assertIn("không ghim", hint.lower())
            added = pin_add(root, "/tim git status")
            self.assertIn("Đã ghim", added)
            self.assertEqual(load_pins(root), ["/tim git status"])
            scene = plan_scene(root, "/doc git commit")
            self.assertIsNotNone(scene)
            assert scene is not None
            self.assertIn("learn", scene.extra.lower())
            empty = render_doc_search(root, "/doc")
            self.assertIn("Gõ", empty)
            hits = search_learn_docs(root, "git")
            self.assertTrue(hits or render_doc_search(root, "xyzzy-no-hit"))

    def test_commit_confirm_and_lint_on_write(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "work"
            workspace = Workspace(root)
            workspace.ensure()
            (root / "a.py").write_text("print(1)\n", encoding="utf-8")
            preview = plan_scene(root, "/commit thử")
            self.assertIsNotNone(preview)
            assert preview is not None
            self.assertEqual(preview.kind, "commit_preview")
            note = user_git_commit(root, "thử")
            self.assertIn("commit", note.lower())
            broken = run_tool(
                workspace,
                "write_file",
                {"path": "bad.py", "content": "def oops(\n"},
                __import__("threading").Event(),
                {},
            )
            self.assertIn("error", broken)

    def test_model_slash_and_vietnamese(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "work"
            seed_commands(root)
            scene = plan_scene(root, "/model qwen2.5:0.5b")
            self.assertIsNotNone(scene)
            assert scene is not None
            self.assertIn("model", scene.extra.lower())
            set_model_config(root, "qwen2.5:0.5b")
            vi = plan_scene(root, "đổi model qwen2.5:0.5b")
            self.assertIsNotNone(vi)
            assert vi is not None
            self.assertIn("model", vi.extra.lower())

    def test_model_switch_blocked(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "work"
            seed_commands(root)
            prev = os.environ.get("CODERD_ALLOW_MODEL_SWITCH")
            os.environ["CODERD_ALLOW_MODEL_SWITCH"] = "0"
            try:
                note = set_model_config(root, "qwen2.5:0.5b")
                self.assertIn("bị tắt", note.lower())
            finally:
                if prev is None:
                    os.environ.pop("CODERD_ALLOW_MODEL_SWITCH", None)
                else:
                    os.environ["CODERD_ALLOW_MODEL_SWITCH"] = prev


    def test_picture_request_draws_tam_duong(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "work"
            workspace = Workspace(root)
            workspace.ensure()
            events: list[tuple[str, str]] = []
            run_turn(
                workspace,
                "làm cho tôi bức ảnh tam dương khai thái",
                lambda _messages, _tools: {"content": "Xin lỗi, tôi không thể tạo ảnh", "tool_calls": []},
                lambda kind, payload: events.append((kind, payload)),
                threading.Event(),
                {},
            )
            texts = "\n".join(payload for kind, payload in events if kind == "text")
            self.assertIn("Tam Dương", texts)
            self.assertIn("ẢNH: /v1/media/", texts)
            self.assertNotIn("Vui lòng cung cấp", texts)
            self.assertNotIn("không thể tạo ảnh", texts.lower())
            called = {"n": 0}

            def complete(_messages, _tools):
                called["n"] += 1
                return {"content": "Xin lỗi, tôi không thể tạo ảnh", "tool_calls": []}

            for phrase in (
                "vẽ cho tôi tam dương khai thái",
                "tạo ảnh con dê",
                "làm hình mừng năm mới",
                "bức tranh ba con dê",
            ):
                run_turn(
                    workspace,
                    phrase,
                    complete,
                    lambda kind, payload: events.append((kind, payload)),
                    threading.Event(),
                    {},
                )
            self.assertEqual(called["n"], 0)
            self.assertGreaterEqual(len(list((root / "images").glob("*.svg"))), 5)
            saved = list((root / "images").glob("tam-duong-khai-thai-*.svg"))
            self.assertGreaterEqual(len(saved), 2)
            self.assertIn("Tam Dương Khai Thái", saved[0].read_text(encoding="utf-8"))
            push = plan_scene(root, "git đã đẩy lên VPS")
            assert push is not None
            commands = [step.command for step in push.steps]
            self.assertIn("git status --short", commands)
            self.assertNotIn("git push", commands)

    def test_mountain_request_draws_instead_of_refusing(self) -> None:
        called = {"n": 0}

        def complete(_messages, _tools):
            called["n"] += 1
            return {
                "content": "Xin lỗi, nhưng tôi không thể cung cấp ảnh núi vì quyền sở hữu.",
                "tool_calls": [],
            }

        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "work"
            workspace = Workspace(root)
            workspace.ensure()
            events: list[tuple[str, str]] = []
            run_turn(
                workspace,
                "vẽ ảnh núi",
                complete,
                lambda kind, payload: events.append((kind, payload)),
                threading.Event(),
                {},
            )
            self.assertEqual(called["n"], 0)
            texts = "\n".join(payload for kind, payload in events if kind == "text")
            self.assertIn("Đã vẽ núi", texts)
            self.assertIn("ẢNH:", texts)
            self.assertNotIn("quyền sở hữu", texts)
            svg = next((root / "images").glob("*.svg")).read_text(encoding="utf-8")
            self.assertIn("Núi", svg)
            from worker.picture import make_picture as draw
            from worker.page import edit_last_page, make_demo

            _name, sea_caption = draw(root, "vẽ ảnh biển")
            self.assertIn("biển", sea_caption)
            page_name, _cap = make_demo(root, "tạo giao diện cửa hàng")
            self.assertIn("Cửa hàng", (root / "pages" / page_name).read_text(encoding="utf-8"))
            edited = edit_last_page(root, "đổi nút màu xanh")
            assert edited is not None
            self.assertIn("#1d4ed8", (root / "pages" / edited[0]).read_text(encoding="utf-8"))

    def test_demo_page_is_written_without_the_model(self) -> None:
        called = {"n": 0}

        def complete(_messages, _tools):
            called["n"] += 1
            return {"content": "```xml\n<layout/>\n```", "tool_calls": []}

        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "work"
            workspace = Workspace(root)
            workspace.ensure()
            events: list[tuple[str, str]] = []
            run_turn(
                workspace,
                "tạo giao diện cho tôi demo",
                complete,
                lambda kind, payload: events.append((kind, payload)),
                threading.Event(),
                {},
            )
            self.assertEqual(called["n"], 0)
            texts = "\n".join(payload for kind, payload in events if kind == "text")
            self.assertIn("TRANG: /v1/pages/", texts)
            page = next((root / "pages").glob("demo-*.html"))
            body = page.read_text(encoding="utf-8")
            self.assertIn("Giao diện demo", body)
            self.assertNotIn("<layout>", body)
            from worker.use import use_context

            hint = use_context(root, "tạo giao diện cho tôi demo")
            self.assertNotIn("git restore", hint)
            self.assertNotIn("scp", hint)

    def test_media_route_serves_svg(self) -> None:
        from fastapi.testclient import TestClient

        from app.main import create_app

        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "work"
            os.environ["CODERD_LOCAL"] = "1"
            os.environ["CODERD_SKIP_KNOWLEDGE"] = "1"
            os.environ["WORKSPACE_ROOT"] = str(root)
            os.environ["CODERD_DB"] = str(Path(tmp) / "coderd.db")
            os.environ["GIT_BARE"] = str(Path(tmp) / "bare.git")
            os.environ["AUTH_TOKEN"] = "user-token"
            os.environ["WORKER_TOKEN"] = "worker-token"
            try:
                app = create_app()
                (root / "images").mkdir(parents=True)
                (root / "images" / "mau.svg").write_text("<svg xmlns='http://www.w3.org/2000/svg'/>", encoding="utf-8")
                client = TestClient(app)
                denied = client.get("/v1/media/mau.svg")
                self.assertEqual(denied.status_code, 401)
                ok = client.get("/v1/media/mau.svg", headers={"Authorization": "Bearer user-token"})
                self.assertEqual(ok.status_code, 200)
                self.assertIn("svg", ok.headers["content-type"])
                missing = client.get("/v1/media/../coderd.env", headers={"Authorization": "Bearer user-token"})
                self.assertEqual(missing.status_code, 404)
            finally:
                os.environ.pop("CODERD_LOCAL", None)
                os.environ.pop("WORKSPACE_ROOT", None)

    def test_store_runs_known_command_and_refuses_wifi_crack(self) -> None:
        from worker.agent import standalone_complete

        with TemporaryDirectory() as tmp:
            workspace = Workspace(Path(tmp))
            seed_commands(workspace.root)
            events: list[tuple[str, str]] = []

            def emit(kind: str, payload: str) -> None:
                events.append((kind, payload))

            run_turn(
                workspace,
                "làm cho tôi phần mềm dò mật khẩu wifi",
                standalone_complete,
                emit,
                threading.Event(),
                {"proc": None},
            )
            text = "\n".join(payload for kind, payload in events if kind == "text")
            self.assertIn("không làm phần mềm dò mật khẩu", text)
            self.assertNotIn("aircrack", text.lower())
            self.assertNotIn("Tôi chạy độc lập", text)
            events.clear()
            run_turn(
                workspace,
                "git stash",
                standalone_complete,
                emit,
                threading.Event(),
                {"proc": None},
            )
            text = "\n".join(payload for kind, payload in events if kind == "text")
            self.assertIn("git stash", text)
            self.assertNotIn("Tôi chạy độc lập", text)


if __name__ == "__main__":
    unittest.main()