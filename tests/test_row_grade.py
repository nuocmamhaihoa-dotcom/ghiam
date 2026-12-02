"""Độ chắc của một dòng đọc được."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from control_plane.row_grade import grade_row, phone_sure, recent_grades, username_sure
from control_plane.video_store import connect, init_db


class GradeRowTests(unittest.TestCase):
    def test_full_row_is_sure(self) -> None:
        kind, reason = grade_row("0901 111 222", "Nguyễn An", "@an.tiktok")
        self.assertEqual(kind, "sure")
        self.assertEqual(reason, "")

    def test_international_phone_is_sure(self) -> None:
        self.assertTrue(phone_sure("84901111222"))

    def test_short_phone_is_weak(self) -> None:
        kind, reason = grade_row("12345", "Nguyễn An", "@an.tiktok")
        self.assertEqual(kind, "weak")
        self.assertIn("Số không đủ 10 số", reason)

    def test_username_without_at_is_weak(self) -> None:
        self.assertFalse(username_sure("binh99"))
        kind, reason = grade_row("0901111222", "Trần Bình", "binh99")
        self.assertEqual(kind, "weak")
        self.assertIn("@id lệch", reason)

    def test_missing_name_is_thin(self) -> None:
        kind, reason = grade_row("0901111222", "", "@binh99")
        self.assertEqual(kind, "thin")
        self.assertIn("Thiếu tên", reason)

    def test_digit_name_is_weak(self) -> None:
        kind, reason = grade_row("0901111222", "12", "@binh99")
        self.assertEqual(kind, "weak")
        self.assertIn("Tên không có chữ", reason)


class RecentGradeTests(unittest.TestCase):
    def test_recent_sample_counts_and_phone_clash(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / "videos.db"
            init_db(db)
            with connect(db) as conn:
                conn.execute(
                    """
                    INSERT INTO results (phone, name, username, username_key, bucket, video_id, created_at)
                    VALUES
                      ('0901111222', 'Nguyễn An', '@an.tiktok', '@an.tiktok', 1, 1, '2026-12-01T00:00:00+00:00'),
                      ('123', 'Trần Bình', '@binh99', '@binh99', 1, 1, '2026-12-01T00:01:00+00:00'),
                      ('0901 111 222', 'Nguyễn An', '@khac.id', '@khac.id', 1, 1, '2026-12-01T00:02:00+00:00')
                    """
                )
            body = recent_grades(db, limit=10)
        self.assertEqual(body["sample"], 3)
        self.assertEqual(body["sure"], 2)
        self.assertEqual(body["weak"], 1)
        self.assertEqual(body["thin"], 0)
        weak_rows = body["weak_rows"]
        self.assertIsInstance(weak_rows, list)
        assert isinstance(weak_rows, list)
        self.assertEqual(len(weak_rows), 1)
        clashes = body["clashes"]
        self.assertIsInstance(clashes, list)
        assert isinstance(clashes, list)
        self.assertEqual(len(clashes), 1)
        self.assertIn("đọc lệch", str(body["advice"]))
        self.assertIn("hơn một @id", str(body["advice"]))

    def test_every_weak_row_in_the_sample_is_returned(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / "videos.db"
            init_db(db)
            with connect(db) as conn:
                conn.executemany(
                    """
                    INSERT INTO results (phone, name, username, username_key, bucket, video_id, created_at)
                    VALUES (?, 'Nguyễn An', ?, ?, 1, 1, '2026-12-01T00:00:00+00:00')
                    """,
                    [(str(index), f"@khach{index}", f"@khach{index}") for index in range(8)],
                )
            body = recent_grades(db, limit=20)
        weak_rows = body["weak_rows"]
        self.assertIsInstance(weak_rows, list)
        assert isinstance(weak_rows, list)
        self.assertEqual(body["weak"], 8)
        self.assertEqual(len(weak_rows), 8)


if __name__ == "__main__":
    unittest.main()
