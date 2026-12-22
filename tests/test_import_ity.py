import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "import_ity_recordings.py"
_spec = importlib.util.spec_from_file_location("import_ity_recordings", SCRIPT)
assert _spec and _spec.loader
_mod = importlib.util.module_from_spec(_spec)
sys.modules["import_ity_recordings"] = _mod
_spec.loader.exec_module(_mod)
load_state = _mod.load_state
parse_accounts_file = _mod.parse_accounts_file
save_state = _mod.save_state
accounts_from_env = _mod.accounts_from_env
EmptyRecording = _mod.EmptyRecording
download_audio = _mod.download_audio
sort_download_jobs = _mod.sort_download_jobs


class ImportItyHelpers(unittest.TestCase):
    def test_parse_accounts_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "acc.txt"
            path.write_text("# comment\nc89394:secret1\n", encoding="utf-8")
            pairs = parse_accounts_file(path)
            self.assertEqual(pairs, [("c89394", "secret1")])

    def test_state_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            save_state(path, {"a", "b"})
            loaded = load_state(path)
            self.assertEqual(loaded, {"a", "b"})
            raw = json.loads(path.read_text(encoding="utf-8"))
            self.assertIn("uniqueids", raw)

    def test_accounts_from_env_second_account(self) -> None:
        keys = (
            "ITY_USERNAME",
            "ITY_PASSWORD",
            "ITY_USER",
            "ITY_PASS",
            "ITY_USERNAME_2",
            "ITY_PASSWORD_2",
            "ITY_ACCOUNTS_FILE",
        )
        old = {key: os.environ.get(key) for key in keys}
        try:
            os.environ["ITY_USERNAME"] = "c89394"
            os.environ["ITY_PASSWORD"] = "one"
            os.environ["ITY_USERNAME_2"] = "c90483"
            os.environ["ITY_PASSWORD_2"] = "two"
            os.environ.pop("ITY_ACCOUNTS_FILE", None)
            os.environ.pop("ITY_USER", None)
            os.environ.pop("ITY_PASS", None)
            pairs = accounts_from_env()
            self.assertEqual([item[0] for item in pairs], ["c89394", "c90483"])
        finally:
            for key, value in old.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value

    def test_empty_wav_is_not_retried(self) -> None:
        class FakeResponse:
            status_code = 200
            content = b"RIFF" + b"\x00" * 40

            def raise_for_status(self) -> None:
                return None

        class FakeClient:
            def __init__(self) -> None:
                self.calls = 0

            def get(self, url: str, headers: dict | None = None, timeout: float = 0) -> FakeResponse:
                self.calls += 1
                return FakeResponse()

        client = FakeClient()
        with self.assertRaises(EmptyRecording):
            download_audio(client, "https://recordingfile.ity.vn/records/", retries=4)  # type: ignore[arg-type]
        self.assertEqual(client.calls, 1)

    def test_answered_calls_download_before_empty_ones(self) -> None:
        rows = [
            {"uniqueid": "1", "calldate": "2026-12-22T13:40:00", "status": "NO ANSWER", "billsec": 0},
            {"uniqueid": "2", "calldate": "2026-12-22T13:10:00", "status": "ANSWERED", "billsec": 18},
            {"uniqueid": "3", "calldate": "2026-12-22T13:30:00", "status": "ANSWERED", "billsec": 9},
        ]
        ordered = sort_download_jobs(rows)
        self.assertEqual([row["uniqueid"] for row in ordered], ["3", "2", "1"])


if __name__ == "__main__":
    unittest.main()