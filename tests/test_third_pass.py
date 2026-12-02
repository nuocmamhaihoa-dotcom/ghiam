"""Hướng 3 đọc lại video sau hướng 1 và hướng 2, và không đụng dòng đã lưu."""

from __future__ import annotations

import functools
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from doc_video.frame import Contact, FrameRead
from doc_video.video import (
    SECOND_EXTRA_PHASE,
    SECOND_PHASE,
    THIRD_PHASE,
    _ffmpeg_command,
    _mid_targets,
    catchup_phase,
    gap_moments,
    image_clock,
    lattice_filter,
    lattice_targets,
    still_command,
    still_moments,
)
from control_plane.screen_table import Review, Row, Table, Unopened, merge_tables
from control_plane.video_worker import YieldToFresh, _direction_three, run_job, scan_paths
from control_plane.video_store import (
    PASS_SECOND,
    PASS_THIRD,
    abandon_second_pass,
    abandon_third_pass,
    claim,
    claim_pc,
    connect,
    defer_for_disk,
    CATCHUP_EXTRA,
    CATCHUP_IDLE_CAP,
    CATCHUP_TRIES,
    PASS_TRY_CAP,
    feeder_count,
    finish,
    gap_times,
    init_db,
    offer_catchup_retry,
    PASS_WINDOW,
    READER_BUILD,
    fresh_video_waiting,
    note_reader_build,
    offer_second_pass,
    offer_second_retry,
    offer_third_pass,
    offer_third_retry,
    _result_by_phone,
    park_third_pass,
    pc_queue_ready,
    queue_order,
    save_phone_times,
    set_priority,
    stats,
    video_pass_reads,
)


class FramePhaseTests(unittest.TestCase):
    def test_direction_one_and_the_hand_check_keep_the_original_frames(self) -> None:
        self.assertEqual(catchup_phase(0), 0.0)
        self.assertEqual(catchup_phase(1), 0.0)
        command = _ffmpeg_command(Path("a.mp4"), Path("f_%06d.jpg"), 2.0, phase=catchup_phase(0))
        self.assertIn("fps=2.0", command)
        self.assertEqual(command[command.index("-q:v") + 1], "2")
        self.assertNotIn("trim=start=", " ".join(command))

    def test_direction_three_sits_between_the_first_two_passes(self) -> None:
        self.assertEqual(PASS_THIRD, 3)
        self.assertEqual(catchup_phase(PASS_SECOND), 0.25)
        self.assertEqual(catchup_phase(PASS_THIRD), THIRD_PHASE)
        command = _ffmpeg_command(Path("a.mp4"), Path("f_%06d.jpg"), 2.0, phase=THIRD_PHASE)
        joined = " ".join(command)
        self.assertIn("trim=start=0.125", joined)
        self.assertIn("fps=2.0", joined)
        self.assertEqual(command[command.index("-q:v") + 1], "2")
        self.assertNotIn("trim=start=0.250", joined)

    def test_direction_one_keeps_the_fast_scroll_midpoint(self) -> None:
        self.assertEqual(_mid_targets([(0.4, 1.1)]), [0.75])

    def test_later_directions_sample_the_uncovered_fast_scroll_moment(self) -> None:
        self.assertEqual(_mid_targets([(0.4, 1.1)], SECOND_PHASE), [0.875])
        self.assertEqual(_mid_targets([(0.4, 1.1)], THIRD_PHASE), [])


class ThirdPassTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db = Path(self._tmp.name) / "video.db"
        init_db(self.db)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _video(
        self,
        name: str,
        status: str,
        check_pass: int = 0,
        second_done: int = 0,
        third_done: int = 0,
    ) -> int:
        path = Path(self._tmp.name) / name
        path.write_bytes(b"video")
        with connect(self.db) as conn:
            conn.execute(
                """
                INSERT INTO videos (
                  name, size_bytes, sha256, path, status, created_at,
                  check_pass, second_done, third_done
                ) VALUES (?, 5, ?, ?, ?, '2026-12-01T00:00:00+00:00', ?, ?, ?)
                """,
                (name, name, str(path), status, check_pass, second_done, third_done),
            )
            row = conn.execute("SELECT last_insert_rowid() AS id").fetchone()
        return int(row["id"])

    def _flags(self, video_id: int) -> tuple[str, int, int, int, str]:
        with connect(self.db) as conn:
            row = conn.execute(
                """
                SELECT status, check_pass, second_done, third_done, error
                FROM videos WHERE id = ?
                """,
                (video_id,),
            ).fetchone()
        return (
            str(row["status"]),
            int(row["check_pass"]),
            int(row["second_done"]),
            int(row["third_done"]),
            str(row["error"]),
        )

    def test_third_pass_waits_for_a_new_video_and_for_direction_two(self) -> None:
        ready = self._video("xong.mp4", "done", second_done=1)
        fresh = self._video("moi.mp4", "queued")
        self.assertIsNone(offer_third_pass(self.db))
        self.assertEqual(self._flags(ready)[0], "done")

        with connect(self.db) as conn:
            conn.execute(
                "UPDATE videos SET status = 'done', second_done = 1 WHERE id = ?",
                (fresh,),
            )
        waiting_two = self._video("chua2.mp4", "done", second_done=0)
        self.assertIsNone(offer_third_pass(self.db))
        self.assertEqual(offer_second_pass(self.db), waiting_two)
        self.assertIsNone(offer_third_pass(self.db))

        with connect(self.db) as conn:
            conn.execute(
                "UPDATE videos SET status = 'done', check_pass = 0, second_done = 1 WHERE id = ?",
                (waiting_two,),
            )
        self.assertEqual(offer_third_pass(self.db), ready)
        self.assertIsNone(offer_third_pass(self.db))
        self.assertEqual(queue_order(self.db), [ready])
        self.assertEqual(self._flags(ready)[:2], ("queued", PASS_THIRD))
        with connect(self.db) as conn:
            priority = conn.execute("SELECT priority FROM videos WHERE id = ?", (ready,)).fetchone()
        self.assertEqual(int(priority["priority"]), -1)

    def test_a_deferred_new_video_stays_ahead_of_direction_three(self) -> None:
        third = self._video("ba.mp4", "done", second_done=1)
        self.assertEqual(offer_third_pass(self.db), third)
        deferred = self._video("hoan.mp4", "queued")
        with connect(self.db) as conn:
            conn.execute("UPDATE videos SET priority = -1 WHERE id = ?", (deferred,))
        self.assertEqual(queue_order(self.db), [deferred, third])

    def test_a_queued_third_pass_does_not_block_direction_two(self) -> None:
        third = self._video("ba.mp4", "queued", check_pass=PASS_THIRD, second_done=1)
        second = self._video("hai.mp4", "done", second_done=0)
        self.assertEqual(offer_second_pass(self.db), second)
        self.assertEqual(queue_order(self.db), [second, third])

    def test_a_new_video_sends_a_waiting_third_pass_back(self) -> None:
        third = self._video("ba.mp4", "queued", check_pass=PASS_THIRD, second_done=1)
        fresh = self._video("moi.mp4", "queued")
        self.assertEqual(park_third_pass(self.db), 1)
        self.assertEqual(self._flags(third), ("done", 0, 1, 0, ""))
        taken = claim(self.db, 7)
        assert taken is not None
        self.assertEqual(int(taken["id"]), fresh)
        self.assertEqual(int(taken["check"]), 0)

    def test_a_running_third_pass_is_not_interrupted(self) -> None:
        third = self._video("ba.mp4", "running", check_pass=PASS_THIRD, second_done=1)
        self._video("moi.mp4", "queued")
        self.assertEqual(park_third_pass(self.db), 0)
        self.assertEqual(self._flags(third)[:2], ("running", PASS_THIRD))

    def test_direction_two_still_needed_sends_the_third_pass_back(self) -> None:
        third = self._video("ba.mp4", "queued", check_pass=PASS_THIRD, second_done=1)
        pending = self._video("hai.mp4", "done", second_done=0)
        self.assertEqual(park_third_pass(self.db), 1)
        self.assertEqual(self._flags(third)[0], "done")
        self.assertEqual(int(self._flags(third)[3]), 0)
        self.assertEqual(offer_second_pass(self.db), pending)
        self.assertIsNone(offer_third_pass(self.db))

    def test_a_missing_file_is_skipped_without_marking_an_error(self) -> None:
        gone = self._video("mat.mp4", "done", second_done=1)
        kept = self._video("con.mp4", "done", second_done=1)
        Path(self._tmp.name, "mat.mp4").unlink()
        self.assertEqual(offer_third_pass(self.db), kept)
        self.assertEqual(self._flags(gone), ("done", 0, 1, 0, ""))
        with connect(self.db) as conn:
            absent = conn.execute("SELECT third_absent FROM videos WHERE id = ?", (gone,)).fetchone()
        self.assertEqual(int(absent["third_absent"]), 1)
        self.assertEqual(self._flags(kept)[:2], ("queued", PASS_THIRD))

    def test_a_pc_does_not_take_a_third_pass_video(self) -> None:
        caught = self._video("cu.mp4", "queued", check_pass=PASS_THIRD, second_done=1)
        self.assertFalse(pc_queue_ready(self.db, "PC van phong"))
        self.assertIsNone(claim_pc(self.db, "PC van phong"))
        fresh = self._video("moi.mp4", "queued")
        self.assertTrue(pc_queue_ready(self.db, "PC van phong"))
        taken = claim_pc(self.db, "PC van phong")
        assert taken is not None
        self.assertEqual(int(taken["id"]), fresh)
        left = claim(self.db, 4)
        assert left is not None
        self.assertEqual(int(left["id"]), caught)
        self.assertEqual(int(left["check"]), PASS_THIRD)

    def test_third_pass_adds_a_missed_phone_and_keeps_saved_rows(self) -> None:
        video_id = self._video("a.mp4", "done")
        self.assertTrue(
            finish(
                self.db,
                video_id,
                Table(
                    rows=[Row("0901111222", "Nguyễn An", "@an.tiktok")],
                    review=[Review("0902222333", "Tên", "Hồ sơ", "@xem.cu", "lệch")],
                ),
            )
        )
        with connect(self.db) as conn:
            conn.execute(
                """
                UPDATE videos
                SET status = 'running', check_pass = ?, second_done = 1, phone_count = 4
                WHERE id = ?
                """,
                (PASS_THIRD, video_id),
            )
        self.assertTrue(
            finish(
                self.db,
                video_id,
                Table(
                    rows=[
                        Row("0901111222", "Tên khác", "@khac"),
                        Row("0913333444", "Trần Bình", "@an.tiktok"),
                        Row("0988888777", "Lê Mới", "@moi.id"),
                    ]
                ),
            )
        )
        with connect(self.db) as conn:
            rows = conn.execute(
                "SELECT phone, name, username, bucket FROM results ORDER BY id"
            ).fetchall()
            video = conn.execute(
                "SELECT status, check_pass, second_done, third_done, phone_count FROM videos WHERE id = ?",
                (video_id,),
            ).fetchone()
        found = {str(row["phone"]): (str(row["name"]), str(row["username"]), int(row["bucket"])) for row in rows}
        self.assertEqual(found["0901111222"], ("Nguyễn An", "@an.tiktok", 1))
        self.assertEqual(found["0902222333"][2], 2)
        self.assertEqual(found["0913333444"], ("Trần Bình", "", 1))
        self.assertEqual(found["0988888777"], ("Lê Mới", "@moi.id", 1))
        self.assertEqual(str(video["status"]), "done")
        self.assertEqual(int(video["check_pass"]), 0)
        self.assertEqual(int(video["second_done"]), 1)
        self.assertEqual(int(video["third_done"]), 1)
        self.assertEqual(int(video["phone_count"]), 4)

    def test_a_new_direction_one_read_clears_both_catchup_flags(self) -> None:
        video_id = self._video("a.mp4", "running", second_done=1, third_done=1)
        self.assertTrue(finish(self.db, video_id, Table(rows=[Row("0901111222", "Nguyễn An", "")])))
        self.assertEqual(self._flags(video_id)[2:4], (0, 0))

    def test_direction_two_finishing_asks_for_direction_three_again(self) -> None:
        video_id = self._video("a.mp4", "running", check_pass=PASS_SECOND, second_done=0, third_done=1)
        self.assertTrue(finish(self.db, video_id, Table(rows=[Row("0901111222", "Nguyễn An", "")])))
        flags = self._flags(video_id)
        self.assertEqual(flags[2:4], (1, 0))
        self.assertEqual(offer_third_pass(self.db), video_id)

    def test_a_failed_third_pass_puts_the_video_back_without_touching_rows(self) -> None:
        video_id = self._video("a.mp4", "running", check_pass=PASS_THIRD, second_done=1)
        with connect(self.db) as conn:
            conn.execute(
                """
                INSERT INTO results (phone, name, username, bucket, video_id, created_at)
                VALUES ('0901111222', 'Nguyễn An', '@an.tiktok', 1, ?, '2026-12-01T00:00:00+00:00')
                """,
                (video_id,),
            )
            conn.execute("UPDATE videos SET lease = 'phieu' WHERE id = ?", (video_id,))
        self.assertFalse(abandon_third_pass(self.db, video_id, "phieu-sai"))
        self.assertEqual(self._flags(video_id)[:2], ("running", PASS_THIRD))
        self.assertTrue(abandon_third_pass(self.db, video_id, "phieu"))
        self.assertEqual(self._flags(video_id), ("done", 0, 1, 0, ""))
        with connect(self.db) as conn:
            tries = conn.execute("SELECT third_tries FROM videos WHERE id = ?", (video_id,)).fetchone()
        self.assertEqual(int(tries["third_tries"]), 1)
        self.assertEqual(offer_third_pass(self.db), video_id)
        with connect(self.db) as conn:
            kept = conn.execute("SELECT name FROM results WHERE video_id = ?", (video_id,)).fetchone()
        self.assertEqual(str(kept["name"]), "Nguyễn An")

    def test_disk_pressure_keeps_the_third_pass_mark(self) -> None:
        video_id = self._video("a.mp4", "running", check_pass=PASS_THIRD, second_done=1)
        with connect(self.db) as conn:
            conn.execute("UPDATE videos SET lease = 'phieu' WHERE id = ?", (video_id,))
        self.assertTrue(defer_for_disk(self.db, video_id, "phieu"))
        status, check_pass, second_done, third_done, _error = self._flags(video_id)
        self.assertEqual((status, check_pass, second_done, third_done), ("queued", PASS_THIRD, 1, 0))

    def test_three_directions_store_every_reading_and_keep_filled_fields(self) -> None:
        video_id = self._video("a.mp4", "running")
        self.assertTrue(
            finish(
                self.db,
                video_id,
                Table(
                    rows=[Row("0901111222", "Nguyễn An", ""), Row("0988000111", "Một", "@mot")],
                    unopened=[Unopened("0902222333", "Chưa")],
                ),
            )
        )
        with connect(self.db) as conn:
            conn.execute(
                "UPDATE videos SET status = 'running', check_pass = ? WHERE id = ?",
                (PASS_SECOND, video_id),
            )
        self.assertTrue(
            finish(
                self.db,
                video_id,
                Table(
                    rows=[
                        Row("0901111222", "Tên khác", "@an.moi"),
                        Row("0988000111", "Một", "@mot"),
                        Row("0913333444", "Mới", "@mot"),
                    ]
                ),
            )
        )
        with connect(self.db) as conn:
            conn.execute(
                "UPDATE videos SET status = 'running', check_pass = ? WHERE id = ?",
                (PASS_THIRD, video_id),
            )
        self.assertTrue(
            finish(
                self.db,
                video_id,
                Table(rows=[Row("0901111222", "Nguyễn An", "@an.moi"), Row("0977000111", "Ba", "@ba.id")]),
            )
        )
        saved = video_pass_reads(self.db, video_id)
        self.assertEqual(saved["counts"], {"1": 3, "2": 3, "3": 2})
        second = [str(item["phone"]) for item in saved["items"] if item["pass"] == 2]
        self.assertEqual(second, ["0901111222", "0988000111", "0913333444"])
        with connect(self.db) as conn:
            rows = conn.execute("SELECT phone, name, username FROM results ORDER BY id").fetchall()
        found = {str(row["phone"]): (str(row["name"]), str(row["username"])) for row in rows}
        self.assertEqual(found["0901111222"], ("Nguyễn An", "@an.moi"))
        self.assertEqual(found["0988000111"], ("Một", "@mot"))
        self.assertEqual(found["0913333444"], ("Mới", ""))
        self.assertEqual(found["0977000111"], ("Ba", "@ba.id"))
        self.assertEqual(found["0902222333"], ("Chưa", ""))

    def test_a_failed_second_pass_lets_the_next_video_go_first(self) -> None:
        failed = self._video("loi.mp4", "running", check_pass=PASS_SECOND)
        waiting = self._video("cho.mp4", "done")
        with connect(self.db) as conn:
            conn.execute("UPDATE videos SET lease = 'phieu' WHERE id = ?", (failed,))
        self.assertFalse(abandon_third_pass(self.db, failed, "phieu"))
        self.assertTrue(abandon_second_pass(self.db, failed, "phieu"))
        self.assertEqual(offer_second_pass(self.db), waiting)
        with connect(self.db) as conn:
            row = conn.execute(
                "SELECT second_done, second_tries FROM videos WHERE id = ?",
                (failed,),
            ).fetchone()
        self.assertEqual((int(row["second_done"]), int(row["second_tries"])), (0, 1))

    def test_direction_three_starts_after_direction_two_has_been_tried(self) -> None:
        ready = self._video("xong2.mp4", "done", second_done=1)
        stubborn = self._video("kho.mp4", "done")
        with connect(self.db) as conn:
            conn.execute(
                "UPDATE videos SET second_tries = ? WHERE id = ?",
                (CATCHUP_TRIES, stubborn),
            )
        self.assertEqual(offer_second_pass(self.db), None)
        self.assertEqual(offer_second_retry(self.db), stubborn)
        self.assertEqual(offer_third_pass(self.db), None)
        with connect(self.db) as conn:
            conn.execute(
                "UPDATE videos SET status = 'running', lease = 'phieu' WHERE id = ?",
                (stubborn,),
            )
        self.assertTrue(abandon_second_pass(self.db, stubborn, "phieu"))
        self.assertEqual(CATCHUP_EXTRA, 2)
        self.assertEqual(PASS_TRY_CAP, CATCHUP_TRIES + CATCHUP_EXTRA)
        self.assertEqual(offer_second_retry(self.db), stubborn)
        self.assertEqual(offer_third_pass(self.db), None)
        with connect(self.db) as conn:
            conn.execute(
                "UPDATE videos SET status = 'running', lease = 'phieu' WHERE id = ?",
                (stubborn,),
            )
        self.assertTrue(abandon_second_pass(self.db, stubborn, "phieu"))
        self.assertEqual(offer_third_pass(self.db), ready)
        self.assertEqual(offer_catchup_retry(self.db), None)
        with connect(self.db) as conn:
            conn.execute(
                "UPDATE videos SET status = 'done', check_pass = 0, third_done = 1 WHERE id = ?",
                (ready,),
            )
        self.assertEqual(offer_catchup_retry(self.db), stubborn)
        self.assertEqual(self._flags(stubborn)[:2], ("queued", PASS_SECOND))

    def test_a_missing_second_pass_file_is_read_when_it_returns(self) -> None:
        gone = self._video("mat2.mp4", "done")
        Path(self._tmp.name, "mat2.mp4").unlink()
        self.assertIsNone(offer_second_pass(self.db))
        with connect(self.db) as conn:
            row = conn.execute(
                "SELECT second_done, second_absent FROM videos WHERE id = ?",
                (gone,),
            ).fetchone()
        self.assertEqual((int(row["second_done"]), int(row["second_absent"])), (0, 1))
        Path(self._tmp.name, "mat2.mp4").write_bytes(b"video")
        self.assertEqual(offer_second_pass(self.db), gone)
        counted = stats(self.db)
        self.assertEqual(counted["need_second"], 0)
        self.assertGreaterEqual(counted["both_passes"], 0)

    def test_the_page_says_every_video_is_read_three_ways(self) -> None:
        page = Path("control_plane/static/video.html").read_text(encoding="utf-8")
        self.assertIn('id="passCover"', page)
        self.assertIn("pass_window", page)
        self.assertIn("Mỗi video còn file được đọc đủ ba hướng", page)
        self.assertIn("0,375", page)
        self.assertIn("Sau mỗi ba video mới", page)

    def test_direction_one_frame_command_stays_free_of_the_extra_lattice(self) -> None:
        command = _ffmpeg_command(Path("a.mp4"), Path("f_%06d.jpg"), 2.0)
        self.assertNotIn("0.375", " ".join(command))
        still = still_command(Path("a.mp4"), Path("gap.jpg"), 1.25)
        self.assertEqual(still[still.index("-q:v") + 1], "2")
        self.assertIn("-frames:v", still)
        self.assertIn("-threads", still)
        marker = still.index("-i")
        self.assertNotIn("-ss", still[:marker])
        self.assertEqual(still[marker + 2], "-ss")
        early = still_command(Path("a.mp4"), Path("gap.jpg"), 0.05)
        self.assertEqual(early[early.index("-i") + 2], "-ss")
        self.assertIn("0.080", lattice_filter([SECOND_PHASE, SECOND_EXTRA_PHASE]))
        self.assertEqual(still_moments(1.0), [0.875, 1.0, 1.125])
        self.assertEqual(still_moments(0.05), [0.05, 0.175])
        self.assertEqual(SECOND_EXTRA_PHASE, 0.375)
        self.assertIn("0.250", lattice_filter([SECOND_PHASE, SECOND_EXTRA_PHASE]))
        self.assertIn("0.375", lattice_filter([SECOND_PHASE, SECOND_EXTRA_PHASE]))
        self.assertEqual(lattice_targets(1.2, [SECOND_PHASE, SECOND_EXTRA_PHASE]), [0.25, 0.375, 0.75, 0.875])
        self.assertEqual(image_clock(Path("/tmp/a.jpg"), {"/tmp/a.jpg": 1.5}), 1.5)
        self.assertEqual(image_clock(Path("/tmp/a.jpg"), None), -1.0)
        self.assertGreater(len(gap_moments([index * 2.0 for index in range(70)])), 60)

    def test_merged_reads_keep_the_fuller_row(self) -> None:
        merged = merge_tables(
            Table(rows=[Row("0901111222", "An", "")], unopened=[Unopened("0902222333", "B")]),
            Table(rows=[Row("0901111222", "An Nguyễn", "@an")], unopened=[Unopened("0902222333", "B")]),
        )
        self.assertEqual(merged.rows, [Row("0901111222", "An Nguyễn", "@an")])
        self.assertEqual(merged.unopened, [Unopened("0902222333", "B")])
        kept = merge_tables(
            Table(rows=[Row("0901111222", "An", "@an")]),
            Table(rows=[Row("0901111222", "An Nguyễn", "")]),
        )
        self.assertEqual(kept.rows, [Row("0901111222", "An Nguyễn", "@an")])
        spaced = merge_tables(
            Table(rows=[Row("0901111222", "An", "")]),
            Table(rows=[Row("090 111 1222", "An Nguyễn", "@an")]),
        )
        self.assertEqual(len(spaced.rows), 1)
        self.assertEqual(spaced.rows[0].username, "@an")

    def test_a_longer_name_is_kept_and_a_different_name_is_not(self) -> None:
        video_id = self._video("a.mp4", "running")
        self.assertTrue(
            finish(
                self.db,
                video_id,
                Table(rows=[Row("0901111222", "Nguyễn An", "@an"), Row("0912000000", "An", "")]),
            )
        )
        with connect(self.db) as conn:
            conn.execute(
                "UPDATE videos SET status = 'running', check_pass = ? WHERE id = ?",
                (PASS_SECOND, video_id),
            )
        self.assertTrue(
            finish(
                self.db,
                video_id,
                Table(
                    rows=[
                        Row("0901111222", "Nguyễn An Thị", "@khac"),
                        Row("0912000000", "Anh", ""),
                    ]
                ),
            )
        )
        with connect(self.db) as conn:
            rows = conn.execute("SELECT phone, name, username FROM results ORDER BY phone").fetchall()
        found = {str(row["phone"]): (str(row["name"]), str(row["username"])) for row in rows}
        self.assertEqual(found["0901111222"], ("Nguyễn An Thị", "@an"))
        self.assertEqual(found["0912000000"], ("An", ""))
        with connect(self.db) as conn:
            conn.execute(
                "UPDATE videos SET status = 'running', check_pass = ? WHERE id = ?",
                (PASS_SECOND, video_id),
            )
        self.assertTrue(finish(self.db, video_id, Table(rows=[Row("0901111222", "Nguyễn An Thị 123", "")])))
        with connect(self.db) as conn:
            kept_name = conn.execute(
                "SELECT name FROM results WHERE phone = '0901111222'"
            ).fetchone()
        self.assertEqual(str(kept_name["name"]), "Nguyễn An Thị")

    def test_recent_reads_are_counted_as_new_filled_or_same(self) -> None:
        video_id = self._video("a.mp4", "done", second_done=1)
        with connect(self.db) as conn:
            conn.execute(
                """
                INSERT INTO pass_reads (
                  video_id, read_pass, phone, name, username, username_key, bucket, reason, created_at
                ) VALUES
                  (?, 1, '0901111222', 'An', '', '', 1, '', '2026-12-02T00:00:00+00:00'),
                  (?, 1, '0902222333', '', '', '', 1, '', '2026-12-02T00:00:00+00:00'),
                  (?, 1, '0904444555', 'C', '', '', 1, '', '2026-12-02T00:00:00+00:00'),
                  (?, 1, '0906666777', 'An', '', '', 1, '', '2026-12-02T00:00:00+00:00'),
                  (?, 2, '0901111222', 'An Nguyễn', '', '', 1, '', '2026-12-02T00:00:00+00:00'),
                  (?, 2, '0902222333', 'Bình', '@binh', '@binh', 1, '', '2026-12-02T00:00:00+00:00'),
                  (?, 2, '0915555666', 'Mới', '', '', 1, '', '2026-12-02T00:00:00+00:00'),
                  (?, 2, '0901111222', 'An', '', '', 1, '', '2026-12-02T00:00:00+00:00'),
                  (?, 2, '0904444555', 'C', '', '', 1, '', '2026-12-02T00:00:00+00:00'),
                  (?, 2, '0906666777', 'An Thị', '@x', '@x', 1, '', '2026-12-02T00:00:00+00:00'),
                  (?, 2, '0913333444', 'Đã có', '', '', 1, '', '2026-12-02T00:00:00+00:00')
                """,
                (video_id,) * 11,
            )
            conn.execute(
                """
                INSERT INTO pass_reads (
                  video_id, read_pass, phone, name, username, username_key, bucket, reason, created_at
                ) VALUES (?, 1, '0913333444', 'Cũ', '', '', 1, '', '2026-12-01T00:00:00+00:00')
                """,
                (self._video("cu.mp4", "done"),),
            )
        counted = stats(self.db)
        self.assertEqual(counted["pass_window"], PASS_WINDOW)
        self.assertEqual(counted["pass2_fill"], 2)
        self.assertEqual(counted["pass2_longer"], 2)
        self.assertEqual(counted["pass2_new"], 1)
        self.assertEqual(counted["pass2_same"], 1)
        self.assertEqual(counted["pass2_known"], 1)

    def test_direction_three_can_return_to_a_saved_moment(self) -> None:
        video_id = self._video("a.mp4", "done")
        save_phone_times(
            self.db,
            video_id,
            [FrameRead(kind="list", contacts=[Contact("0901111222", "")], at=2.0)],
            Table(rows=[Row("0901111222", "", "")]),
        )
        self.assertEqual(gap_times(self.db, video_id), [2.0])

    def test_every_third_new_video_lets_one_direction_two_go_first(self) -> None:
        for index in range(3):
            video_id = self._video(f"n{index}.mp4", "running")
            self.assertTrue(finish(self.db, video_id, Table(rows=[Row(f"090000000{index}", "A", "")])))
        fresh = self._video("moi.mp4", "queued")
        second = self._video("hai.mp4", "queued", check_pass=PASS_SECOND, second_done=0)
        urgent = self._video("gap.mp4", "queued")
        self.assertTrue(set_priority(self.db, urgent, True))
        first = claim(self.db, 4)
        assert first is not None
        self.assertEqual(int(first["id"]), urgent)
        taken = claim(self.db, 5)
        assert taken is not None
        self.assertEqual(int(taken["id"]), second)
        self.assertEqual(int(taken["check"]), PASS_SECOND)
        nxt = claim(self.db, 6)
        assert nxt is not None
        self.assertEqual(int(nxt["id"]), fresh)

    def test_missed_direction_two_slots_are_kept_until_they_are_read(self) -> None:
        for index in range(6):
            video_id = self._video(f"n{index}.mp4", "running")
            self.assertTrue(finish(self.db, video_id, Table(rows=[Row(f"091000000{index}", "A", "")])))
        fresh = [self._video(f"moi{index}.mp4", "queued") for index in range(3)]
        second = self._video("hai.mp4", "queued", check_pass=PASS_SECOND, second_done=0)
        later = self._video("hai2.mp4", "queued", check_pass=PASS_SECOND, second_done=0)
        first = claim(self.db, 7)
        assert first is not None
        self.assertEqual(int(first["id"]), second)
        for index, video_id in enumerate(fresh):
            taken = claim(self.db, 8 + index)
            assert taken is not None
            self.assertEqual(int(taken["id"]), video_id)
        nxt = claim(self.db, 11)
        assert nxt is not None
        self.assertEqual(int(nxt["id"]), later)

    def test_a_slot_is_not_cleared_when_no_direction_two_is_waiting(self) -> None:
        for index in range(3):
            video_id = self._video(f"n{index}.mp4", "running")
            self.assertTrue(finish(self.db, video_id, Table(rows=[Row(f"092000000{index}", "A", "")])))
        fresh = self._video("moi.mp4", "queued")
        taken = claim(self.db, 4)
        assert taken is not None
        self.assertEqual(int(taken["id"]), fresh)
        second = self._video("hai.mp4", "queued", check_pass=PASS_SECOND, second_done=0)
        another = self._video("moi2.mp4", "queued")
        nxt = claim(self.db, 5)
        assert nxt is not None
        self.assertEqual(int(nxt["id"]), second)
        self.assertNotEqual(int(nxt["id"]), another)

    def test_a_phone_at_zero_seconds_and_a_spaced_number_keep_their_time(self) -> None:
        video_id = self._video("a.mp4", "done")
        save_phone_times(
            self.db,
            video_id,
            [
                FrameRead(kind="list", contacts=[Contact("0901111222", "An")], at=0.0),
                FrameRead(kind="list", contacts=[Contact("090 333 4444", "")], at=3.0),
                FrameRead(kind="profile", handle="@an", at=4.0),
            ],
            Table(
                rows=[
                    Row("0901111222", "", ""),
                    Row("0903334444", "Ba", ""),
                    Row("0905555666", "", "@an"),
                ]
            ),
        )
        self.assertEqual(gap_times(self.db, video_id), [0.0, 3.0, 4.0])
        with connect(self.db) as conn:
            stored = conn.execute(
                "SELECT phone, name FROM phone_times WHERE video_id = ? ORDER BY at",
                (video_id,),
            ).fetchall()
        self.assertEqual(
            [(str(row["phone"]), str(row["name"])) for row in stored],
            [("0901111222", ""), ("0903334444", "Ba"), ("0905555666", "")],
        )

    def test_a_failed_finish_does_not_keep_the_timestamp(self) -> None:
        video_id = self._video("a.mp4", "running")
        self.assertFalse(
            finish(
                self.db,
                video_id,
                Table(rows=[Row("0901111222", "", "")]),
                lease="sai",
                frames=[FrameRead(kind="list", contacts=[Contact("0901111222", "")], at=2.0)],
            )
        )
        self.assertEqual(gap_times(self.db, video_id), [])

    def test_direction_two_adds_a_new_moment_without_erasing_direction_one(self) -> None:
        video_id = self._video("a.mp4", "running")
        self.assertTrue(
            finish(
                self.db,
                video_id,
                Table(rows=[Row("0901111222", "An", "")]),
                frames=[FrameRead(kind="list", contacts=[Contact("0901111222", "An")], at=1.0)],
            )
        )
        with connect(self.db) as conn:
            conn.execute(
                "UPDATE videos SET status = 'running', check_pass = ? WHERE id = ?",
                (PASS_SECOND, video_id),
            )
        self.assertTrue(
            finish(
                self.db,
                video_id,
                Table(rows=[Row("0901111222", "An Nguyễn", ""), Row("0902222333", "", "")]),
                frames=[
                    FrameRead(kind="list", contacts=[Contact("0901111222", "An Nguyễn")], at=1.5),
                    FrameRead(kind="list", contacts=[Contact("0902222333", "")], at=6.0),
                ],
            )
        )
        with connect(self.db) as conn:
            rows = conn.execute(
                "SELECT phone, at, name FROM phone_times WHERE video_id = ? ORDER BY phone",
                (video_id,),
            ).fetchall()
        found = {str(row["phone"]): (float(row["at"]), str(row["name"])) for row in rows}
        self.assertEqual(found["0901111222"], (1.0, "An Nguyễn"))
        self.assertEqual(found["0902222333"], (6.0, ""))
        with connect(self.db) as conn:
            conn.execute(
                "UPDATE videos SET status = 'running', check_pass = ? WHERE id = ?",
                (PASS_THIRD, video_id),
            )
        self.assertTrue(
            finish(
                self.db,
                video_id,
                Table(rows=[Row("0901111222", "An Nguyễn", ""), Row("0904444555", "", "")]),
                frames=[
                    FrameRead(kind="list", contacts=[Contact("0901111222", "An Nguyễn")], at=9.0),
                    FrameRead(kind="list", contacts=[Contact("0904444555", "")], at=8.0),
                ],
            )
        )
        with connect(self.db) as conn:
            after = conn.execute(
                "SELECT phone, at FROM phone_times WHERE video_id = ? ORDER BY phone",
                (video_id,),
            ).fetchall()
        kept_times = {str(row["phone"]): float(row["at"]) for row in after}
        self.assertEqual(kept_times["0901111222"], 1.0)
        self.assertEqual(kept_times["0902222333"], 6.0)
        self.assertEqual(kept_times["0904444555"], 8.0)

    def test_every_unopened_number_from_a_later_pass_is_saved(self) -> None:
        video_id = self._video("a.mp4", "running", check_pass=PASS_SECOND)
        self.assertTrue(
            finish(
                self.db,
                video_id,
                Table(unopened=[Unopened("0901111222", "Một"), Unopened("0902222333", "Hai")]),
            )
        )
        with connect(self.db) as conn:
            phones = [str(row["phone"]) for row in conn.execute("SELECT phone FROM results ORDER BY phone")]
        self.assertEqual(phones, ["0901111222", "0902222333"])

    def test_a_review_row_is_saved_when_name_and_id_are_both_there(self) -> None:
        video_id = self._video("xem.mp4", "running")
        self.assertTrue(
            finish(
                self.db,
                video_id,
                Table(review=[Review("0901111222", "An", "", "@an", "cần xem")]),
            )
        )
        with connect(self.db) as conn:
            conn.execute(
                "UPDATE videos SET status = 'running', check_pass = ? WHERE id = ?",
                (PASS_SECOND, video_id),
            )
        self.assertTrue(finish(self.db, video_id, Table(rows=[Row("0901111222", "An", "@an")])))
        with connect(self.db) as conn:
            row = conn.execute(
                "SELECT bucket, username, reason FROM results WHERE phone = '0901111222'"
            ).fetchone()
        self.assertEqual(int(row["bucket"]), 1)
        self.assertEqual(str(row["username"]), "@an")
        self.assertEqual(str(row["reason"]), "")

    def test_the_reader_build_is_visible_and_a_new_video_is_waiting(self) -> None:
        note_reader_build(self.db)
        counted = stats(self.db)
        self.assertEqual(counted["reader_build"], READER_BUILD)
        self.assertEqual(counted["reader_running"], READER_BUILD)
        self.assertFalse(fresh_video_waiting(self.db))
        self._video("moi.mp4", "queued")
        self.assertTrue(fresh_video_waiting(self.db))

    def test_a_pc_sight_is_stored_in_the_same_step_as_the_result(self) -> None:
        video_id = self._video("pc.mp4", "running")
        self.assertTrue(
            finish(
                self.db,
                video_id,
                Table(rows=[Row("0901111222", "", ""), Row("0902222333", "", "@an")]),
                sights=[
                    {"phone": "0901111222", "at": 0, "handle": ""},
                    {"phone": "", "at": 5, "handle": "@an"},
                ],
            )
        )
        self.assertEqual(gap_times(self.db, video_id), [0.0, 5.0])
        self.assertFalse(
            finish(
                self.db,
                video_id,
                Table(rows=[Row("0903333444", "", "")]),
                lease="sai",
                sights=[{"phone": "0903333444", "at": 2, "handle": ""}],
            )
        )
        self.assertEqual(gap_times(self.db, video_id), [0.0, 5.0])

    def test_direction_three_lets_a_new_video_go_next(self) -> None:
        third = self._video("h3.mp4", "running", check_pass=PASS_THIRD)
        self._video("moi.mp4", "queued")
        job = {
            "id": third,
            "path": str(Path(self._tmp.name) / "h3.mp4"),
            "lease": "",
            "check": PASS_THIRD,
        }
        with patch(
            "control_plane.video_worker.read_video",
            return_value=(SimpleNamespace(rows=[], review=[], unopened=[]), []),
        ):
            outcome = run_job(self.db, job, functools.partial(scan_paths))
        self.assertEqual(outcome, "yield")
        self.assertEqual(self._flags(third)[:2], ("queued", PASS_THIRD))


    def test_result_lookup_matches_spaced_phone(self) -> None:
        video_id = self._video("lk.mp4", "running")
        self.assertTrue(
            finish(self.db, video_id, Table(rows=[Row("090 111 1222", "An", "@an")]))
        )
        with connect(self.db) as conn:
            row = _result_by_phone(conn, "0901111222", "phone, name, username")
        self.assertIsNotNone(row)
        assert row is not None
        self.assertEqual(str(row["phone"]), "090 111 1222")

    def test_stats_counts_extra_pass_attempts(self) -> None:
        vid = self._video("st.mp4", "done", second_done=1)
        with connect(self.db) as conn:
            conn.execute(
                "UPDATE videos SET second_tries = 4, third_tries = 2 WHERE id = ?",
                (vid,),
            )
        counted = stats(self.db)
        self.assertEqual(counted["need_second"], 0)
        self.assertEqual(counted["need_third"], 1)

    def test_third_retry_queues_between_cap_and_tries(self) -> None:
        vid = self._video("r3.mp4", "done", second_done=1)
        with connect(self.db) as conn:
            conn.execute(
                "UPDATE videos SET third_tries = ? WHERE id = ?",
                (CATCHUP_TRIES, vid),
            )
        self.assertEqual(offer_third_retry(self.db), vid)

    def test_manual_catchup_waits_for_extra_tries(self) -> None:
        stubborn = self._video("kho.mp4", "done")
        with connect(self.db) as conn:
            conn.execute(
                "UPDATE videos SET second_tries = ? WHERE id = ?",
                (CATCHUP_TRIES, stubborn),
            )
        self.assertIsNone(offer_catchup_retry(self.db))
        with connect(self.db) as conn:
            conn.execute(
                "UPDATE videos SET second_tries = ? WHERE id = ?",
                (PASS_TRY_CAP, stubborn),
            )
        self.assertEqual(offer_catchup_retry(self.db), stubborn)
        with connect(self.db) as conn:
            conn.execute(
                "UPDATE videos SET status = 'done', check_pass = 0, second_tries = ? WHERE id = ?",
                (CATCHUP_IDLE_CAP, stubborn),
            )
        self.assertIsNone(offer_catchup_retry(self.db))
        with connect(self.db) as conn:
            absent = conn.execute("SELECT second_absent FROM videos WHERE id = ?", (stubborn,)).fetchone()
        self.assertEqual(int(absent["second_absent"]), 1)

    def test_a_pc_held_video_does_not_block_the_later_passes(self) -> None:
        held = self._video("pc.mp4", "pc")
        ready = self._video("xong.mp4", "done")
        self.assertEqual(offer_second_pass(self.db), ready)
        self.assertEqual(held, held)

    def test_feeder_stays_one_video_at_a_time(self) -> None:
        previous = os.environ.get("CONTROL_VIDEO_FEEDERS")
        os.environ["CONTROL_VIDEO_FEEDERS"] = "4"
        try:
            self.assertEqual(feeder_count(), 1)
        finally:
            if previous is None:
                os.environ.pop("CONTROL_VIDEO_FEEDERS", None)
            else:
                os.environ["CONTROL_VIDEO_FEEDERS"] = previous

    def test_a_reread_keeps_the_previous_pass(self) -> None:
        video_id = self._video("giu.mp4", "running")
        self.assertTrue(finish(self.db, video_id, Table(rows=[Row("0901111222", "An", "@an")])))
        with connect(self.db) as conn:
            conn.execute("UPDATE videos SET status = 'running', check_pass = 0 WHERE id = ?", (video_id,))
        self.assertTrue(finish(self.db, video_id, Table(rows=[Row("0901111222", "An Bình", "@an")])))
        saved = video_pass_reads(self.db, video_id)
        self.assertEqual(saved["counts"]["1"], 1)
        earlier = [item for item in saved["items"] if item["earlier"]]
        self.assertEqual([item["name"] for item in earlier], ["An"])

    def test_a_reread_drops_saved_rows_this_video_no_longer_sees(self) -> None:
        video_id = self._video("lai.mp4", "running")
        self.assertTrue(
            finish(
                self.db,
                video_id,
                Table(rows=[Row("0901111222", "An", "@an"), Row("0913333444", "Binh", "@binh")]),
            )
        )
        with connect(self.db) as conn:
            conn.execute(
                "UPDATE videos SET status = 'running', check_pass = 0 WHERE id = ?",
                (video_id,),
            )
        self.assertTrue(finish(self.db, video_id, Table(rows=[Row("0901111222", "An", "@an")])))
        with connect(self.db) as conn:
            phones = [str(row["phone"]) for row in conn.execute("SELECT phone FROM results ORDER BY phone")]
        self.assertEqual(phones, ["0901111222"])

    def test_direction_three_keeps_lattice_when_fresh_waits(self) -> None:
        third = self._video("h3.mp4", "running", check_pass=PASS_THIRD, second_done=1)
        self._video("moi.mp4", "queued")
        base = Table(rows=[Row("0901111222", "An", "@an")])
        path = Path(self._tmp.name) / "h3.mp4"

        def _scan(_paths) -> tuple[Table, list]:
            return base, []

        class _Progress:
            def update(self, *_args, **_kwargs) -> None:
                return None

        def _room(_need: int) -> None:
            return None

        with patch("control_plane.video_worker.gap_times", return_value=[0.5]):
            with self.assertRaises(YieldToFresh):
                _direction_three(self.db, _scan, path, base, [], _Progress(), _room, third)


if __name__ == "__main__":
    unittest.main()
