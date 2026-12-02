from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
import unittest
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

os.environ.setdefault("AUTH_TOKEN", "user-token")
os.environ.setdefault("WORKER_TOKEN", "worker-token")
os.environ.setdefault("CODERD_SKIP_KNOWLEDGE", "1")

from fastapi.testclient import TestClient  # noqa: E402

from app.main import create_app  # noqa: E402
from app import db as appdb
from worker.agent import collect_turn, normalize_reply, parse_text_tools, run_turn, scripted_complete, system_prompt
from worker.commands import LIMIT, extract_commands, seed_commands, store_commands
from worker.scene import plan_scene, render_scene
from worker.use import link_learned, use_context
from worker.study import (  # noqa: E402
    OPEN_SOURCES,
    begin_hours,
    discover_catalog,
    prefetch_catalog,
    extract_examples,
    extract_notes,
    grounded,
    hours_done,
    ingest_all,
    ingest_sources,
    merge_lessons,
    parse_lessons,
    study_hours,
    study_once,
)
from worker.tools import run_cmd, run_tool  # noqa: E402
from worker.workspace import Workspace  # noqa: E402

AUTH = {"Authorization": "Bearer user-token"}


class ApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = TemporaryDirectory()
        self.root = Path(self.tmp.name)
        os.environ.pop("CODERD_LOCAL", None)
        os.environ.pop("WORKSPACE_ROOT", None)
        os.environ.pop("MODEL_BASE_URL", None)
        os.environ["CODERD_DB"] = str(self.root / "coderd.db")
        os.environ["GIT_BARE"] = str(self.root / "bare.git")
        os.environ["AUTH_TOKEN"] = "user-token"
        os.environ["WORKER_TOKEN"] = "worker-token"
        self.app = create_app()
        self.client = TestClient(self.app)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_health_is_public_and_api_requires_token(self) -> None:
        health = self.client.get("/health")
        self.assertEqual(health.status_code, 200)
        self.assertEqual(health.json(), {"ok": True, "anh": True, "ban": "nang-cap"})
        denied = self.client.post("/v1/sessions")
        self.assertEqual(denied.status_code, 401)
        page = self.client.get("/")
        self.assertEqual(page.status_code, 200)
        self.assertIn("Đoạn chat mới", page.text)
        self.assertIn('id="composer"', page.text)
        self.assertIn("Đang chờ trợ lý", page.text)
        self.assertIn("Máy đang mở", page.text)
        self.assertIn('id="chips"', page.text)
        self.assertIn("/map", page.text)
        self.assertIn("/cong-cu", page.text)
        self.assertIn("/plan", page.text)
        self.assertIn("fork-session", page.text)
        self.assertIn("export-session", page.text)
        self.assertIn('id="scrim"', page.text)
        self.assertIn("close-sidebar", page.text)
        self.assertIn("top-new", page.text)
        self.assertIn("Máy tự tìm lệnh", page.text)
        self.assertIn("ui-2026-12-02-audit76", page.text)
        self.assertIn("max-height: 44px", page.text)
        self.assertIn("no-store", page.headers.get("cache-control", ""))
        self.assertNotIn("Đang chờ PC", page.text)
        self.assertNotIn("PC: chưa rõ", page.text)
        self.assertNotIn("user-token", page.text)

    def test_home_cookie_opens_the_api(self) -> None:
        page = self.client.get("/")
        self.assertEqual(page.cookies.get("coderd_token"), "user-token")
        opened = self.client.get("/v1/sessions")
        self.assertEqual(opened.status_code, 200)
        self.assertEqual(opened.json(), [])

    def test_message_stays_queued_across_restart(self) -> None:
        session = self.client.post("/v1/sessions", headers=AUTH).json()
        message = self.client.post(
            f"/v1/sessions/{session['id']}/messages",
            headers=AUTH,
            json={"text": "xin chào"},
        ).json()
        self.assertEqual(message["state"], "queued")
        again = TestClient(create_app())
        listed = again.get(f"/v1/sessions/{session['id']}/messages", headers=AUTH)
        self.assertEqual(listed.status_code, 200)
        self.assertEqual(listed.json()[0]["body"], "xin chào")
        self.assertEqual(listed.json()[0]["state"], "queued")
        sessions = again.get("/v1/sessions", headers=AUTH)
        self.assertEqual(sessions.status_code, 200)
        self.assertEqual(sessions.json()[0]["title"], "xin chào")

    def hello(self, name: str = "pc") -> dict:
        return {
            "type": "hello",
            "token": "worker-token",
            "hostname": name,
            "cpu": 4,
            "ram": 8_000_000_000,
            "ram_free": 4_000_000_000,
        }

    def test_second_worker_is_rejected_and_reconnect_keeps_one_row(self) -> None:
        with self.client.websocket_connect("/v1/workers/connect") as first:
            first.send_json(self.hello("pc"))
            self.assertEqual(first.receive_json()["type"], "hello_ok")
            with self.client.websocket_connect("/v1/workers/connect") as second:
                second.send_json(self.hello("pc"))
                rejected = second.receive_json()
                self.assertEqual(rejected["reason"], "already-attached")
            workers = self.client.get("/v1/workers", headers=AUTH).json()
            self.assertEqual(len(workers), 1)
        with self.client.websocket_connect("/v1/workers/connect") as third:
            third.send_json(self.hello("pc"))
            self.assertEqual(third.receive_json()["type"], "hello_ok")
            workers = self.client.get("/v1/workers", headers=AUTH).json()
            self.assertEqual(len(workers), 1)
            self.assertEqual(workers[0]["status"], "online")

    def test_stale_or_detached_worker_is_offline(self) -> None:
        with self.client.websocket_connect("/v1/workers/connect") as socket:
            socket.send_json(self.hello("pc"))
            socket.receive_json()
        workers = self.client.get("/v1/workers", headers=AUTH).json()
        self.assertEqual(workers[0]["status"], "offline")
        old = (datetime.now(timezone.utc) - timedelta(seconds=90)).isoformat(timespec="seconds")
        with sqlite3.connect(os.environ["CODERD_DB"]) as conn:
            conn.execute("UPDATE workers SET attached = 1, last_seen = ?", (old,))
        workers = self.client.get("/v1/workers", headers=AUTH).json()
        self.assertEqual(workers[0]["status"], "offline")

    def test_offline_message_waits_then_runs_one_at_a_time(self) -> None:
        session = self.client.post("/v1/sessions", headers=AUTH).json()
        first = self.client.post(
            f"/v1/sessions/{session['id']}/messages",
            headers=AUTH,
            json={"text": "một"},
        ).json()
        second = self.client.post(
            f"/v1/sessions/{session['id']}/messages",
            headers=AUTH,
            json={"text": "hai"},
        ).json()
        self.assertEqual(first["state"], "queued")
        self.assertEqual(second["state"], "queued")
        with self.client.websocket_connect("/v1/workers/connect") as socket:
            socket.send_json(self.hello())
            socket.receive_json()
            assigned = socket.receive_json()
            self.assertEqual(assigned["text"], "một")
            listed = self.client.get(f"/v1/sessions/{session['id']}/messages", headers=AUTH).json()
            states = {item["body"]: item["state"] for item in listed}
            self.assertEqual(states["một"], "running")
            self.assertEqual(states["hai"], "queued")
            socket.send_json({"type": "event", "message_id": assigned["message_id"], "kind": "text", "payload": "xong một"})
            socket.send_json({"type": "event", "message_id": assigned["message_id"], "kind": "done", "payload": ""})
            nxt = socket.receive_json()
            self.assertEqual(nxt["text"], "hai")
            self.assertEqual(nxt["history"][0]["content"], "một")
            self.assertIn("xong một", nxt["history"][1]["content"])

    def test_cancel_queued_message(self) -> None:
        session = self.client.post("/v1/sessions", headers=AUTH).json()
        message = self.client.post(
            f"/v1/sessions/{session['id']}/messages",
            headers=AUTH,
            json={"text": "dừng"},
        ).json()
        cancelled = self.client.post(f"/v1/messages/{message['id']}/cancel", headers=AUTH)
        self.assertEqual(cancelled.status_code, 200)
        self.assertEqual(cancelled.json()["state"], "cancelled")

    def test_prior_dialogue_stops_before_current_message(self) -> None:
        session = self.client.post("/v1/sessions", headers=AUTH).json()
        first = self.client.post(
            f"/v1/sessions/{session['id']}/messages",
            headers=AUTH,
            json={"text": "câu trước"},
        ).json()
        second = self.client.post(
            f"/v1/sessions/{session['id']}/messages",
            headers=AUTH,
            json={"text": "câu sau"},
        ).json()
        appdb.add_event(Path(os.environ["CODERD_DB"]), first["id"], "text", "đã trả lời")
        dialogue = appdb.prior_dialogue(Path(os.environ["CODERD_DB"]), session["id"], second["id"])
        self.assertEqual(dialogue[0]["content"], "câu trước")
        self.assertEqual(dialogue[1]["content"], "đã trả lời")


class LocalApiTests(unittest.TestCase):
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

    def wait_state(self, session_id: str, wanted: str) -> dict:
        listed: list[dict] = []
        for _ in range(80):
            listed = self.client.get(f"/v1/sessions/{session_id}/messages", headers=AUTH).json()
            if listed and listed[0]["state"] == wanted:
                return listed[0]
            time.sleep(0.05)
        state = listed[0]["state"] if listed else "empty"
        self.fail("không xong: " + state)

    def test_local_hub_answers_vietnamese_without_a_worker(self) -> None:
        session = self.client.post("/v1/sessions", headers=AUTH).json()
        posted = self.client.post(
            f"/v1/sessions/{session['id']}/messages",
            headers=AUTH,
            json={"text": "xem những file đã đổi"},
        ).json()
        self.assertIn(posted["state"], {"queued", "running", "done"})
        done = self.wait_state(session["id"], "done")
        texts = "\n".join(event["payload"] for event in done["events"] if event["kind"] == "text")
        self.assertIn("Kịch bản", texts)
        self.assertIn("git status", texts)
        workers = self.client.get("/v1/workers", headers=AUTH).json()
        self.assertEqual(workers, [])

    def test_local_greeting_does_not_wait_for_a_pc(self) -> None:
        session = self.client.post("/v1/sessions", headers=AUTH).json()
        self.client.post(
            f"/v1/sessions/{session['id']}/messages",
            headers=AUTH,
            json={"text": "xin chào"},
        )
        done = self.wait_state(session["id"], "done")
        texts = "\n".join(event["payload"] for event in done["events"] if event["kind"] == "text")
        self.assertIn("độc lập", texts)

    def test_status_shows_independent_machine(self) -> None:
        denied = self.client.get("/v1/status")
        self.assertEqual(denied.status_code, 401)
        status = self.client.get("/v1/status", headers=AUTH).json()
        self.assertTrue(status["ok"])
        self.assertTrue(status["local"])
        self.assertTrue(status["ready"])
        self.assertIn("độc lập", status["label"])

    def test_local_market_slash_and_openai_api(self) -> None:
        session = self.client.post("/v1/sessions", headers=AUTH).json()
        self.client.post(
            f"/v1/sessions/{session['id']}/messages",
            headers=AUTH,
            json={"text": "/cong-cu"},
        )
        done = self.wait_state(session["id"], "done")
        texts = "\n".join(event["payload"] for event in done["events"] if event["kind"] == "text")
        self.assertIn("Aider", texts)
        self.assertIn("/map", texts)
        self.assertIn("/plan", texts)
        denied = self.client.post("/v1/chat/completions", json={"messages": [{"role": "user", "content": "/map"}]})
        self.assertEqual(denied.status_code, 401)
        reply = self.client.post(
            "/v1/chat/completions",
            headers=AUTH,
            json={"messages": [{"role": "user", "content": "tìm các công cụ tương tự trên thị trường"}]},
        )
        self.assertEqual(reply.status_code, 200)
        body = reply.json()
        content = body["choices"][0]["message"]["content"]
        self.assertEqual(body["object"], "chat.completion")
        self.assertIn("navi", content)
        stream = self.client.post(
            "/v1/chat/completions",
            headers=AUTH,
            json={"stream": True, "messages": [{"role": "user", "content": "/tim git commit"}]},
        )
        self.assertEqual(stream.status_code, 200)
        self.assertIn("git commit", stream.text)
        self.assertIn("data: [DONE]", stream.text)


class WorkerTests(unittest.TestCase):
    def test_path_stays_inside_workspace(self) -> None:
        with TemporaryDirectory() as tmp:
            workspace = Workspace(Path(tmp) / "work")
            workspace.ensure()
            with self.assertRaises(PermissionError):
                workspace.resolve("../ngoài")
            with self.assertRaises(PermissionError):
                workspace.resolve("/etc/passwd")
            denied = run_tool(workspace, "write_file", {"path": "../x", "content": "a"}, threading.Event(), {})
            self.assertIn("error", denied)

    def test_scripted_hello_prints_4(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "work"
            events: list[tuple[str, str]] = []
            run_turn(
                Workspace(root),
                "tạo hello.py in 2+2 rồi chạy",
                scripted_complete,
                lambda kind, payload: events.append((kind, payload)),
                threading.Event(),
                {},
            )
            self.assertEqual((root / "hello.py").read_text(encoding="utf-8"), "print(2 + 2)\n")
            tools = [json.loads(payload) for kind, payload in events if kind == "tool"]
            self.assertEqual(tools[1]["result"]["stdout"].strip(), "4")
            self.assertEqual(events[-1][0], "done")

    def test_cancel_stops_sleep(self) -> None:
        with TemporaryDirectory() as tmp:
            cancel = threading.Event()
            threading.Timer(0.2, cancel.set).start()
            started = time.monotonic()
            result = run_cmd("sleep 60", Path(tmp), cancel, {})
            self.assertLess(time.monotonic() - started, 5)
            self.assertTrue(result.get("cancelled"))

    def test_command_timeout(self) -> None:
        with TemporaryDirectory() as tmp:
            started = time.monotonic()
            result = run_cmd("sleep 30", Path(tmp), threading.Event(), {}, timeout=0.4)
            self.assertLess(time.monotonic() - started, 5)
            self.assertEqual(result["error"], "quá thời gian")

    def test_stops_after_20_rounds(self) -> None:
        def always(messages, _tools):
            step = sum(1 for item in messages if item.get("role") == "tool")
            return {
                "content": None,
                "tool_calls": [
                    {
                        "id": "x",
                        "type": "function",
                        "function": {"name": "list_dir", "arguments": json.dumps({"path": str(step)})},
                    }
                ],
            }

        with TemporaryDirectory() as tmp:
            events: list[tuple[str, str]] = []
            run_turn(
                Workspace(Path(tmp) / "work"),
                "mãi",
                always,
                lambda kind, payload: events.append((kind, payload)),
                threading.Event(),
                {},
            )
            self.assertEqual(events[-1], ("error", "hết 20 vòng"))

    def test_repeated_tool_stops_with_stdout(self) -> None:
        def complete(messages, _tools):
            if not any(item.get("role") == "tool" for item in messages):
                return {
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "w",
                            "type": "function",
                            "function": {
                                "name": "write_file",
                                "arguments": json.dumps({"path": "hello.py", "content": "print(2 + 2)\n"}),
                            },
                        }
                    ],
                }
            return {
                "content": '{"name": "run_cmd", "arguments": {"command": "python3 hello.py"}}',
                "tool_calls": [
                    {
                        "id": "r",
                        "type": "function",
                        "function": {"name": "run_cmd", "arguments": json.dumps({"command": "python3 hello.py"})},
                    }
                ],
            }

        with TemporaryDirectory() as tmp:
            events: list[tuple[str, str]] = []
            run_turn(
                Workspace(Path(tmp) / "work"),
                "chạy",
                complete,
                lambda kind, payload: events.append((kind, payload)),
                threading.Event(),
                {},
            )
            self.assertEqual(events[-1][0], "done")
            self.assertLess(sum(1 for kind, _payload in events if kind == "tool"), 6)
            self.assertTrue(any(kind == "text" and "4" in payload for kind, payload in events))

    def test_vietnamese_order_builds_a_playbook(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "work"
            seed_commands(root)
            scene = plan_scene(root, "xem những file đã đổi")
            self.assertIsNotNone(scene)
            assert scene is not None
            self.assertTrue(any(step.command.startswith("git status") for step in scene.steps))
            self.assertIn("git status", render_scene(scene))
            commit = plan_scene(root, "ghi commit")
            self.assertIsNotNone(commit)
            assert commit is not None
            self.assertEqual(commit.kind, "commit_preview")
            chain = plan_scene(root, "tạo commit")
            assert chain is not None
            self.assertTrue(
                any(step.command.startswith("git status") for step in chain.steps),
                "chain commit chỉ xem status, commit thật qua /commit --confirm",
            )
            self.assertFalse(any("<" in step.command or ">" in step.command for step in commit.steps))
            self.assertIsNone(plan_scene(root, "xin chào"))
            self.assertIsNone(plan_scene(root, "chạy"))
            help_scene = plan_scene(root, "phần mềm hoạt động độc lập được không")
            self.assertIsNotNone(help_scene)
            assert help_scene is not None
            self.assertIn("Không cần PC", help_scene.extra)
            self.assertIsNone(plan_scene(root, "tạo hello.py in 2+2 rồi chạy"))
            self.assertIsNone(plan_scene(root, "ghi file"))
            counted = plan_scene(root, "hiện tại mình có bao nhiêu câu lệnh")
            self.assertIsNotNone(counted)
            assert counted is not None
            self.assertIn("câu lệnh", counted.extra)
            events: list[tuple[str, str]] = []

            def forbidden(*_args, **_kwargs):
                raise AssertionError("không được gọi model")

            run_turn(
                Workspace(root),
                "xem những file đã đổi",
                forbidden,
                lambda kind, payload: events.append((kind, payload)),
                threading.Event(),
                {},
            )
            shown = "\n".join(payload for kind, payload in events if kind == "text")
            self.assertIn("git status", shown)
            self.assertIn("Kịch bản", shown)
            self.assertEqual(events[-1][0], "done")
            count_events: list[tuple[str, str]] = []
            run_turn(
                Workspace(root),
                "có bao nhiêu câu lệnh",
                forbidden,
                lambda kind, payload: count_events.append((kind, payload)),
                threading.Event(),
                {},
            )
            counted_text = "\n".join(payload for kind, payload in count_events if kind == "text")
            self.assertIn("learn/lenh/python.md", counted_text)
            self.assertEqual(count_events[-1][0], "done")
            mapped = plan_scene(root, "/map")
            self.assertIsNotNone(mapped)
            assert mapped is not None
            self.assertIn("Bản đồ", mapped.title)
            found = plan_scene(root, "/tim git commit")
            self.assertIsNotNone(found)
            assert found is not None
            self.assertTrue(any("commit" in step.command for step in found.steps))
            market = plan_scene(root, "tìm các công cụ tương tự trên thị trường")
            self.assertIsNotNone(market)
            assert market is not None
            self.assertIn("Open Interpreter", market.extra)
            listed = plan_scene(root, "/thi-truong")
            self.assertIsNotNone(listed)
            assert listed is not None
            self.assertIn("/plan", listed.extra)
            features = plan_scene(
                root,
                "tìm tất cả các phần mềm có tính năng tương tự trên thị trường liệt kê các tính năng có thể học tập họ",
            )
            self.assertIsNotNone(features)
            assert features is not None
            self.assertIn("AGENTS.md", features.extra)
            (root / "src").mkdir()
            (root / "src" / "hello.py").write_text("def greet():\n    return 1\n", encoding="utf-8")
            grepped = plan_scene(root, "/grep greet")
            self.assertIsNotNone(grepped)
            assert grepped is not None
            self.assertIn("hello.py", grepped.extra or "")
            asked = collect_turn(Workspace(root), "/help", forbidden)
            self.assertIn("/map", asked)
            result = run_tool(Workspace(root), "search_text", {"query": "greet"}, threading.Event(), {})
            self.assertTrue(any(hit.get("path") == "src/hello.py" for hit in result.get("hits") or []))

    def test_ask_cli_prints_market_tools(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "work"
            seed_commands(root)
            env = os.environ.copy()
            env["WORKSPACE_ROOT"] = str(root)
            env["PYTHONPATH"] = str(ROOT)
            env.pop("MODEL_BASE_URL", None)
            env.pop("CODERD_SCRIPTED", None)
            proc = subprocess.run(
                [sys.executable, "-m", "worker.ask", "/cong-cu"],
                cwd=str(ROOT),
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("Aider", proc.stdout)

    def test_study_skips_model_when_chat_is_waiting(self) -> None:
        calls = {"n": 0, "ask": 0}

        def clock() -> float:
            calls["n"] += 1
            return 1_000_000 + calls["n"] * 10

        def fetch(_url: str) -> str:
            return "Alpha keeps a namespace so a later lookup finds the same object.\n"

        def ask(_prompt: str) -> str:
            calls["ask"] += 1
            return "- không dùng model khi chat đang chờ"

        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "work"
            database = root / "coderd.db"
            appdb.init_db(database)
            session = appdb.create_session(database)
            appdb.add_message(database, session["id"], "xin chào")
            self.assertTrue(appdb.has_live_chat(database))
            rounds = study_hours(
                root,
                database,
                ask,
                25 / 3600,
                fetch=fetch,
                clock=clock,
                catalog=(("alpha", "https://example.test/a"),),
            )
            self.assertGreaterEqual(rounds, 1)
            self.assertEqual(calls["ask"], 0)
            self.assertTrue((root / "learn" / "the" / "alpha.md").is_file())

    def test_study_keeps_a_lesson_once(self) -> None:
        self.assertEqual(parse_lessons("- không có\n- Có\n- 4\n- 2 cộng 2 bằng 4\n- 2 cộng 2 bằng 4"), ["2 cộng 2 bằng 4"])
        self.assertIn("phép cộng", merge_lessons("- phép cộng\n", ["phép cộng", "in ra 4"]))
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            database = root / "coderd.db"
            appdb.init_db(database)
            session = appdb.create_session(database)
            message = appdb.add_message(database, session["id"], "2+2")
            appdb.set_message_state(database, message["id"], "done")
            appdb.add_event(database, message["id"], "text", "bằng 4")

            def ask(_prompt: str) -> str:
                return "- 2 cộng 2 bằng 4"

            self.assertEqual(study_once(database, root / "work", ask), 1)
            lesson = (root / "work" / "learn" / "kinh-nghiem.md").read_text(encoding="utf-8")
            self.assertIn("2 cộng 2 bằng 4", lesson)
            self.assertEqual(study_once(database, root / "work", ask), 0)
            self.assertIn("OnUnitActiveSec=3min", (ROOT / "deploy" / "coderd-learn.timer").read_text(encoding="utf-8"))

    def test_ingest_saves_local_and_open_sources(self) -> None:
        sample = (
            "In the following examples, input and output are distinguished by the presence or\n"
            "Comments in Python start with the hash character.\n"
        )
        notes = extract_notes(sample, limit=4)
        self.assertTrue(any("hash character" in note for note in notes))
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "work"
            learn = root / "learn"
            learn.mkdir(parents=True)
            (learn / "python.md").write_text("- print in ra màn hình\n- int đổi chữ thành số\n", encoding="utf-8")

            calls = {"n": 0}

            def fetch(_url: str) -> str:
                calls["n"] += 1
                return "Comments in Python start with the hash character, and extend to the end.\n"

            count = ingest_sources(root, fetch)
            saved = (learn / "da-hoc.md").read_text(encoding="utf-8")
            topic = (learn / "sach" / "python-nhap-mon.md").read_text(encoding="utf-8")
            self.assertGreaterEqual(count, 2)
            self.assertIn("print in ra màn hình", saved)
            self.assertIn("hash character", saved)
            self.assertIn("python-nhap-mon", saved)
            self.assertIn("hash character", topic)
            self.assertGreater(calls["n"], 0)
            again = calls["n"]
            ingest_sources(root, fetch)
            self.assertEqual(calls["n"], again)
            short = (learn / "kinh-nghiem.md").read_text(encoding="utf-8")
            self.assertIn("print in ra màn hình", short)

    def test_six_hour_study_does_not_pause_between_rounds(self) -> None:
        calls = {"n": 0}

        def clock() -> float:
            calls["n"] += 1
            return 1_000_000 + calls["n"] * 10

        def fetch(url: str) -> str:
            if url.endswith("a"):
                return "Alpha keeps a namespace so a later lookup finds the same object.\n"
            return "Beta writes the buffer to disk before the next reader opens it.\n"

        def ask(prompt: str) -> str:
            if "namespace" in prompt or "Alpha" in prompt:
                return "- giữ tên trong không gian tên"
            return "- ghi bộ đệm xuống đĩa"

        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "work"
            database = root / "coderd.db"
            rounds = study_hours(
                root,
                database,
                ask,
                35 / 3600,
                fetch=fetch,
                clock=clock,
                catalog=(("alpha", "https://example.test/a"), ("beta", "https://example.test/b")),
            )
            self.assertGreaterEqual(rounds, 3)
            saved = (root / "learn" / "da-hoc.md").read_text(encoding="utf-8")
            self.assertIn("namespace", saved)
            self.assertIn("buffer", saved)
            lesson = (root / "learn" / "kinh-nghiem.md").read_text(encoding="utf-8")
            self.assertIn("không gian tên", lesson)
            self.assertIn("vòng 3", (root / "learn" / "nhat-ky.md").read_text(encoding="utf-8"))
            skill = (root / "learn" / "the" / "alpha.md").read_text(encoding="utf-8")
            self.assertIn("## Cách làm", skill)
            self.assertIn("namespace", skill)
            self.assertIn("alpha", (root / "learn" / "chi-muc.md").read_text(encoding="utf-8"))
            deep = (root / "learn" / "sach" / "alpha.md").read_text(encoding="utf-8")
            deep += "\n- một bài đào sâu đủ dài để không bị rút ngắn\n"
            (root / "learn" / "sach" / "alpha.md").write_text(deep, encoding="utf-8")
            ingest_sources(root, fetch)
            kept = (root / "learn" / "sach" / "alpha.md").read_text(encoding="utf-8")
            self.assertIn("đào sâu", kept)
        unit = (ROOT / "deploy" / "coderd-learn-6h.service").read_text(encoding="utf-8")
        self.assertIn("study-until.sh", unit)
        self.assertIn("CODERD_STUDY_HOURS=10", unit)
        self.assertIn("TimeoutStartSec=infinity", unit)
        self.assertIn("coderd-learn.timer", (ROOT / "deploy" / "after-study.sh").read_text(encoding="utf-8"))
        self.assertIn("cd /opt/coderd", (ROOT / "deploy" / "watch-study.sh").read_text(encoding="utf-8"))
        self.assertIn("cd /opt/coderd", (ROOT / "deploy" / "after-study.sh").read_text(encoding="utf-8"))
        self.assertIn("OnUnitActiveSec=2min", (ROOT / "deploy" / "coderd-learn-watch.timer").read_text(encoding="utf-8"))

    def test_lesson_must_match_the_source(self) -> None:
        notes = ["SQLite is a C library that provides a lightweight disk-based database."]
        self.assertTrue(grounded("SQLite là cơ sở dữ liệu nhẹ trên đĩa", notes))
        self.assertFalse(grounded("the weather is sunny today", notes))
        self.assertFalse(grounded("colorsys is used in computer vision", notes))
        sample = "Intro\n\n    conn = sqlite3.connect('tutorial.db')\n    cur = conn.cursor()\n"
        self.assertTrue(any("connect" in item for item in extract_examples(sample)))

    def test_study_keeps_going_until_active_time_reaches_the_budget(self) -> None:
        calls = {"n": 0}

        def clock() -> float:
            calls["n"] += 1
            return 1_000_000 + calls["n"] * 10

        def fetch(_url: str) -> str:
            return "SQLite is a C library that provides a lightweight disk-based database.\n"

        def ask(_prompt: str) -> str:
            return "- SQLite là cơ sở dữ liệu nhẹ"

        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "work"
            learn = root / "learn"
            learn.mkdir(parents=True)
            (learn / "tien-do.json").write_text(
                json.dumps({"deadline": 1, "started": 1, "active_seconds": 0, "need_seconds": 25, "offsets": {}}),
                encoding="utf-8",
            )
            rounds = study_hours(
                root,
                root / "coderd.db",
                ask,
                6,
                fetch=fetch,
                clock=clock,
                catalog=(("sqlite", "https://example.test/sqlite"),),
            )
            self.assertGreaterEqual(rounds, 2)
            state = json.loads((learn / "tien-do.json").read_text(encoding="utf-8"))
            self.assertGreaterEqual(state["active_seconds"], 25)
            self.assertIn("Cách làm", (learn / "the" / "sqlite.md").read_text(encoding="utf-8"))

    def test_commands_are_grouped_for_vietnamese(self) -> None:
        text = "Run `git status` then `python3 hello.py`.\nls -la\nSELECT id FROM t\nImports of the form `from __future__ import annotations`.\n"
        found = extract_commands(text)
        self.assertIn("git status", found)
        self.assertIn("python3 hello.py", found)
        self.assertIn("ls -la", found)
        self.assertIn("SELECT id FROM t", found)
        self.assertIn("from __future__ import annotations", found)
        self.assertFalse(any(item.lower().startswith("imports of") for item in found))
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "work"
            self.assertGreaterEqual(store_commands(root, text, "mau"), 4)
            git = (root / "learn" / "lenh" / "git.md").read_text(encoding="utf-8")
            self.assertIn("git status", git)
            self.assertIn("Xem những file đã đổi", git)
            index = (root / "learn" / "lenh" / "muc-luc.md").read_text(encoding="utf-8")
            self.assertIn("tiếng Việt", index)
            self.assertIn("python.md", index)
            phrases = (root / "learn" / "lenh" / "tieng-viet.md").read_text(encoding="utf-8")
            self.assertIn("Xem những file đã đổi", phrases)
        self.assertIn("git add", extract_commands("git-add                          porcelain\n"))
        self.assertIn("curl -I https://example.test", extract_commands("- `curl -I https://example.test`\n"))
        self.assertIn("docker ps", extract_commands("`docker ps`\n"))
        self.assertIn("npm install", extract_commands("`npm install`\n"))
        self.assertIn("cargo build --release", extract_commands("`cargo build --release`\n"))
        self.assertIn("go test ./...", extract_commands("`go test ./...`\n"))
        self.assertIn("gcc -O2 -o app main.c", extract_commands("`gcc -O2 -o app main.c`\n"))
        self.assertIn("php artisan migrate", extract_commands("`php artisan migrate`\n"))
        self.assertIn("kubectl get pods", extract_commands("`kubectl get pods`\n"))
        self.assertIn("terraform apply", extract_commands("`terraform apply`\n"))
        self.assertIn("openssl req -new", extract_commands("`openssl req -new`\n"))
        self.assertIn("composer install", extract_commands("`composer install`\n"))
        self.assertIn("ls -a", extract_commands("`ls {{[-a|--all]}}`\n"))
        self.assertIn("ls --all", extract_commands("`ls {{[-a|--all]}}`\n"))
        self.assertFalse(any("{{" in item for item in extract_commands("`ls {{[-a|--all]}}`\n")))
        self.assertIn("curl -I https://example.test", extract_commands("```bash\ncurl -I https://example.test\n```\n"))
        self.assertIn("apt-get update", extract_commands("`apt-get update`\n"))
        self.assertIn("rg pattern", extract_commands("`rg pattern`\n"))
        self.assertIn("redis-cli GET mykey", extract_commands("redis> GET mykey\n"))
        self.assertIn("go build", extract_commands("// go build\n"))
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "redis-work"
            self.assertGreaterEqual(store_commands(root, "GET mykey\n", "redis-cmd-get"), 1)
            csdl = (root / "learn" / "lenh" / "csdl.md").read_text(encoding="utf-8")
            self.assertIn("redis-cli GET mykey", csdl)
        self.assertTrue(any("os.path.join" in item for item in extract_commands("    os.path.join('a', 'b')\n")))
        self.assertEqual(LIMIT, 99_999)
        self.assertFalse(hours_done(Path("/tmp"), 10))

    def test_catalog_keeps_open_sources_when_cache_exists(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache = root / "learn" / "cache"
            cache.mkdir(parents=True)
            (cache / "catalog.json").write_text(
                json.dumps([["old", "https://example.test/old.txt"]]),
                encoding="utf-8",
            )
            found = discover_catalog(root, lambda _url: "[]")
            names = {name for name, _url in found}
            self.assertIn("python-nhap-mon", names)
            self.assertIn("tldr-curl", names)
            self.assertIn("tldr-kubectl", names)
            self.assertIn("tldr-php", names)
            self.assertIn("tldr-openssl", names)
            self.assertIn("tldr-certbot", names)
            self.assertIn("tldr-apache2ctl", names)
            self.assertIn("art-of-command-line", names)
            self.assertIn("kubectl-quick", names)
            self.assertIn("node-cli", names)
            self.assertIn("go-alldocs", names)
            self.assertIn("rails-command-line", names)
            self.assertIn("laravel-artisan", names)
            self.assertIn(OPEN_SOURCES[0][0], names)
            urls = {url for _name, url in found}
            self.assertIn("https://example.test/old.txt", urls)

    def test_prefetch_saves_deep_sources(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache = root / "learn" / "cache"
            cache.mkdir(parents=True)
            (cache / "catalog.json").write_text(
                json.dumps([["tldr-go", "https://example.test/go.md"], ["tldr-clamav", "https://example.test/clam.md"]]),
                encoding="utf-8",
            )
            loaded = prefetch_catalog(root, fetch=lambda url: "`go test ./...`\n", limit=5, deep_only=True)
            self.assertGreaterEqual(loaded, 1)
            texts = "".join(path.read_text(encoding="utf-8") for path in cache.glob("*.txt") if path.is_file())
            self.assertIn("go test", texts)

    def test_seed_commands_are_grouped_in_vietnamese(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "work"
            self.assertGreater(seed_commands(root), 10)
            phrases = (root / "learn" / "lenh" / "tieng-viet.md").read_text(encoding="utf-8")
            self.assertIn("Xem những file đã đổi", phrases)
            self.assertIn("git.md", (root / "learn" / "lenh" / "muc-luc.md").read_text(encoding="utf-8"))
            self.assertIn("docker.md", (root / "learn" / "lenh" / "muc-luc.md").read_text(encoding="utf-8"))
            self.assertIn("node.md", (root / "learn" / "lenh" / "muc-luc.md").read_text(encoding="utf-8"))
            self.assertIn("bien-dich.md", (root / "learn" / "lenh" / "muc-luc.md").read_text(encoding="utf-8"))
            self.assertIn("go.md", (root / "learn" / "lenh" / "muc-luc.md").read_text(encoding="utf-8"))
            self.assertIn("php.md", (root / "learn" / "lenh" / "muc-luc.md").read_text(encoding="utf-8"))
            self.assertIn("devops.md", (root / "learn" / "lenh" / "muc-luc.md").read_text(encoding="utf-8"))
            self.assertIn("bao-mat.md", (root / "learn" / "lenh" / "muc-luc.md").read_text(encoding="utf-8"))
            self.assertIn("curl", (root / "learn" / "lenh" / "mang.md").read_text(encoding="utf-8"))
            self.assertIn("kubectl", (root / "learn" / "lenh" / "devops.md").read_text(encoding="utf-8"))
            self.assertIn("openssl", (root / "learn" / "lenh" / "bao-mat.md").read_text(encoding="utf-8"))
            self.assertIn("npm", (root / "learn" / "lenh" / "node.md").read_text(encoding="utf-8"))
            linked = link_learned(root)
            dung = linked.read_text(encoding="utf-8")
            self.assertIn("Xem những file đã đổi", dung)
            self.assertIn("learn/lenh/git.md", dung)
            self.assertIn("Dùng kiến thức đã học", dung)
            (root / "learn" / "the").mkdir()
            (root / "learn" / "the" / "git-status.md").write_text(
                "# git-status\n\n## Cách làm\n- git status xem những file đã đổi trong kho\n",
                encoding="utf-8",
            )
            used = use_context(root, "xem những file đã đổi rồi ghi commit")
            self.assertIn("git status", used)
            self.assertIn("learn/lenh/git.md", used)
            self.assertIn("the/git-status.md", used)

    def test_begin_hours_rewinds_and_resets_the_ten_hour_budget(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            learn = root / "learn"
            learn.mkdir()
            (learn / "tien-do.json").write_text(
                json.dumps(
                    {
                        "cursor": 9,
                        "active_seconds": 1000,
                        "need_seconds": 1000,
                        "offsets": {"a": -1},
                        "deadline": 1,
                        "started": 1,
                    }
                ),
                encoding="utf-8",
            )
            state = begin_hours(root, 10, clock=lambda: 5_000_000)
            self.assertEqual(state["cursor"], 0)
            self.assertEqual(state["active_seconds"], 0.0)
            self.assertEqual(state["need_seconds"], 36_000)
            self.assertEqual(state["offsets"]["a"], 0)
            self.assertEqual(state["deadline"], 5_000_000 + 36_000)
            self.assertFalse(hours_done(root, 10))

    def test_ingest_all_walks_sources_and_fills_lenh(self) -> None:
        from unittest.mock import patch

        def fetch(_url: str) -> str:
            return "Run `git status` and `git diff` before you commit.\n"

        tiny_open = (("git-huong-dan", "https://example.test/git-doc"),)
        tiny_catalog = [("docker-huong-dan", "https://example.test/docker")]

        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "work"
            with patch("worker.study.OPEN_SOURCES", tiny_open):
                with patch("worker.study.discover_catalog", return_value=tiny_catalog):
                    stats = ingest_all(root, fetch=fetch, refresh=False)
            self.assertGreaterEqual(stats["open_ok"], 1)
            self.assertGreaterEqual(stats["catalog_ok"], 1)
            git_md = (root / "learn" / "lenh" / "git.md").read_text(encoding="utf-8")
            self.assertIn("git status", git_md)
            self.assertTrue((root / "learn" / "dung.md").is_file())

    def test_study_restarts_the_catalog_until_the_budget_is_spent(self) -> None:
        calls = {"n": 0}

        def clock() -> float:
            calls["n"] += 1
            return 2_000_000 + calls["n"] * 10

        def fetch(_url: str) -> str:
            return "Run `git status` before you edit the tracked files in this repository.\n"

        def ask(_prompt: str) -> str:
            return "- git status xem file đã đổi"

        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "work"
            learn = root / "learn"
            learn.mkdir(parents=True)
            (learn / "tien-do.json").write_text(
                json.dumps({"deadline": 1, "started": 1, "active_seconds": 0, "need_seconds": 45, "offsets": {}}),
                encoding="utf-8",
            )
            study_hours(
                root,
                root / "coderd.db",
                ask,
                10,
                fetch=fetch,
                clock=clock,
                catalog=(("git-status", "https://example.test/git-status"),),
            )
            state = json.loads((learn / "tien-do.json").read_text(encoding="utf-8"))
            self.assertGreaterEqual(int(state.get("passes") or 1), 2)
            self.assertGreaterEqual(state["active_seconds"], 45)
            grouped = (learn / "lenh" / "git.md").read_text(encoding="utf-8")
            self.assertIn("git status", grouped)

    def test_text_tool_line_writes_a_file(self) -> None:
        def complete(messages, _tools):
            if any(item.get("role") == "tool" for item in messages):
                return {"content": "đã ghi", "tool_calls": []}
            return {
                "content": 'TOOL {"name":"write_file","arguments":{"path":"a.txt","content":"hi"}}',
                "tool_calls": [],
            }

        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "work"
            events: list[tuple[str, str]] = []
            run_turn(
                Workspace(root),
                "ghi file",
                complete,
                lambda kind, payload: events.append((kind, payload)),
                threading.Event(),
                {},
            )
            self.assertEqual((root / "a.txt").read_text(encoding="utf-8"), "hi")
            self.assertEqual(events[-1], ("done", ""))
            shown = [payload for kind, payload in events if kind == "text"]
            self.assertEqual(shown, ["đã ghi"])

    def test_parse_text_tools_keeps_normal_lines(self) -> None:
        cleaned, calls = parse_text_tools('xin chào\nTOOL {"name":"list_dir","arguments":{"path":"."}}')
        self.assertEqual(cleaned, "xin chào")
        self.assertEqual(calls[0]["function"]["name"], "list_dir")
        plain = normalize_reply({"content": "chỉ nói", "tool_calls": []})
        self.assertEqual(plain["content"], "chỉ nói")
        self.assertEqual(plain["tool_calls"], [])
        echoed = normalize_reply(
            {"content": '{"exit_code": 0, "stdout": "4\\n", "stderr": ""}', "tool_calls": []}
        )
        self.assertEqual(echoed["content"], "4")
        self.assertTrue((ROOT / "learn" / "muc-luc.md").is_file())
        self.assertTrue((ROOT / "learn" / "nguon-api.md").is_file())
        self.assertIn("nguon-api.md", (ROOT / "learn" / "muc-luc.md").read_text(encoding="utf-8"))
        self.assertIn("cong-cu.md", (ROOT / "learn" / "muc-luc.md").read_text(encoding="utf-8"))
        self.assertTrue((ROOT / "learn" / "cong-cu.md").is_file())
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "work"
            workspace = Workspace(root)
            workspace.ensure()
            (root / "learn").mkdir()
            (root / "learn" / "kinh-nghiem.md").write_text("- đã biết phép cộng\n", encoding="utf-8")
            self.assertIn("đã biết phép cộng", system_prompt(workspace))
            (root / "learn" / "lenh").mkdir()
            (root / "learn" / "lenh" / "git.md").write_text(
                "# Git\n\n- `git status` — Xem những file đã đổi\n",
                encoding="utf-8",
            )
            asked = system_prompt(workspace, "xem những file đã đổi")
            self.assertIn("git status", asked)
            self.assertIn("Dùng ngay", asked)
        junk = normalize_reply({"content": '{"truncated": false}', "tool_calls": []})
        self.assertIsNone(junk["content"])


class DeployTests(unittest.TestCase):
    def test_backup_keeps_seven_copies(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            database = root / "coderd.db"
            database.write_text("db", encoding="utf-8")
            git_dir = root / "repo.git"
            git_dir.mkdir()
            (git_dir / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
            dest = root / "backups"
            script = ROOT / "deploy" / "backup.sh"
            for _ in range(8):
                subprocess.run(["bash", str(script), str(database), str(git_dir), str(dest)], check=True)
            copies = [item for item in dest.iterdir() if item.is_dir()]
            self.assertEqual(len(copies), 7)
            newest = max(copies, key=lambda item: item.name)
            self.assertEqual((newest / "coderd.db").read_text(encoding="utf-8"), "db")

    def test_compose_restarts_and_scripts_parse(self) -> None:
        compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
        self.assertGreaterEqual(compose.count("unless-stopped"), 2)
        subprocess.run(["bash", "-n", str(ROOT / "deploy" / "backup.sh")], check=True)
        subprocess.run(["bash", "-n", str(ROOT / "deploy" / "install-vps.sh")], check=True)
        subprocess.run(["bash", "-n", str(ROOT / "deploy" / "install-systemd.sh")], check=True)
        subprocess.run(["bash", "-n", str(ROOT / "deploy" / "install-model.sh")], check=True)
        subprocess.run(["bash", "-n", str(ROOT / "deploy" / "watch-stack.sh")], check=True)
        subprocess.run(["bash", "-n", str(ROOT / "worker" / "install-linux.sh")], check=True)
        hub_unit = (ROOT / "deploy" / "coderd.service").read_text(encoding="utf-8")
        self.assertIn("local-fs.target", hub_unit)
        self.assertNotIn("network-online.target", hub_unit)
        self.assertIn("PYTHONPATH", hub_unit)
        watch = (ROOT / "deploy" / "coderd-watch.timer").read_text(encoding="utf-8")
        self.assertIn("OnUnitActiveSec=2min", watch)
        self.assertIn("coderd-watch.service", watch)
        self.assertIn("coderd.service", (ROOT / "deploy" / "watch-stack.sh").read_text(encoding="utf-8"))
        vps = (ROOT / "deploy" / "install-vps.sh").read_text(encoding="utf-8")
        self.assertIn("install-systemd.sh", vps)
        self.assertIn("CODERD_DOCKER", vps)

    def test_systemd_install_serves_health_and_session(self) -> None:
        import urllib.error

        with TemporaryDirectory() as tmp:
            prefix = Path(tmp) / "coderd"
            env = os.environ.copy()
            env["CODERD_PREFIX"] = str(prefix)
            env["APP_HOST"] = "127.0.0.1"
            env["APP_PORT"] = "8765"
            env["CODERD_START"] = "0"
            env["CODERD_SKIP_SYSTEMD"] = "1"
            subprocess.run(["bash", str(ROOT / "deploy" / "install-systemd.sh")], cwd=ROOT, env=env, check=True)
            env_file = prefix / "coderd.env"
            self.assertEqual(env_file.stat().st_mode & 0o777, 0o600)
            values = dict(line.split("=", 1) for line in env_file.read_text(encoding="utf-8").splitlines() if "=" in line)
            self.assertGreater(len(values["AUTH_TOKEN"]), 8)
            self.assertGreater(len(values["WORKER_TOKEN"]), 8)
            self.assertEqual(values.get("CODERD_LOCAL"), "1")
            self.assertTrue((prefix / "worker").is_dir())
            self.assertTrue((prefix / "worker.env").is_file())
            self.assertEqual((prefix / "worker.env").stat().st_mode & 0o777, 0o600)
            unit = (prefix / "coderd.service").read_text(encoding="utf-8")
            self.assertIn("Restart=always", unit)
            self.assertIn("python -m app", unit)
            self.assertIn("PYTHONPATH", unit)
            self.assertIn("local-fs.target", unit)
            self.assertNotIn("8088", unit)
            proc_env = os.environ.copy()
            proc_env.update(values)
            proc = subprocess.Popen(
                [str(prefix / ".venv" / "bin" / "python"), "-m", "app"],
                cwd=prefix,
                env=proc_env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            try:
                base = "http://127.0.0.1:8765"
                for _ in range(50):
                    try:
                        with urllib.request.urlopen(base + "/health", timeout=0.5) as response:
                            if response.status == 200:
                                break
                    except Exception:
                        time.sleep(0.1)
                else:
                    self.fail("bản cài không lên")
                opener = urllib.request.Request(
                    base + "/v1/sessions",
                    method="POST",
                    headers={"Authorization": "Bearer " + values["AUTH_TOKEN"]},
                )
                with urllib.request.urlopen(opener, timeout=5) as response:
                    body = json.loads(response.read().decode("utf-8"))
                self.assertTrue(body["id"])
                denied = urllib.request.Request(base + "/v1/sessions", method="POST")
                with self.assertRaises(urllib.error.HTTPError) as caught:
                    urllib.request.urlopen(denied, timeout=5)
                self.assertEqual(caught.exception.code, 401)
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()

    def test_linux_install_writes_user_service(self) -> None:
        with TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            prefix = Path(tmp) / "prefix"
            env = os.environ.copy()
            env["HOME"] = str(home)
            env["CODERD_PREFIX"] = str(prefix)
            env["CODERD_SKIP_PIP"] = "1"
            env["CODERD_INSTALL_ENABLE"] = "0"
            subprocess.run(["bash", str(ROOT / "worker" / "install-linux.sh")], cwd=ROOT, env=env, check=True)
            unit = (home / ".config" / "systemd" / "user" / "coderd-worker.service").read_text(encoding="utf-8")
            self.assertIn("Restart=on-failure", unit)
            self.assertIn(str(prefix), unit)
            mode = (home / ".config" / "coderd" / "worker.env").stat().st_mode & 0o777
            self.assertEqual(mode, 0o600)


class EndToEndTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.port = 8877
        self.base = f"http://127.0.0.1:{self.port}"
        self.env = os.environ.copy()
        self.env["CODERD_DB"] = str(self.root / "coderd.db")
        self.env["GIT_BARE"] = str(self.root / "bare.git")
        self.env["AUTH_TOKEN"] = "user-token"
        self.env["WORKER_TOKEN"] = "worker-token"
        self.server = self.spawn_server()
        self.worker_log = None
        self.wait_health()

    def tearDown(self) -> None:
        self.stop(self.server)
        if self.worker_log is not None:
            self.worker_log.close()
        self.tmp.cleanup()

    def spawn_server(self) -> subprocess.Popen:
        return subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(self.port)],
            cwd=ROOT,
            env=self.env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    def stop(self, proc: subprocess.Popen | None) -> None:
        if proc is None or proc.poll() is not None:
            return
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()

    def wait_health(self) -> None:
        for _ in range(50):
            try:
                with urllib.request.urlopen(self.base + "/health", timeout=0.5) as response:
                    if response.status == 200:
                        return
            except Exception:
                time.sleep(0.1)
        raise AssertionError("server không lên")

    def request(self, method: str, path: str, payload: dict | None = None, token: str = "user-token") -> dict:
        data = None if payload is None else json.dumps(payload).encode()
        headers = {"Authorization": f"Bearer {token}"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        with urllib.request.urlopen(req, timeout=5) as response:
            body = response.read()
        return json.loads(body) if body else {}

    def spawn_worker(self) -> subprocess.Popen:
        env = self.env.copy()
        env["CODERD_URL"] = self.base
        env["CODERD_SCRIPTED"] = "1"
        env["CODERD_HOSTNAME"] = "pc-test"
        env["WORKSPACE_ROOT"] = str(self.root / "workspace")
        env["PYTHONUNBUFFERED"] = "1"
        self.worker_log = open(self.root / "worker.err", "w", encoding="utf-8")
        return subprocess.Popen(
            [sys.executable, "-m", "worker.connect"],
            cwd=ROOT,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=self.worker_log,
        )

    def wait_until(self, predicate, timeout: float = 20):
        started = time.monotonic()
        last = None
        while time.monotonic() - started < timeout:
            last = predicate()
            if last:
                return last
            time.sleep(0.2)
        log = ""
        err = self.root / "worker.err"
        if err.exists():
            log = err.read_text(encoding="utf-8")[-2000:]
        raise AssertionError(f"{last}\n{log}")

    def test_worker_runs_hello_and_mirrors_git(self) -> None:
        worker = self.spawn_worker()
        try:
            self.wait_until(lambda: self.online())
            session = self.request("POST", "/v1/sessions")
            self.request(
                "POST",
                f"/v1/sessions/{session['id']}/messages",
                {"text": "tạo hello.py in 2+2 rồi chạy"},
            )

            def finished():
                messages = self.request("GET", f"/v1/sessions/{session['id']}/messages")
                if messages and messages[0]["state"] == "done":
                    return messages[0]
                return None

            message = self.wait_until(finished)
            tools = [json.loads(event["payload"]) for event in message["events"] if event["kind"] == "tool"]
            runs = [item for item in tools if item["name"] == "run_cmd"]
            self.assertEqual(runs[0]["result"]["stdout"].strip(), "4")
            shown = subprocess.check_output(
                ["git", "--git-dir", self.env["GIT_BARE"], "show", "main:hello.py"],
                text=True,
            )
            self.assertIn("print(2 + 2)", shown)
            self.stop(self.server)
            self.server = None
            time.sleep(0.5)
            self.server = self.spawn_server()
            self.wait_health()
            workers = self.wait_until(lambda: self.online())
            self.assertEqual(len(workers), 1)
            self.assertEqual(workers[0]["hostname"], "pc-test")
            kept = self.request("GET", f"/v1/sessions/{session['id']}/messages")
            self.assertEqual(kept[0]["state"], "done")
        finally:
            self.stop(worker)

    def online(self):
        workers = self.request("GET", "/v1/workers")
        if workers and workers[0]["status"] == "online":
            return workers
        return None

    def test_missing_model_returns_an_error(self) -> None:
        env = self.env.copy()
        env.pop("CODERD_SCRIPTED", None)
        env.pop("MODEL_BASE_URL", None)
        env["CODERD_URL"] = self.base
        env["CODERD_HOSTNAME"] = "pc-test"
        env["WORKSPACE_ROOT"] = str(self.root / "workspace")
        env["PYTHONUNBUFFERED"] = "1"
        self.worker_log = open(self.root / "worker.err", "w", encoding="utf-8")
        worker = subprocess.Popen(
            [sys.executable, "-m", "worker.connect"],
            cwd=ROOT,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=self.worker_log,
        )
        try:
            self.wait_until(lambda: self.online())
            session = self.request("POST", "/v1/sessions")
            self.request("POST", f"/v1/sessions/{session['id']}/messages", {"text": "xin chào"})

            def failed():
                messages = self.request("GET", f"/v1/sessions/{session['id']}/messages")
                if messages and messages[0]["state"] == "error":
                    return messages[0]
                return None

            message = self.wait_until(failed, timeout=10)
            errors = [event["payload"] for event in message["events"] if event["kind"] == "error"]
            self.assertTrue(any("MODEL_BASE_URL" in item for item in errors))
        finally:
            self.stop(worker)

    def test_cancel_sleep_from_the_page_api(self) -> None:
        worker = self.spawn_worker()
        try:
            self.wait_until(lambda: self.online())
            session = self.request("POST", "/v1/sessions")
            message = self.request("POST", f"/v1/sessions/{session['id']}/messages", {"text": "sleep"})
            started = time.monotonic()

            def running():
                current = self.request("GET", f"/v1/sessions/{session['id']}/messages")[0]
                return current if current["state"] == "running" else None

            self.wait_until(running, timeout=10)
            self.request("POST", f"/v1/messages/{message['id']}/cancel")

            def stopped():
                current = self.request("GET", f"/v1/sessions/{session['id']}/messages")[0]
                return current if current["state"] == "cancelled" else None

            self.wait_until(stopped, timeout=10)
            self.assertLess(time.monotonic() - started, 10)
        finally:
            self.stop(worker)


if __name__ == "__main__":
    unittest.main()
