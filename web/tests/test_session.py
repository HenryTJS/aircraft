import unittest

from fastapi.testclient import TestClient

from web.app import app


class TestSession(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)

    def _new(self, gid="L1-13"):
        r = self.client.post("/api/sessions", json={"gid": gid})
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()["session"]

    def _frames(self, sid, cycles, hits=None, pzt=None):
        hits = hits or [10.0] * len(cycles)
        body = {
            "frames": [
                {"cycle": c, "hits": h, "pzt": pzt if i == len(cycles) - 1 else None}
                for i, (c, h) in enumerate(zip(cycles, hits))
            ]
        }
        return self.client.post(f"/api/sessions/{sid}/frames", json=body)

    def test_create_and_ingest(self):
        sid = self._new()
        r = self._frames(sid, [1.0, 2.0, 3.0], [10.0, 20.0, 30.0])
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(body["accepted"], 3)
        self.assertEqual(body["asof"]["cum_hits"], 60.0)
        self.assertEqual(body["asof"]["cycle"], 3.0)
        self.assertEqual(body["state"]["last_hits"], 30.0)
        self.assertNotIn("t85_pct", body)
        self.assertNotIn("n_f", body)

    def test_rejects_out_of_order_atomically(self):
        sid = self._new()
        self.assertEqual(self._frames(sid, [1.0, 2.0], [5.0, 5.0]).status_code, 200)
        r = self._frames(sid, [3.0, 2.5], [7.0, 7.0])
        self.assertEqual(r.status_code, 409)
        state = self.client.get(f"/api/sessions/{sid}").json()
        self.assertEqual(state["asof"]["cycle"], 2.0)
        self.assertEqual(state["asof"]["cum_hits"], 10.0)
        self.assertEqual(state["asof"]["n_frames"], 2)

    def test_pause_resume_reset(self):
        sid = self._new()
        self.assertEqual(self._frames(sid, [1.0], [5.0]).status_code, 200)
        self.assertEqual(self.client.post(f"/api/sessions/{sid}/pause").status_code, 200)
        self.assertEqual(self._frames(sid, [2.0], [5.0]).status_code, 409)
        self.assertEqual(self.client.post(f"/api/sessions/{sid}/resume").status_code, 200)
        self.assertEqual(self._frames(sid, [2.0], [5.0]).status_code, 200)
        self.client.post(f"/api/sessions/{sid}/reset")
        state = self.client.get(f"/api/sessions/{sid}").json()
        self.assertIsNone(state["asof"]["cycle"])
        self.assertEqual(state["asof"]["n_frames"], 0)

    def test_pzt_age_and_answer(self):
        sid = self._new()
        pzt = {"cycle": 1.0, "D": 0.036, "tof_drift_us": 2.75}
        self._frames(sid, [1.0, 2.0, 10.0], [10.0, 10.0, 10.0], pzt=pzt)
        state = self.client.get(f"/api/sessions/{sid}").json()
        self.assertEqual(state["state"]["pzt"]["D"], 0.036)
        self.assertAlmostEqual(state["state"]["pzt_age_cycles"], 9.0)
        r = self.client.post(
            f"/api/sessions/{sid}/ask", json={"question": "现在状态怎么样"}
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIn("当前 cycle", r.json()["answer"])
        self.assertIn("PZT", r.json()["answer"])

    def test_answer_does_not_invent_t85(self):
        sid = self._new()
        self._frames(sid, [1.0, 2.0], [10.0, 12.0])
        r = self.client.post(
            f"/api/sessions/{sid}/ask", json={"question": "t85 是多少"}
        )
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertIn("不能给出 t85", body["answer"])
        self.assertFalse(body["session"]["boundary"]["t85_available"])
        self.assertNotIn("t85_pct", body)

    def test_unknown_session_and_gid(self):
        self.assertEqual(self.client.get("/api/sessions/nope").status_code, 404)
        self.assertEqual(
            self.client.post("/api/sessions", json={"gid": "L1-99"}).status_code,
            400,
        )

    def test_main_session_uses_energy_axis(self):
        sid = self._new("016")
        r = self.client.post(f"/api/sessions/{sid}/advance", json={"cycle": 10.0})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(body["gid"], "main-016")
        self.assertEqual(body["resolution"], "window-0.1s")
        self.assertEqual(body["kind"], "energy")
        self.assertGreater(body["state"]["last_energy"], 0.0)
        self.assertEqual(body["accepted"], 21)
        self.assertNotIn("t85_pct", body)

    def test_c3_session_advances_from_prefix(self):
        sid = self._new("L1-06")
        r = self.client.post(f"/api/sessions/{sid}/advance", json={"cycle": 10.0})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(body["resolution"], "frame-1s")
        self.assertEqual(body["kind"], "hits")
        self.assertGreater(body["asof"]["cum_hits"], 0)
        self.assertNotIn("n_f", body)

    def test_c1_c2_sessions_advance(self):
        for gid, cycle in (("L1-03", 100000.0), ("L1-49", 10000.0)):
            sid = self._new(gid)
            r = self.client.post(
                f"/api/sessions/{sid}/advance", json={"cycle": cycle}
            )
            self.assertEqual(r.status_code, 200, r.text)
            body = r.json()
            self.assertEqual(body["resolution"], "frame-1s")
            self.assertEqual(body["kind"], "hits")
            self.assertGreater(body["asof"]["cum_hits"], 0)
            self.assertNotIn("n_f", body)

    def test_raw_source_session(self):
        r = self.client.post(
            "/api/sessions", json={"gid": "L1-13", "source": "raw"}
        )
        self.assertEqual(r.status_code, 201, r.text)
        sid = r.json()["session"]
        r = self.client.post(f"/api/sessions/{sid}/source", json={"frames": 5})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(body["resolution"], "frame-1s-raw")
        self.assertEqual(body["axis"], "time-approx-cycle")
        self.assertEqual(body["accepted"], 5)
        self.assertGreater(body["asof"]["cum_hits"], 0)
        self.assertNotIn("t85_pct", body)
        self.assertNotIn("n_f", body)
        self.assertEqual(
            self.client.post(
                f"/api/sessions/{sid}/advance", json={"cycle": 100.0}
            ).status_code,
            409,
        )

    def test_raw_source_c3_multi_file(self):
        r = self.client.post(
            "/api/sessions", json={"gid": "L1-25", "source": "raw"}
        )
        self.assertEqual(r.status_code, 201, r.text)
        sid = r.json()["session"]
        r = self.client.post(f"/api/sessions/{sid}/source", json={"frames": 3})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(body["resolution"], "frame-1s-raw")
        self.assertEqual(body["accepted"], 3)
        self.assertGreater(body["asof"]["cum_hits"], 0)
        self.assertEqual(body["axis"], "time-approx-cycle")

    def test_main_raw_csv_session(self):
        r = self.client.post(
            "/api/sessions", json={"gid": "016", "source": "raw"}
        )
        self.assertEqual(r.status_code, 201, r.text)
        sid = r.json()["session"]
        r = self.client.post(f"/api/sessions/{sid}/source", json={"frames": 5})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(body["resolution"], "window-0.1s-raw")
        self.assertEqual(body["kind"], "energy")
        self.assertEqual(body["accepted"], 5)
        self.assertGreater(body["asof"]["cum_energy"], 0.0)
        self.assertNotIn("t85_pct", body)
        self.assertNotIn("n_f", body)

    def test_duplicate_zero_cycle_is_merged(self):
        # L1-14 has 961 rows at cycle 0 before the first load burst.  The
        # advance path must merge them into one strictly increasing frame,
        # preserving the total hits.
        sid = self._new("L1-14")
        r = self.client.post(f"/api/sessions/{sid}/advance", json={"cycle": 0.0})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(body["accepted"], 1)
        self.assertEqual(body["asof"]["n_frames"], 1)
        self.assertGreater(body["asof"]["cum_hits"], 1000.0)


if __name__ == "__main__":
    unittest.main()
