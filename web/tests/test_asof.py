# -*- coding: utf-8 -*-
"""As-of prefix tests.

The point of these tests is the negative claim: a query at cycle X must not
change when the prefix file still contains later rows.  The response must also
not expose ``t85`` or ``n_f``.
"""
import json
import unittest

import numpy as np
from fastapi.testclient import TestClient

from web.app import app
from web.asof import PREFIX, state_from_prefix
from web.main_online import life_from_prefix


def _load_prefix(gid="L1-13"):
    return {k: np.asarray(v) for k, v in np.load(PREFIX / f"{gid}.npz", allow_pickle=True).items()}


class TestAsOf(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)

    def test_returns_prefix_only(self):
        r = self.client.get("/api/asof", params={"gid": "L1-13", "cycle": 50000})
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(body["status"], "ok")
        self.assertLessEqual(body["state"]["cycle"], 50000)
        self.assertFalse(body["boundary"]["contains_future"])
        self.assertFalse(body["boundary"]["t85_available"])
        self.assertNotIn("t85_pct", body)
        self.assertNotIn("n_f", body)

    def test_monotonic_prefix(self):
        vals = []
        for cycle in (50000, 100000, 200000):
            r = self.client.get("/api/asof", params={"gid": "L1-13", "cycle": cycle})
            self.assertEqual(r.status_code, 200)
            vals.append(r.json()["state"])
        self.assertLessEqual(vals[0]["cum_hits"], vals[1]["cum_hits"])
        self.assertLessEqual(vals[1]["cum_hits"], vals[2]["cum_hits"])
        self.assertLessEqual(vals[0]["cycle"], vals[1]["cycle"])
        self.assertLessEqual(vals[1]["cycle"], vals[2]["cycle"])

    def test_future_invariance(self):
        full = _load_prefix()
        cut_cycle = 100000.0
        cut = {
            k: v[: int(np.searchsorted(full["cycle"], cut_cycle, side="right"))]
            for k, v in full.items()
            if isinstance(v, np.ndarray) and v.ndim == 1 and len(v) == len(full["cycle"])
        }
        # PZT arrays have their own length; keep only states at or before the cut.
        for key in ("pzt_cycle", "pzt_d", "pzt_tof_drift"):
            arr = full[key]
            cut[key] = arr[: int(np.searchsorted(arr, cut_cycle, side="right"))]
        cut["gid"] = full["gid"]
        cut["frame_s"] = full["frame_s"]
        a = state_from_prefix(full, cycle=cut_cycle)
        b = state_from_prefix(cut, cycle=cut_cycle)
        self.assertEqual(a["state"], b["state"])
        self.assertEqual(a["pzt"], b["pzt"])
        self.assertEqual(a["asof"], b["asof"])

    def test_main_prefix_only(self):
        r = self.client.get("/api/asof", params={"gid": "016", "cycle": 10000})
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(body["gid"], "main-016")
        self.assertEqual(body["dataset"], "main")
        self.assertLessEqual(body["state"]["cycle"], 10000)
        self.assertIn("cum_energy", body["state"])
        self.assertIn("ce_log", body["state"])
        self.assertFalse(body["boundary"]["contains_future"])
        self.assertFalse(body["boundary"]["t85_available"])
        self.assertNotIn("t85_pct", body)
        self.assertNotIn("n_f", body)
        self.assertIsNone(body["pzt"])

    def test_main_beyond_prefix_is_flagged(self):
        r = self.client.get(
            "/api/asof", params={"gid": "016", "cycle": 20000})
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertTrue(body["boundary"]["beyond_prefix"])
        self.assertLessEqual(body["state"]["cycle"], 20000)
        self.assertAlmostEqual(body["boundary"]["prefix_end_s"], 3144.1, places=3)

    def test_main_future_invariance(self):
        full = _load_prefix("main-016")
        cut_cycle = 12000.0
        cut = {
            k: v[: int(np.searchsorted(full["cycle"], cut_cycle, side="right"))]
            for k, v in full.items()
            if isinstance(v, np.ndarray) and v.ndim == 1 and len(v) == len(full["cycle"])
        }
        for key in ("gid", "dataset", "n_windows", "window_s", "load_hz", "source"):
            cut[key] = full[key]
        a = state_from_prefix(full, cycle=cut_cycle)
        b = state_from_prefix(cut, cycle=cut_cycle)
        self.assertEqual(a["state"], b["state"])
        self.assertEqual(a["asof"], b["asof"])
        self.assertEqual(a["gid"], "main-016")

    def test_any_l1_c2_1s_prefix(self):
        r = self.client.get("/api/asof", params={"gid": "L1-49", "cycle": 10000})
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(body["gid"], "L1-49")
        self.assertEqual(body["resolution"], "frame-1s")
        self.assertLessEqual(body["state"]["cycle"], 10000)
        self.assertIn("cum_hits", body["state"])
        self.assertNotIn("t85_pct", body)
        self.assertNotIn("n_f", body)

    def test_any_l1_c1_1s_prefix(self):
        r = self.client.get("/api/asof", params={"gid": "L1-03", "cycle": 50000})
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(body["gid"], "L1-03")
        self.assertEqual(body["resolution"], "frame-1s")
        self.assertIn("cum_hits", body["state"])
        self.assertLessEqual(body["state"]["cycle"], 50000)

    def test_any_main_prefix(self):
        r = self.client.get("/api/asof", params={"gid": "main-003", "cycle": 10000})
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(body["gid"], "main-003")
        self.assertEqual(body["dataset"], "main")
        self.assertIn("ce_log", body["state"])
        self.assertNotIn("life", body)

    def test_registry_counts(self):
        import json

        registry = json.loads((PREFIX / "registry.json").read_text(encoding="utf-8"))
        self.assertEqual(len(registry), 53)
        self.assertEqual(sum(1 for e in registry if e["dataset"] == "L1"), 29)
        self.assertEqual(sum(1 for e in registry if e["dataset"] == "main"), 24)

    def test_main_life_warmup(self):
        r = self.client.get(
            "/api/asof", params={"gid": "016", "cycle": 0, "life": "true"}
        )
        self.assertEqual(r.status_code, 200)
        life = r.json()["life"]
        self.assertIsNone(life["life_pct"])
        self.assertEqual(life["n_windows"], 1)
        self.assertIn("WARMUP", life["status"][0])

    def test_main_life_prefix(self):
        r = self.client.get(
            "/api/asof", params={"gid": "016", "cycle": 10000, "life": "true"}
        )
        self.assertEqual(r.status_code, 200)
        body = r.json()
        life = body["life"]
        self.assertGreater(life["life_pct"], 0)
        self.assertLessEqual(life["life_pct"], 100)
        self.assertLessEqual(life["bayes_p05"], life["bayes_p95"])
        self.assertIn("23-specimen leave-one-out", life["basis"])
        self.assertNotIn("t85_pct", body)
        self.assertNotIn("n_f", body)

    def test_main_life_future_invariance(self):
        full = _load_prefix("main-016")
        cut_cycle = 12000.0
        cut = {
            k: v[: int(np.searchsorted(full["cycle"], cut_cycle, side="right"))]
            for k, v in full.items()
            if isinstance(v, np.ndarray) and v.ndim == 1 and len(v) == len(full["cycle"])
        }
        for key in ("gid", "dataset", "n_windows", "window_s", "load_hz", "source"):
            cut[key] = full[key]
        a = life_from_prefix(full, cut_cycle)
        b = life_from_prefix(cut, cut_cycle)
        self.assertEqual(a, b)

    def test_life_only_main(self):
        r = self.client.get(
            "/api/asof", params={"gid": "L1-13", "cycle": 50000, "life": "true"}
        )
        self.assertEqual(r.status_code, 400)

    def test_unknown_gid(self):
        r = self.client.get("/api/asof", params={"gid": "L1-99", "cycle": 1})
        self.assertEqual(r.status_code, 404)

    def test_before_first_frame(self):
        # L1-13's dense 1 s prefix legitimately starts at cycle 0.  Use a
        # block prefix whose first row is later to exercise the 400 branch.
        r = self.client.get("/api/asof", params={"gid": "L1-06", "cycle": 0})
        self.assertEqual(r.status_code, 400)

    def test_l1_13_is_dense_1s(self):
        r = self.client.get("/api/asof", params={"gid": "L1-13", "cycle": 100000})
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(body["resolution"], "frame-1s")
        self.assertIn("dense 1s", body["source"])
        self.assertIn("causal", body["cycle_source"])
        self.assertIn("group-A", body["f_hz_source"])
        self.assertAlmostEqual(body["f_nominal_hz"], 1.126)
        self.assertFalse(body["boundary"]["t85_available"])
        self.assertNotIn("t85_pct", body)
        self.assertNotIn("n_f", body)

    def test_c3_c4_future_invariance(self):
        gids = (
            "L1-06", "L1-13", "L1-14", "L1-22", "L1-24",
            "L1-25", "L1-27", "L1-29", "L1-30", "L1-31",
            "L1-34", "L1-35", "L1-36", "L1-41", "L1-44",
        )
        for gid in gids:
            full = {k: np.asarray(v) for k, v in np.load(
                PREFIX / f"{gid}_1s.npz", allow_pickle=True).items()}
            q = float(full["cycle"][len(full["cycle"]) // 2])
            k = int(np.searchsorted(full["cycle"], q, side="right"))
            cut = {
                key: (v[:k] if isinstance(v, np.ndarray) and v.ndim == 1
                      and len(v) == len(full["cycle"]) else v)
                for key, v in full.items()
            }
            for key in ("pzt_cycle", "pzt_d", "pzt_tof_drift"):
                cut[key] = full[key][:int(np.searchsorted(full[key], q, side="right"))]
            a = state_from_prefix(full, cycle=q)
            b = state_from_prefix(cut, cycle=q)
            self.assertEqual(a["state"], b["state"], gid)
            self.assertEqual(a["pzt"], b["pzt"], gid)
            self.assertEqual(a["asof"], b["asof"], gid)

    def test_c1_c2_future_invariance(self):
        gids = ("L1-03", "L1-04", "L1-05", "L1-09", "L1-23",
                "L1-49", "L1-50", "L1-51", "L1-52", "L1-54",
                "L1-55", "L1-56", "L1-59", "L1-60")
        for gid in gids:
            full = {k: np.asarray(v) for k, v in np.load(
                PREFIX / f"{gid}_1s.npz", allow_pickle=True).items()}
            q = float(full["cycle"][len(full["cycle"]) // 2])
            k = int(np.searchsorted(full["cycle"], q, side="right"))
            cut = {
                key: (v[:k] if isinstance(v, np.ndarray) and v.ndim == 1
                      and len(v) == len(full["cycle"]) else v)
                for key, v in full.items()
            }
            for key in ("pzt_cycle", "pzt_d", "pzt_tof_drift"):
                arr = np.asarray(full[key])
                cut[key] = arr[:int(np.searchsorted(arr, q, side="right"))]
            a = state_from_prefix(full, cycle=q)
            b = state_from_prefix(cut, cycle=q)
            self.assertEqual(a["state"], b["state"], gid)
            self.assertEqual(a["pzt"], b["pzt"], gid)
            self.assertEqual(a["asof"], b["asof"], gid)

    def test_c3_c4_registry_is_1s(self):
        registry = json.loads((PREFIX / "registry.json").read_text(encoding="utf-8"))
        by_gid = {entry["gid"]: entry for entry in registry}
        gids = [
            "L1-06", "L1-13", "L1-14", "L1-22", "L1-24",
            "L1-25", "L1-27", "L1-29", "L1-30", "L1-31",
            "L1-34", "L1-35", "L1-36", "L1-41", "L1-44",
        ]
        for gid in gids:
            entry = by_gid[gid]
            self.assertEqual(entry["resolution"], "frame-1s")
            self.assertIn(entry["cycle_quality"], ("nominal", "nominal-low", "nominal-unverified"))

        short = by_gid["L1-30"]
        self.assertEqual(short["cycle_quality"], "nominal-unverified")

    def test_c4_api_uses_1s_and_reports_quality(self):
        r = self.client.get("/api/asof", params={"gid": "L1-30", "cycle": 1000})
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(body["resolution"], "frame-1s")
        self.assertEqual(body["cycle_quality"], "nominal-unverified")
        self.assertNotIn("t85_pct", body)
        self.assertNotIn("n_f", body)


if __name__ == "__main__":
    unittest.main()
