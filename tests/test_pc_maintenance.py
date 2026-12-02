"""Vacuum, cache gói, journal và mục tự chạy: chỉ thu hẹp, không thêm chỗ xoá."""

from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fb_poller.cleaner import run_clean
from fb_poller.pc_maintenance import (
    _is_poller_text,
    apply_system,
    inspect_system,
    journal_bytes,
    list_apt_debs,
    list_startup,
    load_rule_file,
    parse_crontab,
    read_user_crontab,
    redact_command,
    vacuum_databases,
    vacuum_journal,
)

NOW = datetime(2026, 6, 1, tzinfo=timezone.utc)


def _sqlite(path: Path, *, rows: int, drop: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    connection.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, blob TEXT)")
    connection.executemany("INSERT INTO t (blob) VALUES (?)", [("x" * 4000,)] * rows)
    connection.commit()
    connection.execute("DELETE FROM t WHERE id <= ?", (drop,))
    connection.commit()
    connection.close()


class MaintenanceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_rule_file_cannot_widen_scope(self) -> None:
        rules_path = self.root / "rules.json"
        rules_path.write_text(
            json.dumps(
                {
                    "roots": ["/etc"],
                    "include": ["/etc"],
                    "commands": ["rm -rf /"],
                    "disable": ["thumbnails", "nope"],
                    "min_age_hours": {"temp": 1, "logs": 24 * 14},
                    "exclude": ["keep.tmp"],
                    "retention_days": 1,
                }
            ),
            encoding="utf-8",
        )
        rules = load_rule_file(rules_path)
        self.assertEqual(rules.disabled, frozenset({"thumbnails"}))
        self.assertEqual(rules.min_age_hours["temp"], 24)
        self.assertEqual(rules.min_age_hours["logs"], 24 * 14)
        self.assertTrue(any("Từ chối" in note for note in rules.warnings))
        self.assertEqual(rules.retention_days, 3)
        self.assertTrue(any("retention_days" in note for note in rules.warnings))
        home = self.root / "home"
        project = self.root / "proj"
        temp = self.root / "temp"
        thumb = home / ".cache" / "thumbnails" / "thumb.png"
        thumb.parent.mkdir(parents=True)
        thumb.write_bytes(b"thumb")
        old = (NOW - timedelta(days=3)).timestamp()
        os_utime(thumb, old)
        (temp).mkdir()
        report = run_clean(
            home=home,
            project_root=project,
            temp_dir=temp,
            platform="posix",
            include_system_locations=False,
            now=NOW,
            disabled_categories=set(rules.disabled),
            min_age_hours=rules.ages(),
            extra_excludes=rules.excludes,
        )
        planned = {item.path.resolve() for item in report.plan.items}
        self.assertNotIn(thumb.resolve(), planned)
        self.assertTrue(all(not str(path).startswith("/etc") for path in planned))

    def test_vacuum_shrinks_and_skips_unsafe_files(self) -> None:
        data = self.root / "proj" / "data"
        db = data / "app.db"
        _sqlite(db, rows=800, drop=600)
        before = db.stat().st_size
        rows_before = _count(db)
        preview = vacuum_databases(self.root / "proj", apply=False, free_bytes=10**12)
        app = next(row for row in preview if row.path.name == "app.db")
        self.assertEqual(app.status, "preview")
        self.assertGreater(app.bytes_reclaimable, 0)
        self.assertEqual(db.stat().st_size, before)

        done = vacuum_databases(self.root / "proj", apply=True, free_bytes=10**12)
        app = next(row for row in done if row.path.name == "app.db")
        self.assertEqual(app.status, "vacuumed")
        self.assertLess(db.stat().st_size, before)
        self.assertEqual(_count(db), rows_before)

        notes = data / "notes.db"
        payload = b"not-a-database!!"
        notes.write_bytes(payload)
        cookies = data / "cookies.sqlite"
        cookies.write_bytes(b"SQLite format 3\x00" + b"\x00" * 80)
        outside = self.root / "outside.db"
        _sqlite(outside, rows=2, drop=0)
        outside_bytes = outside.read_bytes()
        (data / "link.db").symlink_to(outside)
        checked = vacuum_databases(self.root / "proj", apply=True, free_bytes=10**12)
        by_name = {row.path.name: row for row in checked}
        self.assertEqual(by_name["notes.db"].status, "skipped_invalid")
        self.assertEqual(notes.read_bytes(), payload)
        self.assertEqual(by_name["cookies.sqlite"].status, "skipped_protected")
        self.assertTrue(cookies.read_bytes().startswith(b"SQLite format 3\x00"))
        self.assertNotIn("link.db", by_name)
        self.assertEqual(outside.read_bytes(), outside_bytes)

        holder = sqlite3.connect(db)
        holder.execute("BEGIN EXCLUSIVE")
        locked = vacuum_databases(self.root / "proj", apply=True, free_bytes=10**12)
        app = next(row for row in locked if row.path.name == "app.db")
        holder.close()
        self.assertEqual(app.status, "skipped_locked")

        alive = vacuum_databases(self.root / "proj", apply=True, free_bytes=10**12, poller_alive=True)
        self.assertTrue(alive)
        self.assertTrue(all(row.status == "skipped_locked" for row in alive))
        self.assertTrue(all("poller đang chạy" in row.detail for row in alive))

    def test_apt_debs_only(self) -> None:
        archives = self.root / "var" / "cache" / "apt" / "archives"
        (archives / "partial").mkdir(parents=True)
        (archives / "partial" / "hidden.deb").write_bytes(b"no")
        (archives / "foo_1.0_amd64.deb").write_bytes(b"deb-data")
        (archives / "lock").write_bytes(b"lock")
        outside = self.root / "secret.deb"
        outside.write_bytes(b"secret")
        (archives / "evil.deb").symlink_to(outside)
        debs = list_apt_debs(archives)
        self.assertEqual([item.path.name for item in debs], ["foo_1.0_amd64.deb"])
        self.assertEqual(list_apt_debs(self.root / "cache" / "archives"), [])
        report = inspect_system(
            apt_archives=archives,
            journal_dirs=(self.root / "missing-journal",),
            dnf_cache=self.root / "dnf-empty",
            pacman_cache=self.root / "pacman" / "pkg",
            snap_cache=self.root / "snapd" / "cache",
        )
        applied = apply_system(report, apt_archives=archives, journal=False)
        self.assertEqual(applied.deleted_debs, 1)
        self.assertFalse((archives / "foo_1.0_amd64.deb").exists())
        self.assertTrue((archives / "partial" / "hidden.deb").exists())
        self.assertTrue((archives / "lock").exists())
        self.assertTrue(outside.exists())
        self.assertEqual(applied.journal_status, "skipped")

    def test_journal_trusts_only_system_binary(self) -> None:
        called = {"n": 0}

        seen: list[list[str]] = []

        def runner(argv: list[str]) -> tuple[int, str]:
            called["n"] += 1
            seen.append(list(argv))
            if called["n"] == 1:
                self.assertEqual(argv, ["/usr/bin/journalctl", "--vacuum-size=200M"])
            return 0, "Vacuuming done"

        def runner_seen(box: dict[str, int]) -> list[str]:
            del box
            return seen[-1]

        status, _detail = vacuum_journal(binary=Path("/tmp/journalctl"), runner=runner)
        self.assertEqual(status, "refused")
        self.assertEqual(called["n"], 0)
        status, _detail = vacuum_journal(
            binary=Path("/usr/bin/journalctl"),
            limit_bytes=1024,
            runner=runner,
        )
        self.assertEqual(status, "refused")
        self.assertEqual(called["n"], 0)
        status, detail = vacuum_journal(binary=Path("/usr/bin/journalctl"), runner=runner)
        self.assertEqual(status, "vacuumed")
        status, _detail = vacuum_journal(binary=Path("/usr/bin/journalctl"), runner=runner, user=True)
        self.assertEqual(status, "vacuumed")
        self.assertEqual(called["n"], 2)
        self.assertIn("--user", runner_seen(called))
        self.assertIn("Vacuuming", detail)

        journal = self.root / "log" / "journal"
        journal.mkdir(parents=True)
        (journal / "system.journal").write_bytes(b"abc")
        secret = self.root / "secret"
        secret.write_bytes(b"nope")
        (journal / "escape").symlink_to(secret)
        total, _note = journal_bytes([journal])
        self.assertEqual(total, 3)
        ignored, note = journal_bytes([self.root / "log"])
        self.assertEqual(ignored, 0)
        self.assertIn("không phải thư mục journal", note)

    def test_startup_is_read_only(self) -> None:
        home = self.root / "home"
        autostart = home / ".config" / "autostart"
        autostart.mkdir(parents=True)
        poller = autostart / "poller.desktop"
        poller.write_text("[Desktop Entry]\nName=Poller\nExec=fb-poller run\n", encoding="utf-8")
        other = autostart / "editor.desktop"
        other.write_text(
            "[Desktop Entry]\nName=Editor\nExec=gedit\nHidden=true\n",
            encoding="utf-8",
        )
        before = poller.read_bytes()
        rows = list_startup(home, platform="posix", include_system=False)
        kept = [row for row in rows if row.keeps_poller]
        self.assertEqual(len(kept), 1)
        self.assertTrue(kept[0].enabled)
        self.assertEqual(kept[0].command, "fb-poller run")
        hidden = next(row for row in rows if row.name == "Editor")
        self.assertFalse(hidden.enabled)
        self.assertFalse(hidden.keeps_poller)
        self.assertEqual(poller.read_bytes(), before)

        unit_dir = home / ".config" / "systemd" / "user"
        unit_dir.mkdir(parents=True)
        unit = unit_dir / "fb-poller.service"
        unit.write_text(
            "[Service]\nExecStart=/usr/bin/fb-poller run\nEnvironment=TOKEN=secret\n",
            encoding="utf-8",
        )
        wants = unit_dir / "default.target.wants"
        wants.mkdir()
        (wants / "fb-poller.service").symlink_to(unit)
        rows = list_startup(home, platform="posix", include_system=False)
        systemd = next(row for row in rows if row.source == "systemd-user")
        self.assertIn("/usr/bin/fb-poller run", systemd.command)
        self.assertNotIn("TOKEN", systemd.command)
        self.assertTrue(systemd.keeps_poller)
        self.assertEqual(unit.read_text(encoding="utf-8").count("TOKEN"), 1)

        startup = home / "AppData" / "Roaming" / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
        startup.mkdir(parents=True)
        (startup / "fb-poller.lnk").write_bytes(b"x")
        windows = list_startup(home, platform="nt", include_system=False)
        self.assertTrue(any(row.keeps_poller and row.source == "startup-folder" for row in windows))

        xdg = self.root / "xdg"
        xdg.mkdir()
        (xdg / "poller.desktop").write_text("[Desktop Entry]\nName=System\nExec=fb-poller run\n", encoding="utf-8")
        (xdg / "link.desktop").symlink_to(xdg / "poller.desktop")
        listed = list_startup(home, platform="posix", include_system=True, system_autostart=xdg)
        system_rows = [row for row in listed if row.source == "xdg-system"]
        self.assertEqual(len(system_rows), 1)
        self.assertTrue(system_rows[0].keeps_poller)
        jobs = parse_crontab("# note\n0 * * * * fb-poller clean --when-low --apply --yes\n@daily echo hi\nFOO=1\n")
        self.assertEqual(len(jobs), 2)
        self.assertTrue(jobs[0].keeps_poller)
        self.assertFalse(jobs[1].keeps_poller)
        self.assertEqual(read_user_crontab(binary=Path("/tmp/crontab"), runner=lambda _argv: (0, "no")), "")

    def test_package_payloads_stay_inside_their_cache(self) -> None:
        dnf = self.root / "dnf" / "repo" / "packages"
        dnf.mkdir(parents=True)
        (dnf / "demo-1.rpm").write_bytes(b"rpm")
        (dnf.parent / "repodata.solv").write_bytes(b"meta")
        (self.root / "dnf" / "partial.rpm").write_bytes(b"no")
        pacman = self.root / "pacman" / "pkg"
        pacman.mkdir(parents=True)
        (pacman / "demo-1-1-x86_64.pkg.tar.zst").write_bytes(b"pkg")
        (pacman / "lock").write_bytes(b"lock")
        snap = self.root / "snapd" / "cache"
        snap.mkdir(parents=True)
        (snap / "abc123.snap").write_bytes(b"snap")
        (snap / "lock").write_bytes(b"lock")
        report = inspect_system(
            apt_archives=self.root / "no-apt",
            journal_dirs=(self.root / "missing-journal",),
            dnf_cache=self.root / "dnf",
            pacman_cache=pacman,
            snap_cache=snap,
        )
        applied = apply_system(report, apt_archives=self.root / "no-apt", journal=False)
        self.assertFalse((dnf / "demo-1.rpm").exists())
        self.assertTrue((dnf.parent / "repodata.solv").exists())
        self.assertTrue((self.root / "dnf" / "partial.rpm").exists())
        self.assertFalse((pacman / "demo-1-1-x86_64.pkg.tar.zst").exists())
        self.assertTrue((pacman / "lock").exists())
        self.assertFalse((snap / "abc123.snap").exists())
        self.assertTrue((snap / "lock").exists())
        self.assertEqual(applied.deleted_rpms, 1)
        self.assertEqual(applied.deleted_pacman, 1)
        self.assertEqual(applied.deleted_snaps, 1)

    def test_vacuum_splits_poller_and_hub(self) -> None:
        data = self.root / "proj" / "data"
        control = self.root / "proj" / "control_data"
        _sqlite(data / "app.db", rows=4, drop=0)
        _sqlite(control / "server.db", rows=4, drop=0)
        poller = vacuum_databases(self.root / "proj", apply=False, free_bytes=10**12, poller_alive=True, hub_alive=False)
        by_name = {row.path.name: row for row in poller}
        self.assertEqual(by_name["app.db"].status, "skipped_locked")
        self.assertNotEqual(by_name["server.db"].status, "skipped_locked")
        hub = vacuum_databases(self.root / "proj", apply=False, free_bytes=10**12, poller_alive=False, hub_alive=True)
        by_name = {row.path.name: row for row in hub}
        self.assertEqual(by_name["server.db"].status, "skipped_locked")
        self.assertIn("hub đang chạy", by_name["server.db"].detail)
        self.assertNotEqual(by_name["app.db"].status, "skipped_locked")

    def test_execstart_continuation_and_kde_flag(self) -> None:
        home = self.root / "kde-home"
        unit_dir = home / ".config" / "systemd" / "user"
        unit_dir.mkdir(parents=True)
        unit = unit_dir / "fb-poller.service"
        unit.write_text("[Service]\nExecStart=/usr/bin/fb-poller \\\n    run --token secret\n", encoding="utf-8")
        wants = unit_dir / "default.target.wants"
        wants.mkdir()
        (wants / "fb-poller.service").symlink_to(unit)
        rows = list_startup(home, platform="posix")
        systemd = next(row for row in rows if row.source == "systemd-user")
        self.assertIn("run", systemd.command)
        self.assertNotIn("\\", systemd.command)
        autostart = home / ".config" / "autostart"
        autostart.mkdir()
        (autostart / "kde.desktop").write_text(
            "[Desktop Entry]\nName=Kde\nExec=gedit\nX-KDE-autostart-enabled=false\n",
            encoding="utf-8",
        )
        rows = list_startup(home, platform="posix")
        kde = next(row for row in rows if row.name == "Kde")
        self.assertFalse(kde.enabled)

    def test_clean_command_is_not_a_running_poller(self) -> None:
        self.assertFalse(_is_poller_text("/opt/fb-poller/.venv/bin/fb-poller clean --vacuum"))
        self.assertTrue(_is_poller_text("/opt/fb-poller/.venv/bin/fb-poller run"))
        self.assertTrue(_is_poller_text("fbpolleragent.exe"))
        self.assertFalse(_is_poller_text("/opt/fb-poller/.venv/bin/python -m control_plane"))
        self.assertEqual(redact_command("fb-poller run --token s3cret"), "fb-poller run --token ***")

    def test_retention_upper_bound(self) -> None:
        path = self.root / "rules.json"
        path.write_text(json.dumps({"retention_days": 10**18}), encoding="utf-8")
        rules = load_rule_file(path)
        self.assertEqual(rules.retention_days, 3650)
        self.assertTrue(any("3650" in note for note in rules.warnings))


def os_utime(path: Path, stamp: float) -> None:
    os.utime(path, (stamp, stamp))


def _count(path: Path) -> int:
    connection = sqlite3.connect(path)
    try:
        row = connection.execute("SELECT COUNT(*) FROM t").fetchone()
    finally:
        connection.close()
    assert row is not None
    return int(row[0])


if __name__ == "__main__":
    unittest.main()
