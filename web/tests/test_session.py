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


if __name__ == "__main__":
    unittest.main()
