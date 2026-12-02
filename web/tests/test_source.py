import unittest
from pathlib import Path

import numpy as np

from web.source import RawCsvSource, RawDtaSource

ROOT = Path(__file__).resolve().parents[2]
PREFIX = ROOT / "prefix" / "L1-13_1s.npz"
MAIN_PREFIX = ROOT / "prefix" / "main-016.npz"


class TestRawSource(unittest.TestCase):
    @unittest.skipUnless(PREFIX.exists(), "L1-13 1s prefix not built")
    def test_first_600_frames_match_prefix(self):
        src = RawDtaSource()
        self.addCleanup(src.close)
        rows = []
        while len(rows) < 600:
            rows += src.read(600 - len(rows))
        self.assertEqual(len(rows), 600)
        z = np.load(PREFIX)
        np.testing.assert_allclose(
            [r["cycle"] for r in rows], z["cycle"][:600], rtol=0, atol=1e-9
        )
        np.testing.assert_array_equal(
            [r["hits"] for r in rows], z["frame_hits"][:600]
        )
        self.assertFalse(src.done)

    @unittest.skipUnless(PREFIX.exists(), "L1-13 1s prefix not built")
    def test_follow_source_stays_open_at_eof(self):
        src = RawDtaSource(follow=True)
        self.addCleanup(src.close)
        first = src.read(600)
        second = src.read(600)
        self.assertEqual(len(first), 600)
        self.assertEqual(len(second), 600)
        self.assertFalse(src.done)
        self.assertGreater(second[-1]["cycle"], first[-1]["cycle"])

    @unittest.skipUnless(MAIN_PREFIX.exists(), "main-016 prefix not built")
    def test_main_csv_first_600_rows_match_prefix(self):
        src = RawCsvSource("016", follow=True)
        self.addCleanup(src.close)
        rows = src.read(600)
        self.assertEqual(len(rows), 600)
        z = np.load(MAIN_PREFIX)
        np.testing.assert_allclose(
            [r["cycle"] for r in rows], z["cycle"][:600], rtol=0, atol=1e-9
        )
        np.testing.assert_allclose(
            [r["energy"] for r in rows], z["frame_energy"][:600],
            rtol=0, atol=1e-9
        )
        self.assertFalse(src.done)

    def test_read_limit_does_not_drop_boundary_hit(self):
        src = RawDtaSource()
        self.addCleanup(src.close)
        total = 0
        for _ in range(3):
            rows = src.read(1)
            if not rows:
                break
            total += sum(r["hits"] for r in rows)
        self.assertGreater(total, 0)


if __name__ == "__main__":
    unittest.main()
