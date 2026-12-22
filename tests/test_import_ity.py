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


if __name__ == "__main__":
    unittest.main()