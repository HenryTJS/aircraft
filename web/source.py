# -*- coding: utf-8 -*-
"""Incremental raw sources for the online sessions.

``RawDtaSource`` walks Vallen ``.DTA`` message streams from the current file
position and emits one second per row (L1 C3/C4).  ``RawCsvSource`` reads the
already-windowed main-specimen CSV one 0.1 s row at a time and consumes only
``SpectralEnergy``.  Neither is a prefix reader and neither loads a full-test
total.  Their cycle axes are wall-time approximations (seconds times nominal
frequency, or row index times 0.1 s times 5 Hz), so callers must keep them
separate from the load-aware prefix cycle.
"""
from __future__ import annotations

import csv
import glob
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
SHM = Path("D:/shm/l1")
SHM_ROOT = Path("D:/shm")
for _p in (str(SHM), str(SHM_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from ae_dta import _rtot, iter_messages  # noqa: E402

DATA_ROOT = Path("E:/l1")
FRAME_S = 1.0
F_NOMINAL = 1.126

# C3/C4 are the raw-DTA campaigns.  C1/C2 use .pridb; main uses CSV.
RAW_FREQ = {
    "L1-06": 1.126,
    "L1-13": 1.126,
    "L1-14": 1.126,
    "L1-22": 1.0,
    "L1-24": 1.126,
    "L1-25": 1.9,
    "L1-27": 1.9,
    "L1-29": 1.9,
    "L1-30": 1.9,
    "L1-31": 1.9,
    "L1-34": 1.9,
    "L1-35": 1.9,
    "L1-36": 1.9,
    "L1-41": 1.9,
    "L1-44": 1.9,
}
RAW_GIDS = tuple(RAW_FREQ)

MAIN_ROOT = Path("E:/main")
MAIN_GIDS = tuple(
    f"{i:03d}" for i in range(3, 28) if i not in (15,)
)
CSV_WINDOW_S = 0.1
CSV_LOAD_HZ = 5.0
RAW_ALL = RAW_GIDS + MAIN_GIDS


def paths_for(gid: str) -> list[Path]:
    if gid not in RAW_FREQ:
        raise KeyError(gid)
    return sorted(Path(p) for p in glob.glob(str(DATA_ROOT / gid / "AE" / "*.DTA")))


def _file_offsets(paths: list[Path], gid: str) -> list[float]:
    """Absolute seconds for each volume, matching ae_frames.group_frames."""
    try:
        from ae_frames import CLOCK_SHIFT, scan_file_head
        shift = CLOCK_SHIFT.get(gid, 0)
    except Exception:
        scan_file_head = None
        shift = 0
    out: list[float] = []
    for i, p in enumerate(paths):
        off = 1e9 * (i + 1)
        if scan_file_head is not None:
            try:
                _fr, meta = scan_file_head(p)
                base = meta.start_time
                if base is not None:
                    off = base.timestamp() + shift * 86400.0
            except Exception:
                pass
        out.append(float(off))
    return out


class RawDtaSource:
    """A resumable 1 s hit counter over one or more raw ``.DTA`` files.

    ``read(n)`` returns at most ``n`` dense one-second rows.  Rows before the
    first hit are not emitted; gaps after the first hit are filled with zero
    rows so the caller sees a continuous clock.
    """

    def __init__(self, path: Path | None = None, frame_s: float = FRAME_S,
                 f_nominal: float = F_NOMINAL, follow: bool = False,
                 gid: str = "L1-13", paths: list[Path] | None = None):
        self.gid = gid
        if paths is not None:
            self.paths = [Path(p) for p in paths]
        elif path is not None:
            self.paths = [Path(path)]
        else:
            self.paths = paths_for(gid)
        if not self.paths:
            raise FileNotFoundError(f"no .DTA for {gid}")
        self.frame_s = float(frame_s)
        self.f_nominal = float(f_nominal)
        self.follow = bool(follow)
        self._offsets = _file_offsets(self.paths, gid)
        self._index = 0
        self._fh = None
        self._offset = 0.0
        self._cur: int | None = None
        self._origin: int | None = None
        self._hits = 0
        self._pending_idx: int | None = None
        self._pending_hits = 0
        self._done = False
        self._open()

    @classmethod
    def for_gid(cls, gid: str, follow: bool = True) -> "RawDtaSource":
        if gid not in RAW_FREQ:
            raise KeyError(gid)
        return cls(gid=gid, f_nominal=RAW_FREQ[gid], follow=follow)

    def _open(self) -> None:
        self._offset = self._offsets[self._index]
        self._fh = self.paths[self._index].open("rb")

    def _close(self) -> None:
        try:
            if self._fh is not None:
                self._fh.close()
        except Exception:
            pass
        self._fh = None

    def close(self) -> None:
        self._close()

    def _row(self, idx: int) -> dict:
        origin = self._origin if self._origin is not None else idx
        return {
            "cycle": float(idx - origin) * self.frame_s * self.f_nominal,
            "hits": float(self._hits),
            "energy": 0.0,
        }

    def read(self, limit: int = 600) -> list[dict]:
        """Read up to ``limit`` one-second rows from the current offset."""
        if limit <= 0:
            raise ValueError("limit must be positive")
        rows: list[dict] = []
        if self._done:
            return rows

        if self._pending_idx is not None:
            idx = self._pending_idx
            pending_hits = self._pending_hits
            self._pending_idx = None
            self._pending_hits = 0
            while idx > self._cur:
                if len(rows) >= limit:
                    self._pending_idx = idx
                    self._pending_hits = pending_hits
                    return rows
                rows.append(self._row(self._cur))
                self._cur += 1
                self._hits = 0
            self._hits += pending_hits

        while self._fh is not None:
            for _off, _length, mid, payload in iter_messages(self._fh):
                if mid != 1 or len(payload) < 7:
                    continue
                t = self._offset + _rtot(payload[0:6])
                idx = int(t // self.frame_s)
                if self._cur is None:
                    self._cur = idx
                    # Match the 1 s prefix convention, whose first row is one
                    # nominal cycle (not zero) after the first hit second.
                    self._origin = idx - 1
                while idx > self._cur:
                    if len(rows) >= limit:
                        self._pending_idx = idx
                        self._pending_hits = 1
                        return rows
                    rows.append(self._row(self._cur))
                    self._cur += 1
                    self._hits = 0
                self._hits += 1

            # Current volume exhausted.  Move to the next volume if any.
            if self._index + 1 < len(self.paths):
                self._close()
                self._index += 1
                self._open()
                continue
            break

        # EOF of the last volume.  A finite reader flushes the current second
        # and closes.  A follower leaves the current second open: the file may
        # still grow and a second is only complete once a later hit advances
        # the clock.
        if not self.follow:
            if self._cur is not None:
                rows.append(self._row(self._cur))
            self._done = True
            self.close()
        return rows[:limit]

    @property
    def done(self) -> bool:
        return self._done


class RawCsvSource:
    """A resumable 0.1 s energy reader over a main-specimen CSV.

    The CSV is already a windowed feature table.  We keep only
    ``SpectralEnergy``; the source never reads the whole table into memory and
    never derives a full-life ``n_f``.  ``cycle`` is nominal: row index times
    0.1 s times 5 Hz.
    """

    def __init__(self, gid: str = "016", follow: bool = False):
        gid = str(gid).strip().removeprefix("main-")
        if gid not in MAIN_GIDS:
            raise KeyError(gid)
        self.gid = gid
        self.follow = bool(follow)
        self.window_s = CSV_WINDOW_S
        self.f_nominal = CSV_LOAD_HZ
        self.path = MAIN_ROOT / gid / f"{gid}声发射.csv"
        if not self.path.exists():
            raise FileNotFoundError(self.path)
        self._fh = self.path.open("r", encoding="utf-8-sig", newline="")
        self._header = self._fh.readline()
        self._index = 0
        self._cum_energy = 0.0
        self._ce_log = 0.0
        self._done = False
        self._energy_col = self._find_energy_column(self._header)

    @staticmethod
    def _find_energy_column(header: str) -> int:
        cols = next(csv.reader([header]))
        try:
            return cols.index("SpectralEnergy")
        except ValueError as exc:
            raise ValueError("SpectralEnergy column not found") from exc

    def read(self, limit: int = 600) -> list[dict]:
        if limit <= 0:
            raise ValueError("limit must be positive")
        rows: list[dict] = []
        if self._done:
            return rows
        while len(rows) < limit:
            line = self._fh.readline()
            if not line:
                if not self.follow:
                    self._done = True
                    self.close()
                break
            if not line.strip():
                continue
            rec = next(csv.reader([line]))
            if not rec or len(rec) <= self._energy_col:
                continue
            energy = float(rec[self._energy_col])
            cycle = self._index * self.window_s * self.f_nominal
            self._index += 1
            self._cum_energy += energy
            self._ce_log += float(np.log1p(max(energy, 0.0)))
            rows.append({
                "cycle": cycle,
                "hits": 0.0,
                "energy": energy,
                "ce_log": self._ce_log,
            })
        return rows

    def close(self) -> None:
        try:
            if self._fh is not None:
                self._fh.close()
        except Exception:
            pass
        self._fh = None

    @property
    def done(self) -> bool:
        return self._done


def _is_main(gid: str) -> bool:
    return str(gid).strip().removeprefix("main-") in MAIN_GIDS


def make_source(gid: str, follow: bool = True):
    if gid in RAW_FREQ:
        return RawDtaSource.for_gid(gid, follow=follow)
    if _is_main(gid):
        return RawCsvSource(gid, follow=follow)
    raise KeyError(gid)


def source_meta(gid: str = "L1-13", follow: bool = True) -> dict:
    if gid in RAW_FREQ:
        return {
            "gid": gid,
            "dataset": "L1",
            "resolution": "frame-1s-raw",
            "source": "raw .DTA incremental message stream; AE hit count only" +
                      ("; follower keeps file open at EOF" if follow else ""),
            "cycle_quality": "raw-time-nominal",
            "cycle_note": (
                "cycle = elapsed seconds * nominal %.3f Hz; not the load-aware "
                "prefix cycle and not an encoder measurement" % RAW_FREQ[gid]
            ),
            "axis": "time-approx-cycle",
            "kind": "hits",
            "follow": bool(follow),
            "f_nominal_hz": RAW_FREQ[gid],
        }
    if _is_main(gid):
        gid3 = str(gid).strip().removeprefix("main-")
        return {
            "gid": gid3,
            "dataset": "main",
            "resolution": "window-0.1s-raw",
            "source": "raw main CSV incremental rows; SpectralEnergy only" +
                      ("; follower keeps file open at EOF" if follow else ""),
            "cycle_quality": "raw-window-nominal",
            "cycle_note": (
                "cycle = row index * 0.1 s * 5 Hz; nominal 5 Hz, not an "
                "encoder measurement"
            ),
            "axis": "time-approx-cycle",
            "kind": "energy",
            "follow": bool(follow),
            "f_nominal_hz": CSV_LOAD_HZ,
            "window_s": CSV_WINDOW_S,
        }
    raise KeyError(gid)
