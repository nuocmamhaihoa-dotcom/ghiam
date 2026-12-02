"""Giữ tốc độ PC: chỉ nhường process của poller, không đụng Chrome của người dùng."""

from __future__ import annotations

import json
import signal
import tempfile
import unittest
from pathlib import Path

from fb_poller.speed import apply_speed, pressure_of, read_worker_cap, worker_cap_for


class SpeedTests(unittest.TestCase):
    def test_pressure_levels(self) -> None:
        self.assertEqual(pressure_of(cores=4, load_1=0.2, ram_ratio=0.8, disk_level="ok"), "calm")
        self.assertEqual(pressure_of(cores=4, load_1=4.0, ram_ratio=0.8, disk_level="ok"), "busy")
        self.assertEqual(pressure_of(cores=4, load_1=0.2, ram_ratio=0.1, disk_level="ok"), "strained")
        self.assertEqual(pressure_of(cores=4, load_1=0.2, ram_ratio=0.8, disk_level="critical"), "strained")
        self.assertEqual(pressure_of(cores=4, load_1=0.2, ram_ratio=0.8, disk_level="low"), "busy")

    def test_worker_cap_shrinks_only_when_the_machine_is_loaded(self) -> None:
        self.assertIsNone(worker_cap_for(cores=8, pressure="calm", ram_ratio=0.8))
        self.assertEqual(worker_cap_for(cores=8, pressure="strained", ram_ratio=0.1), 1)
        self.assertLessEqual(worker_cap_for(cores=8, pressure="busy", ram_ratio=0.5) or 0, 14)

    def test_cap_file_is_narrow_and_symlink_is_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            data = Path(raw)
            (data / "speed-cap.json").write_text(json.dumps({"max_workers": 3}), encoding="utf-8")
            self.assertEqual(read_worker_cap(data), 3)
            (data / "speed-cap.json").write_text(json.dumps({"max_workers": 0}), encoding="utf-8")
            self.assertIsNone(read_worker_cap(data))
            (data / "speed-cap.json").unlink()
            (data / "speed-cap.json").symlink_to(data / "elsewhere.json")
            self.assertIsNone(read_worker_cap(data))

    def test_only_poller_and_its_browser_are_reniced(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            project = Path(raw)
            calls: list[tuple[int, int]] = []

            def record(pid: int, nice: int) -> bool:
                self.assertGreaterEqual(nice, 0)
                calls.append((pid, nice))
                return True

            processes = [
                (10, 1, "/opt/fb-poller/.venv/bin/fb-poller run"),
                (11, 10, "/usr/lib/chromium/chrome --type=renderer"),
                (12, 1, "/usr/bin/google-chrome"),
                (13, 1, "/opt/fb-poller/.venv/bin/fb-poller clean --apply"),
            ]
            result = apply_speed(
                project,
                cores=4,
                load_1=0.1,
                ram_ratio=0.05,
                disk_level="ok",
                processes=processes,
                set_priority=record,
            )
            self.assertEqual(result.pressure, "strained")
            self.assertEqual(result.worker_cap, 1)
            self.assertEqual(sorted(pid for pid, _nice in calls), [10, 11])
            self.assertTrue(all(nice == 10 for _pid, nice in calls))
            self.assertEqual(read_worker_cap(project / "data"), 1)

            calls.clear()
            released = apply_speed(
                project,
                release=True,
                cores=4,
                load_1=9,
                ram_ratio=0.05,
                disk_level="critical",
                processes=processes,
                set_priority=record,
            )
            self.assertEqual(released.pressure, "calm")
            self.assertIsNone(released.worker_cap)
            self.assertIsNone(read_worker_cap(project / "data"))
            self.assertTrue(all(nice == 0 for _pid, nice in calls))
            self.assertIsNone(result.claim_percent)
            self.assertFalse(result.governor_changed)
            self.assertFalse(result.efficiency)

    def test_strained_machine_does_not_freeze_processes(self) -> None:
        self.assertEqual(pressure_of(cores=4, load_1=0.1, ram_ratio=0.9, disk_level="ok", temp_c=90), "strained")
        with tempfile.TemporaryDirectory() as raw:
            project = Path(raw)
            signals: list[tuple[int, int]] = []

            def mark(pid: int, sig: int) -> bool:
                signals.append((pid, sig))
                return True

            processes = [
                (10, 1, "/opt/fb-poller/.venv/bin/fb-poller run"),
                (11, 10, "/usr/lib/chromium/chrome --type=gpu"),
                (15, 10, "/usr/lib/chromium/chrome --type=renderer"),
                (16, 10, "/usr/sbin/nginx"),
            ]
            result = apply_speed(
                project,
                cores=4,
                load_1=0.1,
                ram_ratio=0.1,
                disk_level="ok",
                temp_c=90,
                processes=processes,
                set_priority=lambda _pid, _nice: True,
                signal_process=mark,
                other_power_tool="tlp",
                efficiency=True,
            )
            self.assertEqual(result.pressure, "strained")
            self.assertEqual(result.paused, 0)
            self.assertEqual(signals, [])
            self.assertEqual(result.other_power_tool, "tlp")
            self.assertFalse(result.governor_changed)
            self.assertFalse(result.efficiency)
            self.assertIsNone(result.claim_percent)
            log = (project / "data" / "speed-log.jsonl").read_text(encoding="utf-8")
            self.assertIn("strained", log)

            (project / "data" / "speed-paused.json").write_text("[15]", encoding="utf-8")
            apply_speed(
                project,
                release=True,
                cores=4,
                load_1=0.1,
                ram_ratio=0.9,
                disk_level="ok",
                processes=processes,
                set_priority=lambda _pid, _nice: True,
                signal_process=mark,
            )
            self.assertEqual(signals, [(15, signal.SIGCONT)])

    def test_exclude_file_and_our_autostart_only(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            project = Path(raw)
            data = project / "data"
            data.mkdir()
            (data / "speed-exclude.txt").write_text("chrome\n/etc/passwd\n", encoding="utf-8")
            home = project / "home"
            autostart = home / ".config" / "autostart"
            autostart.mkdir(parents=True)
            (autostart / "poller.desktop").write_text("[Desktop Entry]\nExec=fb-poller run\n", encoding="utf-8")
            (autostart / "editor.desktop").write_text("[Desktop Entry]\nExec=gedit\n", encoding="utf-8")
            calls: list[int] = []
            apply_speed(
                project,
                cores=2,
                load_1=0.1,
                ram_ratio=0.05,
                disk_level="ok",
                processes=[
                    (10, 1, "/opt/fb-poller/.venv/bin/fb-poller run"),
                    (11, 10, "/usr/lib/chromium/chrome"),
                ],
                set_priority=lambda pid, _nice: calls.append(pid) or True,
                home=home,
            )
            self.assertEqual(calls, [10])
            self.assertTrue((autostart / "poller.desktop.held").is_file())
            self.assertTrue((autostart / "editor.desktop").is_file())
            apply_speed(
                project,
                release=True,
                cores=2,
                load_1=0.1,
                ram_ratio=0.9,
                disk_level="ok",
                processes=[(10, 1, "/opt/fb-poller/.venv/bin/fb-poller run")],
                set_priority=lambda _pid, _nice: True,
                home=home,
            )
            self.assertTrue((autostart / "poller.desktop").is_file())
            self.assertFalse((autostart / "poller.desktop.held").exists())


if __name__ == "__main__":
    unittest.main()
