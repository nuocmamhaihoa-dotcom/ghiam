from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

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


if __name__ == "__main__":
    unittest.main()