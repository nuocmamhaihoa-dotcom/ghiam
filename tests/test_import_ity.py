import importlib.util
import json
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


if __name__ == "__main__":
    unittest.main()