"""Tải ghi âm về đĩa PC và bảng chỉ số phân tích."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from control_plane.pc_lab_stats import (
    download_from_hub,
    resolve_hub_token,
    format_bytes,
    ingest_recordings,
    inventory_disk,
    lab_dashboard,
    software_verdict,
)
from control_plane.pc_software import ensure_config


ROOT = Path(__file__).resolve().parents[1]


class _FakeResponse:
    def __init__(self, payload=None, content: bytes = b"", status: int = 200) -> None:
        self._payload = payload or {}
        self.content = content
        self.status_code = status

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self) -> dict:
        return self._payload


class _FakeClient:
    def __init__(self, *args: object, **kwargs: object) -> None:
        pass

    def __enter__(self) -> _FakeClient:
        return self

    def __exit__(self, *args: object) -> bool:
        return False

    def get(self, url: str, params=None, headers=None) -> _FakeResponse:
        if url.rstrip("/").endswith("/recordings"):
            return _FakeResponse(
                {
                    "count": 2,
                    "items": [
                        {
                            "id": "rec1",
                            "originalName": "call-one.wav",
                            "hasAudio": True,
                            "transcript": "NV: xin chào anh",
                            "phone": "0900000001",
                            "sha256": "abc",
                        },
                        {"id": "rec2", "originalName": "missing.wav", "hasAudio": False},
                    ],
                }
            )
        if url.endswith("/audio"):
            return _FakeResponse(content=b"RIFF" + b"\x00" * 240)
        return _FakeResponse({}, status=404)


class PcLabStatsTests(unittest.TestCase):
    def test_dashboard_counts_downloaded_and_analyzed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            incoming = Path(tmp) / "in"
            output = Path(tmp) / "out"
            incoming.mkdir()
            (output / "reports").mkdir(parents=True)
            (incoming / "a.wav").write_bytes(b"x" * 32)
            (incoming / "b.wav").write_bytes(b"y" * 48)
            report = {
                "file": {"originalName": "a.wav", "byteSize": 32, "durationSec": 4.2, "sha256": "aa"},
                "audio": {"snrDb": 11.5, "meanVolumeDb": -16.0, "pitchHz": 180},
                "silence": {"speechRatio": 0.55},
                "conversation": {"agentTurns": 3, "customerTurns": 2, "talkRatioAgent": 0.48},
                "quality": {"score": 82},
                "intel": {
                    "score": 75,
                    "objectionTopics": ["gia"],
                    "amdLabel": "conversation",
                    "sentiment": "positive",
                    "buyingSignals": ["ok"],
                    "unansweredQuestions": 0,
                },
                "status": "ready",
                "aligned": True,
                "hasTranscript": True,
                "discountLeak": False,
                "outcome": "interested",
                "clips": [{"pitchHz": 180, "jitter": 0.01, "shimmer": 0.02}],
                "lessons": [{"kind": "opening", "agentText": "Dạ em chào anh, em bên nước mắm Hải Hòa"}],
                "voiceProfile": {"medianPitchHz": 180, "rejectedClips": 1},
            }
            (output / "reports" / "r1.json").write_text(json.dumps(report), encoding="utf-8")
            (output / "state.json").write_text(json.dumps({"sha256": ["aa"]}), encoding="utf-8")
            dash = lab_dashboard(incoming, output, download={"downloaded": 2, "skipped": 1, "failed": 0, "bytes": 80})
            self.assertEqual(dash["filesOnDisk"], 2)
            self.assertEqual(dash["filesAnalyzed"], 1)
            self.assertEqual(dash["filesPending"], 1)
            self.assertEqual(dash["filesReady"], 1)
            self.assertEqual(dash["filesDownloadedSession"], 2)
            self.assertEqual(dash["lessons"], 1)
            self.assertEqual(dash["clipsKept"], 1)
            self.assertEqual(dash["clipsRejected"], 1)
            self.assertEqual(dash["outcomes"].get("interested"), 1)
            self.assertEqual(dash["objections"].get("gia"), 1)
            self.assertIn("clip NV", dash["recent"][0]["what"])
            self.assertEqual(len(dash.get("diskFiles") or []), 2)
            self.assertTrue((output / "lab-dashboard.json").is_file())
            self.assertIn("GB", format_bytes(3 * 1024**3) or "GB")

    def test_inventory_pending_by_filename(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            incoming = Path(tmp) / "in"
            output = Path(tmp) / "out"
            incoming.mkdir()
            output.mkdir()
            (incoming / "kept.wav").write_bytes(b"1")
            (incoming / "new.wav").write_bytes(b"2")
            reports = [{"file": {"originalName": "kept.wav", "sha256": "k"}}]
            inv = inventory_disk(incoming, output, reports=reports)
            self.assertEqual(inv["filesOnDisk"], 2)
            self.assertEqual(inv["filesPending"], 1)
            self.assertEqual(inv["filesAnalyzedOnDisk"], 1)
            names = {item["name"]: item for item in inv.get("diskFiles") or []}
            self.assertTrue(names["kept.wav"]["analyzed"])
            self.assertTrue(names["new.wav"]["pending"])

    def test_hub_download_writes_wav_and_sidecar(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            seen: list[dict] = []
            with patch("control_plane.pc_lab_stats.httpx.Client", _FakeClient):
                result = download_from_hub(folder, "http://hub.test", progress=seen.append)
            self.assertEqual(result["downloaded"], 1)
            self.assertEqual(result["skipped"], 1)
            self.assertTrue((folder / "rec1.wav").is_file())
            self.assertTrue((folder / "rec1.json").is_file())
            self.assertTrue((folder / "rec1.txt").is_file())
            self.assertGreater(len(seen), 0)

    def test_ingest_skips_remote_when_auto_download_off(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            state = ingest_recordings(folder, {"autoDownload": False})
            self.assertEqual(state["ity"].get("reason"), "autoDownload=false")
            self.assertFalse(state["running"])

    def test_verdict_says_downloaded_and_analyzed(self) -> None:
        empty = software_verdict(lab={"filesOnDisk": 0, "filesAnalyzed": 0, "filesPending": 0}, ity={"configured": False})
        self.assertEqual(empty["state"], "empty")
        self.assertFalse(empty["downloaded"])
        ready = software_verdict(
            lab={"filesOnDisk": 12, "filesAnalyzed": 12, "filesPending": 0, "bytesOnDiskLabel": "8 MB"},
            pc={"ffmpeg": True},
            watching=True,
        )
        self.assertEqual(ready["state"], "ready")
        self.assertTrue(ready["downloaded"])
        self.assertTrue(ready["analyzed"])
        parallel = software_verdict(
            lab={"filesOnDisk": 4, "filesAnalyzed": 1, "filesPending": 3},
            download={"running": True, "source": "hub", "current": "a.wav"},
            busy=True,
        )
        self.assertEqual(parallel["state"], "parallel")
        self.assertIn("song song", parallel["title"])
        blocked = software_verdict(
            lab={"filesOnDisk": 4, "filesAnalyzed": 0, "filesPending": 4},
            pc={"ffmpeg": False},
        )
        self.assertEqual(blocked["state"], "need_ffmpeg")
        self.assertTrue(blocked["downloaded"])
        self.assertFalse(blocked["analyzed"])

    def test_ensure_config_defaults_auto_download(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "pc-call-lab.example.json").write_text(
                (ROOT / "pc-call-lab.example.json").read_text(encoding="utf-8"),
                encoding="utf-8",
            )
            cfg = ensure_config(root)
            self.assertTrue(cfg.get("autoDownload"))
            self.assertEqual(int(cfg.get("downloadIntervalSec") or 0), 8)
            self.assertEqual(str(cfg.get("ityDirection") or ""), "all")

    def test_resolve_hub_token_reads_desk_page(self) -> None:
        class FakeResponse:
            status_code = 200
            text = 'const TOKEN = "page-token-demo";'

        class FakeClient:
            def __init__(self, *args, **kwargs) -> None:
                return None

            def __enter__(self):
                return self

            def __exit__(self, *args) -> None:
                return None

            def get(self, url: str) -> FakeResponse:
                return FakeResponse()

        with patch("control_plane.pc_lab_stats.httpx.Client", FakeClient):
            self.assertEqual(resolve_hub_token("http://hub.test", ""), "page-token-demo")
            self.assertEqual(resolve_hub_token("http://hub.test", "saved"), "saved")


if __name__ == "__main__":
    unittest.main()
