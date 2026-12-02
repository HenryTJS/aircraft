"""In-memory, append-only online sessions.

The hot path is deterministic: frames in, state out.  No LLM, no final
``n_f``, no full-life ``t85`` and no total-hit denominator.  A session can
only report what it has already ingested.
"""

from __future__ import annotations

import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from web import asof, source as raw_source


@dataclass
class Session:
    gid: str
    session_id: str = field(default_factory=lambda: uuid.uuid4().hex[:16])
    created_at: float = field(default_factory=time.time)
    dataset: str = ""
    resolution: str = ""
    source: str = ""
    cycle_quality: str = ""
    cycle_note: str = ""
    axis: str = "cycle"
    kind: str = "hits"
    paused: bool = False
    last_cycle: float | None = None
    cum_hits: float = 0.0
    cum_energy: float = 0.0
    n_frames: int = 0
    last_hits: float = 0.0
    last_energy: float = 0.0
    last_ce_log: float | None = None
    pzt: dict[str, float] | None = None
    recent_hits: deque[float] = field(default_factory=lambda: deque(maxlen=30))
    events: "deque[dict[str, Any]]" = field(default_factory=lambda: deque(maxlen=2000))
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    subscribers: list["queue.Queue[dict[str, Any]]"] = field(
        default_factory=list, repr=False
    )
    _raw: Any = field(default=None, repr=False)

    def _emit(self, event: dict[str, Any]) -> None:
        self.events.append(event)
        for q in list(self.subscribers):
            try:
                q.put_nowait(event)
            except Exception:
                pass

    def snapshot(self) -> dict[str, Any]:
        rate = self.recent_hits[-1] * 3600.0 if self.recent_hits else 0.0
        recent_med = (
            float(np.median(self.recent_hits)) * 3600.0 if self.recent_hits else 0.0
        )
        age = None
        if self.pzt is not None and self.last_cycle is not None:
            age = max(0.0, self.last_cycle - float(self.pzt["cycle"]))
        return {
            "session": self.session_id,
            "gid": self.gid,
            "dataset": self.dataset,
            "resolution": self.resolution,
            "source": self.source,
            "cycle_quality": self.cycle_quality,
            "cycle_note": self.cycle_note,
            "axis": self.axis,
            "kind": self.kind,
            "paused": self.paused,
            "asof": {
                "cycle": self.last_cycle,
                "cum_hits": self.cum_hits,
                "cum_energy": self.cum_energy,
                "n_frames": self.n_frames,
            },
            "state": {
                "last_hits": self.last_hits,
                "hit_rate_h": rate,
                "recent_median_rate_h": recent_med,
                "last_energy": self.last_energy,
                "last_ce_log": self.last_ce_log,
                "pzt": self.pzt,
                "pzt_age_cycles": age,
            },
            "boundary": {
                "axis": self.axis,
                "t85_available": False,
                "contains_future": False,
                "reason": (
                    self.cycle_note
                    if self._raw is not None
                    else "append-only prefix; no final n_f and no full-life t_x"
                ),
            },
        }

    def ingest(self, frames: list[dict[str, Any]]) -> dict[str, Any]:
        if self.paused:
            raise ValueError("session is paused")

        # Validate the whole batch before mutating state.  A bad frame must
        # not leave the session half-ingested.
        parsed: list[dict[str, Any]] = []
        check_cycle = self.last_cycle
        for f in frames:
            cycle = float(f["cycle"])
            hits = float(f["hits"])
            energy = float(f.get("energy") or 0.0)
            if hits < 0 or energy < 0:
                raise ValueError("hits and energy must be non-negative")
            if check_cycle is not None and cycle <= check_cycle:
                raise ValueError(
                    "frames must be strictly increasing in cycle; "
                    f"got {cycle} after {check_cycle}"
                )
            pzt = f.get("pzt")
            if pzt is not None:
                pzt = {
                    "cycle": float(pzt["cycle"]),
                    "D": float(pzt["D"]),
                    "tof_drift_us": float(pzt.get("tof_drift_us", 0.0)),
                }
            parsed.append(
                {
                    "cycle": cycle,
                    "hits": hits,
                    "energy": energy,
                    "ce_log": f.get("ce_log"),
                    "pzt": pzt,
                }
            )
            check_cycle = cycle

        with self.lock:
            accepted = 0
            for f in parsed:
                cycle = f["cycle"]
                hits = f["hits"]
                if self.last_cycle is not None:
                    gap = cycle - self.last_cycle
                    if gap > 2.0:
                        self._emit(
                            {"type": "data_gap", "cycle": cycle, "gap_cycles": gap}
                        )

                self.last_cycle = cycle
                self.last_hits = hits
                self.last_energy = f["energy"]
                self.last_ce_log = f.get("ce_log")
                self.cum_hits += hits
                self.cum_energy += f["energy"]
                self.n_frames += 1
                self.recent_hits.append(hits)
                accepted += 1

                pzt = f["pzt"]
                if pzt is not None:
                    self.pzt = dict(pzt)
                    self._emit(
                        {"type": "pzt_update", "cycle": cycle, "pzt": dict(self.pzt)}
                    )

                if len(self.recent_hits) >= 10:
                    med = float(np.median(self.recent_hits))
                    if med > 0 and hits > 4.0 * med:
                        self._emit(
                            {
                                "type": "rate_spike",
                                "cycle": cycle,
                                "hits": hits,
                                "median_hits": med,
                            }
                        )

            snap = self.snapshot()
            self._emit({"type": "state", "state": snap})
            return {"accepted": accepted, **snap, "events": list(self.events)[-20:]}

    def reset(self) -> dict[str, Any]:
        with self.lock:
            if self._raw is not None:
                self._raw.close()
                self._raw = raw_source.make_source(self.gid, follow=True)
            self.last_cycle = None
            self.cum_hits = 0.0
            self.cum_energy = 0.0
            self.n_frames = 0
            self.last_hits = 0.0
            self.last_energy = 0.0
            self.last_ce_log = None
            self.pzt = None
            self.recent_hits.clear()
            self.events.clear()
            self.paused = False
            snap = self.snapshot()
            self._emit({"type": "state", "state": snap})
            return snap

    def set_paused(self, paused: bool) -> dict[str, Any]:
        with self.lock:
            self.paused = paused
            return self.snapshot()

    def advance_to(self, cycle: float) -> dict[str, Any]:
        """Append every prefix row in ``(last_cycle, cycle]``.

        The session never asks the prefix for rows after the requested cycle.
        At most one PZT state is attached per unchanged PZT index, so a long
        catch-up does not emit thousands of duplicate pzt_update events.
        """
        if self._raw is not None:
            raise ValueError("raw session advances with /source, not /advance")
        rows = asof.frames_until(self.gid, float(cycle), self.last_cycle)
        if not rows:
            snap = self.snapshot()
            return {"accepted": 0, **snap, "events": list(self.events)[-20:]}
        return self.ingest(rows)

    def advance_raw(self, limit: int = 600) -> dict[str, Any]:
        """Pull at most ``limit`` one-second rows from the raw DTA source."""
        if self._raw is None:
            raise ValueError("session is not backed by a raw source")
        if self.paused:
            raise ValueError("session is paused")
        rows = self._raw.read(limit)
        if not rows:
            snap = self.snapshot()
            return {"accepted": 0, **snap, "events": list(self.events)[-20:]}
        return self.ingest(rows)

    def subscribe(self) -> "queue.Queue[dict[str, Any]]":
        import queue

        q: "queue.Queue[dict[str, Any]]" = queue.Queue(maxsize=500)
        with self.lock:
            self.subscribers.append(q)
        return q

    def unsubscribe(self, q: "queue.Queue[dict[str, Any]]") -> None:
        with self.lock:
            if q in self.subscribers:
                self.subscribers.remove(q)


SESSIONS: dict[str, Session] = {}
SESSIONS_LOCK = threading.Lock()
SUPPORTED = frozenset(asof.SUPPORTED)


def create(gid: str = "L1-13") -> Session:
    try:
        meta = asof.describe(gid)
    except KeyError:
        raise ValueError(f"session not supported for {gid}") from None
    with SESSIONS_LOCK:
        s = Session(
            gid=meta["gid"],
            dataset=meta["dataset"],
            resolution=meta["resolution"],
            source=meta["source"],
            cycle_quality=meta["cycle_quality"],
            cycle_note=meta["cycle_note"],
            kind=meta["kind"],
        )
        SESSIONS[s.session_id] = s
    return s


def create_raw(gid: str = "L1-13") -> Session:
    """Create a session backed by a raw L1 DTA or a main CSV stream."""
    try:
        meta = raw_source.source_meta(gid, follow=True)
    except KeyError:
        raise ValueError("raw sessions are only available for L1 C3/C4 or main") from None
    with SESSIONS_LOCK:
        s = Session(
            gid=meta["gid"],
            dataset=meta["dataset"],
            resolution=meta["resolution"],
            source=meta["source"],
            cycle_quality=meta["cycle_quality"],
            cycle_note=meta["cycle_note"],
            axis=meta["axis"],
            kind=meta["kind"],
            _raw=raw_source.make_source(gid, follow=True),
        )
        SESSIONS[s.session_id] = s
    return s


def get(session_id: str) -> Session:
    s = SESSIONS.get(session_id)
    if s is None:
        raise KeyError(session_id)
    return s


def answer(session: Session, question: str) -> dict[str, Any]:
    snap = session.snapshot()
    state = snap["state"]
    st = state["pzt"]
    cycle = snap["asof"]["cycle"]
    parts = ["当前 cycle 尚未开始" if cycle is None else f"当前 cycle {cycle:.2f}"]
    if session.kind == "energy":
        parts.extend([
            f"累计能量 {snap['asof']['cum_energy']:.2f}",
            f"本窗能量 {state['last_energy']:.2f}",
        ])
        if state.get("last_ce_log") is not None:
            parts.append(f"CElog {state['last_ce_log']:.2f}")
    else:
        parts.extend([
            f"累计 hits {snap['asof']['cum_hits']:.0f}",
            f"本帧 hits {state['last_hits']:.0f}",
            f"速率 {state['hit_rate_h']:.0f}/h",
        ])
    if st is None:
        parts.append("尚无 PZT 状态")
    else:
        parts.append(
            "PZT D %.3f，ΔTOF %.2f µs，距当前 %.1f cycle"
            % (st["D"], st["tof_drift_us"], state["pzt_age_cycles"] or 0.0)
        )

    q = (question or "").strip()
    asked_future = any(
        k in q.lower()
        for k in ("t85", "t50", "剩余寿命", "rul", "什么时候", "预测", "失效")
    )
    if asked_future:
        text = (
            "；".join(parts)
            + "。在线会话只维护已喂入的前缀，不能给出 t85、t50 或剩余寿命。"
        )
        return {
            "status": "ok",
            "answer": text,
            "session": snap,
            "boundary": snap["boundary"],
        }

    if "pzt" in q.lower() or "导波" in q:
        text = "；".join(parts) + "。"
    else:
        text = "；".join(parts) + "。"
    return {"status": "ok", "answer": text, "session": snap, "boundary": snap["boundary"]}
