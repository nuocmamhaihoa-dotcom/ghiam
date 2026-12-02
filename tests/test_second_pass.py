"""Hướng 2 đọc lại video đã xong, sau hướng 1, và không đụng dòng đã lưu."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from doc_video.video import SECOND_PHASE, _ffmpeg_command
from control_plane.screen_table import Review, Row, Table, Unopened
from control_plane.video_store import (
    PASS_SECOND,
    abandon_second_pass,
    claim,
    claim_pc,
    connect,
    finish,
    init_db,
    offer_second_pass,
    queue_order,
)


class FrameCommandTests(unittest.TestCase):
    def test_direction_one_keeps_two_frames_and_the_same_quality(self) -> None:
        command = _ffmpeg_command(Path("a.mp4"), Path("f_%06d.jpg"), 2.0)
        self.assertIn("fps=2.0", command)
        self.assertEqual(command[command.index("-q:v") + 1], "2")
        self.assertNotIn("trim=start=0.250", " ".join(command))

    def test_direction_two_shifts_half_a_frame_at_the_same_rate(self) -> None:
        command = _ffmpeg_command(Path("a.mp4"), Path("f_%06d.jpg"), 2.0, phase=SECOND_PHASE)
        joined = " ".join(command)
        self.assertIn("trim=start=0.250", joined)
        self.assertIn("fps=2.0", joined)
        self.assertEqual(command[command.index("-q:v") + 1], "2")


class SecondPassTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db = Path(self._tmp.name) / "video.db"
        init_db(self.db)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _video(self, name: str, status: str, check_pass: int = 0, second_done: int = 0) -> int:
        path = Path(self._tmp.name) / name
        path.write_bytes(b"video")
        with connect(self.db) as conn:
            conn.execute(
                """
                INSERT INTO videos (
                  name, size_bytes, sha256, path, status, created_at, check_pass, second_done
                ) VALUES (?, 5, ?, ?, ?, '2026-12-01T00:00:00+00:00', ?, ?)
                """,
                (name, name, str(path), status, check_pass, second_done),
            )
            row = conn.execute("SELECT last_insert_rowid() AS id").fetchone()
        return int(row["id"])

    def test_second_pass_waits_while_a_new_video_is_waiting(self) -> None:
        done = self._video("cu.mp4", "done")
        self._video("moi.mp4", "queued")
        self.assertIsNone(offer_second_pass(self.db))
        self.assertEqual(queue_order(self.db), [self._id("moi.mp4")])
        with connect(self.db) as conn:
            row = conn.execute("SELECT status, check_pass FROM videos WHERE id = ?", (done,)).fetchone()
        self.assertEqual(str(row["status"]), "done")
        self.assertEqual(int(row["check_pass"]), 0)

    def test_second_pass_queues_one_video_when_direction_one_is_idle(self) -> None:
        first = self._video("mot.mp4", "done")
        second = self._video("hai.mp4", "done")
        self.assertEqual(offer_second_pass(self.db), first)
        self.assertIsNone(offer_second_pass(self.db))
        self.assertEqual(queue_order(self.db), [first])
        fresh = self._video("moi.mp4", "queued")
        self.assertEqual(queue_order(self.db), [fresh, first])
        self.assertNotIn(second, queue_order(self.db))

    def test_a_pc_does_not_take_a_second_pass_video(self) -> None:
        caught = self._video("cu.mp4", "queued", check_pass=PASS_SECOND)
        fresh = self._video("moi.mp4", "queued")
        taken = claim_pc(self.db, "PC van phong")
        assert taken is not None
        self.assertEqual(int(taken["id"]), fresh)
        left = claim(self.db, 4)
        assert left is not None
        self.assertEqual(int(left["id"]), caught)
        self.assertEqual(int(left["check"]), PASS_SECOND)

    def test_second_pass_adds_a_missed_phone_and_keeps_the_saved_row(self) -> None:
        video_id = self._video("a.mp4", "done")
        self.assertTrue(
            finish(self.db, video_id, Table(rows=[Row("0901111222", "Nguyễn An", "@an.tiktok")]))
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
                        Row("0901111222", "Tên khác", "@khac"),
                        Row("0913333444", "Trần Bình", "@an.tiktok"),
                        Row("0988888777", "Lê Mới", "@moi.id"),
                    ],
                    unopened=[Unopened("0901111222", "Không ghi đè")],
                    review=[Review("0977777666", "Cần", "Xem", "@xem.id", "lệch tên")],
                ),
            )
        )
        with connect(self.db) as conn:
            rows = conn.execute(
                "SELECT phone, name, username, bucket FROM results ORDER BY id"
            ).fetchall()
            video = conn.execute(
                "SELECT status, check_pass, second_done, phone_count FROM videos WHERE id = ?",
                (video_id,),
            ).fetchone()
        found = {str(row["phone"]): (str(row["name"]), str(row["username"]), int(row["bucket"])) for row in rows}
        self.assertEqual(found["0901111222"], ("Nguyễn An", "@an.tiktok", 1))
        self.assertEqual(found["0913333444"], ("Trần Bình", "", 1))
        self.assertEqual(found["0988888777"], ("Lê Mới", "@moi.id", 1))
        self.assertEqual(found["0977777666"][0], "Cần")
        self.assertEqual(str(video["status"]), "done")
        self.assertEqual(int(video["check_pass"]), 0)
        self.assertEqual(int(video["second_done"]), 1)
        self.assertEqual(int(video["phone_count"]), 1)

    def test_a_failed_second_pass_puts_the_video_back_to_done(self) -> None:
        video_id = self._video("a.mp4", "running", check_pass=PASS_SECOND)
        with connect(self.db) as conn:
            conn.execute(
                "INSERT INTO results (phone, name, username, bucket, video_id, created_at) VALUES ('0901111222', 'Nguyễn An', '@an.tiktok', 1, ?, '2026-12-01T00:00:00+00:00')",
                (video_id,),
            )
            conn.execute("UPDATE videos SET lease = 'phieu' WHERE id = ?", (video_id,))
        self.assertTrue(abandon_second_pass(self.db, video_id, "phieu"))
        with connect(self.db) as conn:
            video = conn.execute(
                "SELECT status, error, second_done, second_tries FROM videos WHERE id = ?",
                (video_id,),
            ).fetchone()
            kept = conn.execute("SELECT name FROM results WHERE video_id = ?", (video_id,)).fetchone()
        self.assertEqual(str(video["status"]), "done")
        self.assertEqual(str(video["error"]), "")
        self.assertEqual(int(video["second_done"]), 0)
        self.assertEqual(int(video["second_tries"]), 1)
        self.assertEqual(str(kept["name"]), "Nguyễn An")

    def _id(self, name: str) -> int:
        with connect(self.db) as conn:
            row = conn.execute("SELECT id FROM videos WHERE name = ?", (name,)).fetchone()
        return int(row["id"])


if __name__ == "__main__":
    unittest.main()
