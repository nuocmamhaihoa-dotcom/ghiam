"""Dọn rác PC: chỉ file tạm/cache/log, không đụng bí mật hay mã nguồn."""

from __future__ import annotations

import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fb_poller.cleaner import (
    CLEAN_ROOT_NAMES,
    Action,
    CleanPlan,
    DiskStatus,
    JunkFile,
    JunkTarget,
    apply_plan,
    build_plan,
    default_targets,
    disk_level,
    format_bytes,
    reclaimable,
    report_dict,
    root_is_safe,
    run_clean,
    stability_advice,
    trim_tail,
)

GIB = 1024 ** 3
NOW = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)


def _write(path: Path, when: datetime, data: bytes = b"junk-data") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    stamp = when.timestamp()
    os.utime(path, (stamp, stamp))


def _paths(plan: CleanPlan) -> set[Path]:
    return {item.path.resolve() for item in plan.items}


def _action(plan: CleanPlan, path: Path) -> Action | None:
    resolved = path.resolve()
    for item in plan.items:
        if item.path.resolve() == resolved:
            return item.action
    return None


class CleanerSafetyTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.sandbox = Path(self._tmp.name)
        self.now = NOW
        self.old = NOW - timedelta(days=3)
        self.fresh = NOW - timedelta(minutes=10)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_disk_level_thresholds(self) -> None:
        self.assertEqual(disk_level(0, 0), "ok")
        self.assertEqual(disk_level(4 * GIB, 100 * GIB), "critical")
        self.assertEqual(disk_level(4 * GIB, 10 * GIB), "critical")
        self.assertEqual(disk_level(6 * GIB, 100 * GIB), "critical")
        self.assertEqual(disk_level(10 * GIB, 100 * GIB), "low")
        self.assertEqual(disk_level(18 * GIB, 40 * GIB), "low")
        self.assertEqual(disk_level(50 * GIB, 200 * GIB), "ok")

    def test_advice_follows_disk_pressure(self) -> None:
        ok = DiskStatus(path=Path("/data"), total=200 * GIB, free=80 * GIB)
        self.assertIn("trạng thái ổn", stability_advice(ok, 0))
        self.assertIn("1 GB", stability_advice(ok, 2 * GIB))
        self.assertIn("ít rác", stability_advice(ok, 100))
        low = DiskStatus(path=Path("/data"), total=100 * GIB, free=10 * GIB)
        self.assertIn("ít chỗ trống", stability_advice(low, 0))
        critical = DiskStatus(path=Path("/data"), total=100 * GIB, free=4 * GIB)
        self.assertIn("gần đầy", stability_advice(critical, 0))

    def test_format_bytes(self) -> None:
        self.assertEqual(format_bytes(0), "0 B")
        self.assertEqual(format_bytes(1023), "1023 B")
        self.assertEqual(format_bytes(1024), "1.0 KB")
        self.assertEqual(format_bytes(1024 ** 2), "1.0 MB")
        self.assertEqual(format_bytes(1024 ** 3), "1.0 GB")
        self.assertEqual(format_bytes(-5), "0 B")

    def test_root_allowlist(self) -> None:
        temp = self.sandbox / "temp"
        temp.mkdir()
        self.assertTrue(root_is_safe(temp))
        self.assertFalse(root_is_safe(temp, home=temp))
        self.assertFalse(root_is_safe(Path("/")))
        self.assertFalse(root_is_safe(Path("/home")))
        self.assertFalse(root_is_safe(Path("/cache")))
        self.assertTrue(root_is_safe(Path("/tmp")))
        self.assertTrue(root_is_safe(Path("/var/tmp")))
        self.assertFalse(root_is_safe(self.sandbox / "not-trash" / "files"))
        self.assertTrue(root_is_safe(self.sandbox / "Trash" / "files"))
        self.assertTrue(root_is_safe(self.sandbox / "Crashpad" / "reports"))
        self.assertFalse(root_is_safe(self.sandbox / "other" / "reports"))
        self.assertFalse(root_is_safe(self.sandbox / "Windows" / "Temp"))
        self.assertFalse(root_is_safe(self.sandbox / "AppData" / "System32" / "Temp"))
        self.assertFalse(root_is_safe(self.sandbox / "User Data"))
        wer = (
            self.sandbox
            / "Users"
            / "a"
            / "AppData"
            / "Local"
            / "Microsoft"
            / "Windows"
            / "WER"
            / "ReportArchive"
        )
        self.assertTrue(root_is_safe(wer))

        project = self.sandbox / "proj"
        (project / "logs").mkdir(parents=True)
        (project / "data").mkdir()
        (project / "fb_poller").mkdir()
        self.assertTrue(root_is_safe(project / "logs", project_root=project))
        self.assertFalse(root_is_safe(project / "data", project_root=project))
        self.assertFalse(root_is_safe(project / "fb_poller", project_root=project))
        self.assertFalse(root_is_safe(project, project_root=project))

    def test_filesystem_root_is_not_walked(self) -> None:
        plan = build_plan(
            [JunkTarget(id="bad", title="bad", root=Path("/"), min_age=timedelta(hours=1), mode="delete")],
            now=self.now,
        )
        self.assertEqual(plan.items, [])
        self.assertTrue(plan.warnings)

    def test_temp_skips_secrets_symlinks_and_fresh_files(self) -> None:
        temp = self.sandbox / "temp"
        temp.mkdir()
        outside = self.sandbox / "secret.txt"
        outside.write_bytes(b"keep-me")
        (temp / "escape").symlink_to(outside)
        outside_dir = self.sandbox / "outside-dir"
        outside_dir.mkdir()
        (outside_dir / "hidden.txt").write_bytes(b"hidden")
        (temp / "dirlink").symlink_to(outside_dir, target_is_directory=True)
        _write(temp / "old.tmp", self.old, b"1234")
        _write(temp / "fresh.tmp", self.fresh, b"new")
        _write(temp / "olddir" / "a.tmp", self.old, b"abcd")
        _write(temp / "data" / "posts.txt", self.old, b"http://secret")
        _write(temp / ".env", self.old, b"TOKEN=x")
        _write(temp / "notes.db", self.old, b"db")
        _write(temp / "app.lock", self.old, b"lock")
        os.mkfifo(temp / "pipe")
        _write(temp / "Cookies", self.old, b"cookie")

        target = JunkTarget(
            id="user-temp",
            title="File tạm",
            root=temp,
            min_age=timedelta(hours=24),
            mode="delete",
        )
        plan = build_plan([target], now=self.now)
        self.assertEqual(
            _paths(plan),
            {(temp / "old.tmp").resolve(), (temp / "olddir" / "a.tmp").resolve()},
        )
        result = apply_plan(plan)
        self.assertEqual(result.deleted_files, 2)
        self.assertGreater(result.bytes_freed, 0)
        self.assertFalse((temp / "old.tmp").exists())
        self.assertFalse((temp / "olddir").exists())
        self.assertTrue(temp.exists())
        self.assertEqual(outside.read_bytes(), b"keep-me")
        self.assertEqual((outside_dir / "hidden.txt").read_bytes(), b"hidden")
        self.assertTrue((temp / "escape").is_symlink())
        self.assertTrue((temp / "data" / "posts.txt").exists())
        self.assertTrue((temp / ".env").exists())
        self.assertTrue((temp / "notes.db").exists())
        self.assertTrue((temp / "app.lock").exists())
        self.assertTrue((temp / "pipe").exists())
        self.assertTrue((temp / "Cookies").exists())
        self.assertTrue((temp / "fresh.tmp").exists())

    def test_apply_refuses_path_outside_root(self) -> None:
        temp = self.sandbox / "temp"
        temp.mkdir()
        outside = self.sandbox / "secret.txt"
        outside.write_bytes(b"keep-me")
        crafted = CleanPlan(
            items=[
                JunkFile(
                    target_id="user-temp",
                    title="File tạm",
                    root=temp,
                    path=outside,
                    size=outside.stat().st_size,
                    action="delete",
                )
            ]
        )
        result = apply_plan(crafted)
        self.assertEqual(outside.read_bytes(), b"keep-me")
        self.assertEqual(result.deleted_files, 0)
        self.assertTrue(result.errors)

    def test_only_owned_skips_other_uid(self) -> None:
        temp = self.sandbox / "temp"
        _write(temp / "old.tmp", self.old)
        common = dict(id="user-temp", title="File tạm", root=temp, min_age=timedelta(hours=1), mode="delete", only_owned=True)
        skipped = build_plan([JunkTarget(**common, owner_uid=2**31 - 1)], now=self.now)
        self.assertEqual(skipped.items, [])
        mine = build_plan([JunkTarget(**common, owner_uid=os.getuid())], now=self.now)
        self.assertEqual(len(mine.items), 1)

    def test_duplicate_paths_counted_once(self) -> None:
        temp = self.sandbox / "temp"
        _write(temp / "old.tmp", self.old)
        target = JunkTarget(id="a", title="File tạm", root=temp, min_age=timedelta(hours=1), mode="delete")
        other = JunkTarget(id="b", title="File tạm", root=temp, min_age=timedelta(hours=1), mode="delete")
        plan = build_plan([target, other], now=self.now)
        self.assertEqual(len(plan.items), 1)
        self.assertEqual(reclaimable(plan.items[0]), len(b"junk-data"))

    def test_live_logs_are_trimmed_not_deleted(self) -> None:
        project = self.sandbox / "proj"
        logs = project / "logs"
        logs.mkdir(parents=True)
        original = b"HEAD\n" + (b"B" * 200)
        (logs / "fb-poller.out").write_bytes(original)
        server = logs / "server.out"
        _write(server, self.now - timedelta(days=30), b"Z" * 300)
        old_log = logs / "old.log"
        _write(old_log, self.now - timedelta(days=30), b"bye")
        _write(logs / "fb-poller.pid", self.now - timedelta(days=30), b"99")
        _write(logs / "accidental.db", self.now - timedelta(days=30), b"db")
        _write(logs / "fresh.log", self.fresh, b"ok")
        _write(logs / "fb-poller.service.log", self.now - timedelta(days=30), b"small")

        home = self.sandbox / "home"
        home.mkdir()
        targets = default_targets(
            home=home,
            project_root=project,
            temp_dir=self.sandbox / "temp",
            platform="posix",
            include_system_locations=False,
            log_trim_bytes=100,
            log_tail_bytes=40,
        )
        plan = build_plan(targets, now=self.now, home=home, project_root=project)
        self.assertEqual(_action(plan, logs / "fb-poller.out"), "trim")
        self.assertEqual(_action(plan, server), "trim")
        self.assertEqual(_action(plan, old_log), "delete")
        self.assertIsNone(_action(plan, logs / "fb-poller.pid"))
        self.assertIsNone(_action(plan, logs / "accidental.db"))
        self.assertIsNone(_action(plan, logs / "fresh.log"))
        self.assertIsNone(_action(plan, logs / "fb-poller.service.log"))

        apply_plan(plan)
        trimmed = (logs / "fb-poller.out").read_bytes()
        self.assertTrue(original.endswith(trimmed))
        self.assertLess(len(trimmed), len(original))
        self.assertLessEqual(len(trimmed), 40)
        self.assertGreater(len(trimmed), 0)
        self.assertTrue(server.exists())
        self.assertLess(server.stat().st_size, 300)
        self.assertFalse(old_log.exists())
        self.assertEqual((logs / "fb-poller.pid").read_bytes(), b"99")
        self.assertTrue((logs / "accidental.db").exists())
        self.assertEqual((logs / "fresh.log").read_bytes(), b"ok")

    def test_trim_tail_keeps_suffix(self) -> None:
        path = self.sandbox / "logs" / "fb-poller.out"
        path.parent.mkdir()
        original = b"HEAD\n" + (b"B" * 80)
        path.write_bytes(original)
        freed = trim_tail(path, 30)
        trimmed = path.read_bytes()
        self.assertTrue(original.endswith(trimmed))
        self.assertLessEqual(len(trimmed), 30)
        self.assertEqual(freed, len(original) - len(trimmed))
        self.assertEqual(trim_tail(path, 10_000), 0)

    def test_windows_and_posix_layouts_leave_profiles_alone(self) -> None:
        self._assert_layout("nt")
        self._assert_layout("posix")

    def test_shared_temp_is_opt_in(self) -> None:
        home = self.sandbox / "home"
        project = self.sandbox / "proj"
        home.mkdir()
        project.mkdir()
        kwargs = dict(
            home=home,
            project_root=project,
            temp_dir=self.sandbox / "temp",
            include_system_locations=True,
        )
        posix = default_targets(platform="posix", **kwargs)
        if Path("/var/tmp").is_dir():
            shared = [item for item in posix if item.id == "var-tmp"]
            self.assertEqual(len(shared), 1)
            self.assertTrue(shared[0].only_owned)
            self.assertGreaterEqual(shared[0].min_age, timedelta(days=7))
        windows = default_targets(platform="nt", **kwargs)
        self.assertFalse(any(item.id == "var-tmp" for item in windows))

    def test_run_clean_dry_run_then_apply_stays_in_sandbox(self) -> None:
        home, project, temp = self._posix_tree()
        common = dict(
            home=home,
            project_root=project,
            temp_dir=temp,
            platform="posix",
            include_system_locations=False,
            now=self.now,
            log_trim_bytes=100,
            log_tail_bytes=20,
        )
        preview = run_clean(apply=False, **common)
        self.assertIsNone(preview.applied)
        self.assertTrue((temp / "old.tmp").exists())
        self.assertTrue(preview.advice)
        self.assertIsNotNone(preview.disk)
        for item in preview.plan.items:
            self.assertTrue(item.path.resolve().is_relative_to(self.sandbox))
        payload = report_dict(preview)
        self.assertFalse(payload["applied"])
        self.assertGreater(int(payload["files"]), 0)

        done = run_clean(apply=True, **common)
        assert done.applied is not None
        self.assertFalse((temp / "old.tmp").exists())
        self.assertTrue((temp / "fresh.tmp").exists())
        self.assertGreater(done.applied.bytes_freed, 0)
        self.assertTrue((project / ".env").exists())
        self.assertTrue((project / "data" / "fb_poller.db").exists())
        self.assertEqual(
            (home / ".config" / "google-chrome" / "Default" / "Login Data").read_bytes(),
            b"secret-login",
        )
        applied = report_dict(done)
        self.assertTrue(applied["applied"])
        self.assertGreater(int(applied["bytes_freed"]), 0)

    def _assert_layout(self, platform: str) -> None:
        if platform == "nt":
            home, project, temp = self._windows_tree()
        else:
            home, project, temp = self._posix_tree()
        targets = default_targets(
            home=home,
            project_root=project,
            temp_dir=temp,
            platform=platform,
            include_system_locations=False,
        )
        user_temp = next(target for target in targets if target.id == "user-temp")
        if platform == "posix":
            self.assertTrue(user_temp.only_owned)
        else:
            self.assertFalse(user_temp.only_owned)
        for target in targets:
            self.assertIn(target.root.name.casefold(), CLEAN_ROOT_NAMES)
            self.assertTrue(root_is_safe(target.root, home=home, project_root=project))
            self.assertTrue(target.root.resolve().is_relative_to(self.sandbox))
        plan = build_plan(targets, now=self.now, home=home, project_root=project)
        planned = _paths(plan)
        for item in plan.items:
            self.assertTrue(item.path.resolve().is_relative_to(self.sandbox))
        self.assertIn((temp / "old.tmp").resolve(), planned)
        self.assertNotIn((temp / "fresh.tmp").resolve(), planned)
        self.assertNotIn((project / ".env").resolve(), planned)
        self.assertNotIn((project / "data" / "fb_poller.db").resolve(), planned)
        protected = [
            project / ".env",
            project / "data" / "fb_poller.db",
            project / "data" / "posts.txt",
        ]
        if platform == "nt":
            profile = home / "AppData" / "Local" / "Google" / "Chrome" / "User Data" / "Default"
            protected.extend(
                [
                    profile / "Login Data",
                    profile / "prefs.js",
                    profile / "Storage" / "secret.bin",
                    profile / "Cache" / "Cookies",
                    home / "AppData" / "Roaming" / "Mozilla" / "Firefox" / "Profiles" / "abc.default" / "cookies.sqlite",
                ]
            )
            self.assertIn((profile / "Cache" / "old.bin").resolve(), planned)
            self.assertNotIn((profile / "Cache" / "fresh.bin").resolve(), planned)
            self.assertIn((home / "AppData" / "Local" / "CrashDumps" / "old.dmp").resolve(), planned)
        else:
            cache = home / ".cache" / "google-chrome" / "Default" / "Cache"
            config = home / ".config" / "google-chrome" / "Default"
            protected.extend(
                [
                    config / "Login Data",
                    config / "Cookies",
                    config / "prefs.js",
                    cache / "Cookies",
                    home / ".cache" / "mozilla" / "firefox" / "abc.default" / "cookies.sqlite",
                ]
            )
            self.assertIn((cache / "old.bin").resolve(), planned)
            self.assertNotIn((cache / "fresh.bin").resolve(), planned)
            self.assertIn((home / ".local" / "share" / "Trash" / "files" / "gone.txt").resolve(), planned)
            self.assertNotIn((home / ".cache" / "pip" / "new.whl").resolve(), planned)
            self.assertIn((home / ".cache" / "pip" / "old.whl").resolve(), planned)
        for path in protected:
            self.assertNotIn(path.resolve(), planned, path)
        apply_plan(plan)
        for path in protected:
            self.assertTrue(path.exists(), path)
        self.assertFalse((temp / "old.tmp").exists())
        self.assertTrue((temp / "fresh.tmp").exists())

    def _windows_tree(self) -> tuple[Path, Path, Path]:
        home = self.sandbox / "Users" / "tester"
        local = home / "AppData" / "Local"
        profile = local / "Google" / "Chrome" / "User Data" / "Default"
        temp = local / "Temp"
        project = self.sandbox / "proj"
        _write(profile / "Cache" / "old.bin", self.old, b"cache-old")
        _write(profile / "Cache" / "fresh.bin", self.fresh, b"cache-new")
        _write(profile / "Cache" / "Cookies", self.old, b"cookie")
        _write(profile / "Login Data", self.old, b"secret-login")
        _write(profile / "prefs.js", self.old, b"pref")
        _write(profile / "Storage" / "secret.bin", self.old, b"storage")
        firefox = home / "AppData" / "Roaming" / "Mozilla" / "Firefox" / "Profiles" / "abc.default"
        _write(firefox / "cache2" / "entry", self.old, b"ff")
        _write(firefox / "cookies.sqlite", self.old, b"cookies")
        _write(local / "CrashDumps" / "old.dmp", self.old, b"dump")
        _write(local / "CrashDumps" / "fresh.dmp", self.fresh, b"dump-new")
        _write(local / "pip" / "Cache" / "old.whl", self.now - timedelta(days=10), b"wheel")
        _write(local / "pip" / "Cache" / "new.whl", self.now - timedelta(days=1), b"wheel-new")
        self._project_files(project)
        _write(temp / "old.tmp", self.old, b"temp-old")
        _write(temp / "fresh.tmp", self.fresh, b"temp-new")
        return home, project, temp

    def _posix_tree(self) -> tuple[Path, Path, Path]:
        home = self.sandbox / "home"
        project = self.sandbox / "proj"
        temp = self.sandbox / "temp"
        cache = home / ".cache" / "google-chrome" / "Default" / "Cache"
        config = home / ".config" / "google-chrome" / "Default"
        _write(cache / "old.bin", self.old, b"cache-old")
        _write(cache / "fresh.bin", self.fresh, b"cache-new")
        _write(cache / "Cookies", self.old, b"cookie")
        _write(config / "Login Data", self.old, b"secret-login")
        _write(config / "Cookies", self.old, b"real-cookies")
        _write(config / "prefs.js", self.old, b"pref")
        firefox = home / ".cache" / "mozilla" / "firefox" / "abc.default"
        _write(firefox / "cache2" / "entry", self.old, b"ff")
        _write(firefox / "cookies.sqlite", self.old, b"cookies")
        _write(home / ".local" / "share" / "Trash" / "files" / "gone.txt", self.old, b"trash")
        _write(home / ".local" / "share" / "Trash" / "files" / "fresh.txt", self.fresh, b"keep")
        _write(home / ".local" / "share" / "Trash" / "info" / "gone.txt.trashinfo", self.old, b"info")
        _write(home / ".cache" / "thumbnails" / "thumb.png", self.old, b"thumb")
        _write(home / ".cache" / "pip" / "old.whl", self.now - timedelta(days=10), b"wheel")
        _write(home / ".cache" / "pip" / "new.whl", self.now - timedelta(days=1), b"wheel-new")
        self._project_files(project)
        _write(temp / "old.tmp", self.old, b"temp-old")
        _write(temp / "fresh.tmp", self.fresh, b"temp-new")
        return home, project, temp

    def _project_files(self, project: Path) -> None:
        _write(project / ".env", self.old, b"TOKEN=secret")
        _write(project / "data" / "fb_poller.db", self.old, b"sqlite")
        _write(project / "data" / "posts.txt", self.old, b"https://example.test/post")
        (project / "logs").mkdir(parents=True, exist_ok=True)


if __name__ == "__main__":
    unittest.main()
