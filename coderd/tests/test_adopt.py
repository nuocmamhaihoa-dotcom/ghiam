from __future__ import annotations

import json
import os
import sys
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

os.environ.setdefault("AUTH_TOKEN", "user-token")
os.environ.setdefault("WORKER_TOKEN", "worker-token")
os.environ.setdefault("CODERD_SKIP_KNOWLEDGE", "1")

from fastapi.testclient import TestClient

from app.main import create_app
from worker.adopt import compact_history, fill_placeholders, project_rules
from worker.agent import run_turn, system_prompt
from worker.commands import seed_commands
from worker.scene import is_safe, plan_scene
from worker.tools import run_cmd, run_tool
from worker.workspace import Workspace

AUTH = {"Authorization": "Bearer user-token"}


class AdoptTests(unittest.TestCase):
    def test_plan_then_act_and_resume(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "work"
            seed_commands(root)
            planned = plan_scene(root, "/plan xem những file đã đổi")
            self.assertIsNotNone(planned)
            assert planned is not None
            self.assertEqual(planned.kind, "plan")
            self.assertTrue(planned.steps)
            self.assertTrue(all(not step.run for step in planned.steps))
            events: list[tuple[str, str]] = []
            run_turn(
                Workspace(root),
                "/plan xem những file đã đổi",
                lambda *_a, **_k: {"content": "không", "tool_calls": []},
                lambda kind, payload: events.append((kind, payload)),
                threading.Event(),
                {},
            )
            shown = "\n".join(payload for kind, payload in events if kind == "text")
            self.assertIn("Chưa chạy", shown)
            self.assertFalse(any(kind == "tool" for kind, _payload in events))
            acted: list[tuple[str, str]] = []
            run_turn(
                Workspace(root),
                "/lam",
                lambda *_a, **_k: {"content": "không", "tool_calls": []},
                lambda kind, payload: acted.append((kind, payload)),
                threading.Event(),
                {},
            )
            self.assertTrue(any(kind == "tool" for kind, _payload in acted))
            again: list[tuple[str, str]] = []
            run_turn(
                Workspace(root),
                "/tiep",
                lambda *_a, **_k: {"content": "không", "tool_calls": []},
                lambda kind, payload: again.append((kind, payload)),
                threading.Event(),
                {},
            )
            replay = "\n".join(payload for kind, payload in again if kind == "text")
            self.assertIn("git status", replay)

    def test_explain_fill_allow_rules_and_compact(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "work"
            workspace = Workspace(root)
            workspace.ensure()
            seed_commands(root)
            (root / "hello.py").write_text("print(1)\n", encoding="utf-8")
            (root / "AGENTS.md").write_text("Ưu tiên pytest.\n", encoding="utf-8")
            self.assertIn("hello.py", fill_placeholders("cat {{file}}", root, "sửa hello.py"))
            self.assertIn("pytest", project_rules(root))
            self.assertIn("Ưu tiên pytest", system_prompt(workspace, "chạy test"))
            (root / ".coderd").mkdir(exist_ok=True)
            (root / ".coderd" / "allow.txt").write_text("echo hello\n", encoding="utf-8")
            self.assertTrue(is_safe("echo hello", root))
            self.assertFalse(is_safe("curl http://example.com", root))
            self.assertTrue(is_safe("pwd", root))
            self.assertTrue(is_safe("ls -la", root))
            self.assertFalse(is_safe("pwd; echo INJECT", root))
            self.assertFalse(is_safe("ls | tee out.txt", root))
            self.assertFalse(is_safe("pytestx", root))
            self.assertFalse(is_safe("git difftool", root))
            explained = plan_scene(root, "/giai git status --short")
            self.assertIsNotNone(explained)
            assert explained is not None
            self.assertIn("--short", explained.extra)
            compact = compact_history(
                [
                    {"role": "user", "content": "một " * 40},
                    {"role": "assistant", "content": "a"},
                    {"role": "user", "content": "hai"},
                    {"role": "assistant", "content": "b"},
                    {"role": "user", "content": "ba"},
                    {"role": "assistant", "content": "c"},
                    {"role": "user", "content": "bốn"},
                    {"role": "assistant", "content": "d"},
                ]
            )
            self.assertEqual(compact[0]["role"], "user")
            self.assertIn("Tóm tắt trước", compact[0]["content"])
            self.assertEqual(len(compact), 5)
            events: list[tuple[str, str]] = []
            run_turn(
                workspace,
                "/tom-tat",
                lambda *_a, **_k: {"content": "không", "tool_calls": []},
                lambda kind, payload: events.append((kind, payload)),
                threading.Event(),
                {},
                None,
                [{"role": "user", "content": "xem những file đã đổi"}],
            )
            self.assertTrue((root / ".coderd" / "memory.md").is_file())
            blocked = run_cmd("sudo rm -rf /", root, threading.Event(), {}, timeout=1)
            chained = run_cmd("pwd; echo PWN", root, threading.Event(), {}, timeout=1)
            self.assertEqual(chained.get("exit_code"), 126)
            self.assertEqual(blocked.get("exit_code"), 126)

    def test_undo_restores_file_after_write(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "work"
            workspace = Workspace(root)
            workspace.ensure()
            note = root / "note.txt"
            note.write_text("cũ\n", encoding="utf-8")
            run_tool(workspace, "write_file", {"path": "note.txt", "content": "mới\n"}, threading.Event(), {})
            self.assertEqual(note.read_text(encoding="utf-8"), "mới\n")
            events: list[tuple[str, str]] = []
            run_turn(
                workspace,
                "/undo",
                lambda *_a, **_k: {"content": "không", "tool_calls": []},
                lambda kind, payload: events.append((kind, payload)),
                threading.Event(),
                {},
            )
            shown = "\n".join(payload for kind, payload in events if kind == "text")
            self.assertIn("hoàn tác", shown.lower())
            self.assertEqual(note.read_text(encoding="utf-8"), "cũ\n")

    def test_install_knowledge_unpacks_once(self) -> None:
        import tarfile
        from unittest.mock import patch

        from worker.knowledge import install_knowledge

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            bundle = root / "tiny.tar.gz"
            page = root / "git.md"
            page.write_text("git status\n", encoding="utf-8")
            with tarfile.open(bundle, "w:gz") as archive:
                archive.add(page, arcname="lenh/git.md")
            work = root / "work"
            os.environ["CODERD_SKIP_KNOWLEDGE"] = "0"
            try:
                with patch("worker.knowledge.bundle_path", return_value=bundle):
                    self.assertTrue(install_knowledge(work))
                    self.assertIn("git status", (work / "learn" / "lenh" / "git.md").read_text(encoding="utf-8"))
                    self.assertFalse(install_knowledge(work))
            finally:
                os.environ["CODERD_SKIP_KNOWLEDGE"] = "1"
    def setUp(self) -> None:
        self.tmp = TemporaryDirectory()
        self.root = Path(self.tmp.name)
        os.environ["CODERD_LOCAL"] = "1"
        os.environ["WORKSPACE_ROOT"] = str(self.root / "work")
        os.environ.pop("MODEL_BASE_URL", None)
        os.environ["CODERD_DB"] = str(self.root / "coderd.db")
        os.environ["GIT_BARE"] = str(self.root / "bare.git")
        os.environ["AUTH_TOKEN"] = "user-token"
        os.environ["WORKER_TOKEN"] = "worker-token"
        self.app = create_app()
        self.client = TestClient(self.app)

    def tearDown(self) -> None:
        os.environ.pop("CODERD_LOCAL", None)
        os.environ.pop("WORKSPACE_ROOT", None)
        self.tmp.cleanup()

    def test_fork_copies_messages(self) -> None:
        session = self.client.post("/v1/sessions", headers=AUTH).json()
        self.client.post(
            f"/v1/sessions/{session['id']}/messages",
            headers=AUTH,
            json={"text": "/help"},
        )
        for _ in range(80):
            listed = self.client.get(f"/v1/sessions/{session['id']}/messages", headers=AUTH).json()
            if listed and listed[0]["state"] == "done":
                break
        cloned = self.client.post(f"/v1/sessions/{session['id']}/fork", headers=AUTH)
        self.assertEqual(cloned.status_code, 200)
        new_id = cloned.json()["id"]
        self.assertNotEqual(new_id, session["id"])
        copies = self.client.get(f"/v1/sessions/{new_id}/messages", headers=AUTH).json()
        self.assertEqual(copies[0]["body"], "/help")
        self.assertTrue(any(event["kind"] == "text" for event in copies[0]["events"]))

    def test_session_title_and_export(self) -> None:
        session = self.client.post("/v1/sessions", headers=AUTH).json()
        patched = self.client.patch(
            f"/v1/sessions/{session['id']}",
            headers=AUTH,
            json={"title": "Kịch bản thử"},
        )
        self.assertEqual(patched.status_code, 200)
        self.assertEqual(patched.json()["title"], "Kịch bản thử")
        listed = self.client.get("/v1/sessions", headers=AUTH).json()
        self.assertEqual(listed[0]["title"], "Kịch bản thử")
        exported = self.client.get(f"/v1/sessions/{session['id']}/export", headers=AUTH)
        self.assertEqual(exported.status_code, 200)
        payload = exported.json()
        self.assertIn("messages", payload)
        self.assertEqual(payload["session"]["title"], "Kịch bản thử")
        pins = self.client.get("/v1/pins", headers=AUTH)
        self.assertEqual(pins.status_code, 200)
        self.assertIn("pins", pins.json())
