import unittest

from control_plane.desk_parse import parse_desk_line, parse_desk_paste


class DeskParseTest(unittest.TestCase):
    def test_tab_separated(self) -> None:
        row = parse_desk_line("0912345678\tNguyen Van A\tNuoc mam\t85000")
        self.assertEqual(row, ("0912345678", "Nguyen Van A", "Nuoc mam", "85.000"))

    def test_comma_separated(self) -> None:
        row = parse_desk_line("0987654321, Tran Thi B, Mam ruoc, 45.000")
        self.assertIsNotNone(row)
        assert row is not None
        self.assertEqual(row[0], "0987654321")

    def test_paste_skips_bad_lines(self) -> None:
        text = "not enough\n0911111111\tA\tSP\t10000\n"
        rows = parse_desk_paste(text)
        self.assertEqual(len(rows), 1)


if __name__ == "__main__":
    unittest.main()