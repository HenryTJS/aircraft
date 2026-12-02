# -*- coding: utf-8 -*-
"""As-of prefix lookup for every registered L1 / main specimen.

The prefix file is a frame or block table.  This module deliberately returns
only values at or before the requested cycle/time.  It has no ``t85`` field and
does not expose the test's final hit total or total energy, so a successful
call cannot leak the end of the experiment through the response.
"""
from __future__ import annotations

import re
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
PREFIX = ROOT / "prefix"

# Discover prefix files at import time.  The main dashboard calls the specimen
# "016"; the canonical online id is "main-016".  L1 ids are case-insensitive.
# A `_1s` file is a higher-resolution alternative, not a separate specimen.
_PREFIX_FILES: dict[str, Path] = {}
for _p in sorted(PREFIX.glob("*.npz")):
    _stem = _p.stem
    if _stem.endswith("_1s"):
        _PREFIX_FILES[_stem[:-3]] = _p
    else:
        _PREFIX_FILES.setdefault(_stem, _p)
SUPPORTED = frozenset(_PREFIX_FILES)

_cache: dict[str, dict[str, np.ndarray]] = {}


def _canonical(gid: str) -> str:
    value = str(gid).strip()
    if re.fullmatch(r"\d{1,3}", value):
        value = f"main-{int(value):03d}"
    if value.lower().startswith("l1-"):
        value = value.upper()
    if value not in _PREFIX_FILES:
        raise KeyError(gid)
    return value


def _load(gid: str) -> dict[str, np.ndarray]:
    canonical = _canonical(gid)
    if canonical not in _cache:
        path = _PREFIX_FILES.get(canonical)
        if path is None or not path.exists():
            raise FileNotFoundError(canonical)
        z = np.load(path, allow_pickle=True)
        _cache[canonical] = {k: np.asarray(z[k]) for k in z.files}
    return _cache[canonical]


def state_from_prefix(prefix: dict, cycle: float | None = None,
                      at_s: float | None = None) -> dict:
    """Select one prefix row and the latest PZT state at or before it."""
    cycles = np.asarray(prefix["cycle"], dtype=float)
    ts = np.asarray(prefix["t_s"], dtype=float)
    if cycle is None and at_s is None:
        raise ValueError("need cycle or at_s")
    requested = float(cycle) if cycle is not None else float(at_s)
    if cycle is None:
        idx = int(np.searchsorted(ts, float(at_s), side="right") - 1)
    else:
        idx = int(np.searchsorted(cycles, float(cycle), side="right") - 1)
    if idx < 0:
        raise ValueError("requested time is before the first frame")
    idx = min(idx, len(cycles) - 1)
    cur_cycle = float(cycles[idx])

    pzt_cycle = np.asarray(prefix.get("pzt_cycle", []), dtype=float)
    pzt = None
    if len(pzt_cycle):
        j = int(np.searchsorted(pzt_cycle, cur_cycle, side="right") - 1)
        if j >= 0:
            pzt = {
                "cycle": float(pzt_cycle[j]),
                "age_cycles": max(0.0, cur_cycle - float(pzt_cycle[j])),
                "D": float(np.asarray(prefix["pzt_d"])[j]),
                "tof_drift_us": float(np.asarray(prefix["pzt_tof_drift"])[j]),
            }

    if "frame_hits" in prefix:
        state = {
            "frame_index": idx,
            "cycle": cur_cycle,
            "cum_hits": int(np.asarray(prefix["cum_hits"])[idx]),
            "frame_hits": int(np.asarray(prefix["frame_hits"])[idx]),
            "hit_rate_h": float(np.asarray(prefix["hit_rate_h"])[idx]),
        }
        reason = "prefix only; t85 requires the completed test and is not an online value"
    elif "frame_energy" in prefix:
        state = {
            "frame_index": idx,
            "cycle": cur_cycle,
            "frame_energy": float(np.asarray(prefix["frame_energy"])[idx]),
            "cum_energy": float(np.asarray(prefix["cum_energy"])[idx]),
            "ce_log": float(np.asarray(prefix["ce_log"])[idx]),
        }
        reason = "prefix only; cumulative AE energy is a progress clock, not damage or RUL"
    else:
        raise ValueError("prefix has no supported state columns")

    return {
        "status": "ok",
        "gid": str(prefix.get("gid", "")),
        "dataset": str(prefix.get("dataset", "")),
        "resolution": str(prefix.get("resolution", "frame")),
        "source": str(prefix.get("source", "")),
        "cycle_source": str(prefix.get("cycle_source", "legacy; source unknown")),
        "f_hz_source": str(prefix.get("f_hz_source", "legacy; source unknown")),
        "f_nominal_hz": (
            float(prefix["f_nominal_hz"]) if "f_nominal_hz" in prefix else None
        ),
        "cycle_quality": str(prefix.get("cycle_quality", "legacy")),
        "cycle_note": str(prefix.get("cycle_note", "cycle source is not validated")),
        "kind": "energy" if "frame_energy" in prefix else "hits",
        "asof": {
            "elapsed_s": float(ts[idx]),
            "elapsed_h": float(ts[idx] / 3600.0),
            "cycle": cur_cycle,
        },
        "state": state,
        "pzt": pzt,
        "boundary": {
            "axis": "cycle",
            "t85_available": False,
            "contains_future": False,
            "requested_cycle": requested,
            "prefix_end_cycle": float(cycles[-1]),
            "prefix_end_s": float(ts[-1]),
            "beyond_prefix": bool(
                (cycle is not None and requested > float(cycles[-1]) + 1e-9)
                or (cycle is None and requested > float(ts[-1]) + 1e-9)
            ),
            "reason": reason,
        },
    }


def describe(gid: str) -> dict:
    """Return the static prefix facts a session needs."""
    canonical = _canonical(gid)
    prefix = _load(canonical)
    cycles = np.asarray(prefix["cycle"], dtype=float)
    ts = np.asarray(prefix["t_s"], dtype=float)
    kind = "hits" if "frame_hits" in prefix else (
        "energy" if "frame_energy" in prefix else "unknown"
    )
    return {
        "gid": canonical,
        "dataset": str(prefix.get("dataset", "")),
        "resolution": str(prefix.get("resolution", "frame")),
        "source": str(prefix.get("source", "")),
        "cycle_source": str(prefix.get("cycle_source", "legacy; source unknown")),
        "f_hz_source": str(prefix.get("f_hz_source", "legacy; source unknown")),
        "f_nominal_hz": (
            float(prefix["f_nominal_hz"]) if "f_nominal_hz" in prefix else None
        ),
        "cycle_quality": str(prefix.get("cycle_quality", "legacy")),
        "cycle_note": str(prefix.get("cycle_note", "cycle source is not validated")),
        "kind": kind,
        "first_cycle": float(cycles[0]),
        "last_cycle": float(cycles[-1]),
        "first_s": float(ts[0]),
        "last_s": float(ts[-1]),
        "n_frames": int(len(cycles)),
    }


def frames_until(gid: str, cycle: float, after_cycle: float | None = None) -> list[dict]:
    """Prefix rows in ``(after_cycle, cycle]``; PZT only when its state changes."""
    canonical = _canonical(gid)
    prefix = _load(canonical)
    cycles = np.asarray(prefix["cycle"], dtype=float)
    end = int(np.searchsorted(cycles, float(cycle), side="right") - 1)
    if end < 0:
        return []
    start = 0 if after_cycle is None else int(
        np.searchsorted(cycles, float(after_cycle), side="right")
    )
    if start > end:
        return []
    # Some raw traces have a long run of cycle=0 before the first load burst.  Merge
    # rows that share a cycle so the session sees one strictly increasing frame and
    # the totals at that cycle are preserved.
    segment = cycles[start:end + 1]
    unique, inv = np.unique(segment, return_inverse=True)
    counts = np.bincount(inv)
    last_per_group = np.cumsum(counts) - 1
    hits = np.zeros(len(unique), dtype=float)
    energy = np.zeros(len(unique), dtype=float)
    ce_log = None
    if "frame_hits" in prefix:
        hits = np.bincount(
            inv, weights=np.asarray(prefix["frame_hits"])[start:end + 1]
        )
    elif "frame_energy" in prefix:
        energy = np.bincount(
            inv, weights=np.asarray(prefix["frame_energy"])[start:end + 1]
        )
        if "ce_log" in prefix:
            ce_log = np.asarray(prefix["ce_log"])[start:end + 1][last_per_group]
    rows: list[dict] = []
    pzt_cycle = np.asarray(prefix.get("pzt_cycle", []), dtype=float)
    last_pzt = None
    for group_index, cur in enumerate(unique):
        row: dict = {
            "cycle": float(cur),
            "hits": float(hits[group_index]),
            "energy": float(energy[group_index]),
        }
        if ce_log is not None:
            row["ce_log"] = float(ce_log[group_index])
        if len(pzt_cycle):
            j = int(np.searchsorted(pzt_cycle, cur, side="right") - 1)
            if j >= 0 and j != last_pzt:
                row["pzt"] = {
                    "cycle": float(pzt_cycle[j]),
                    "D": float(np.asarray(prefix["pzt_d"])[j]),
                    "tof_drift_us": float(np.asarray(prefix["pzt_tof_drift"])[j]),
                }
                last_pzt = j
        rows.append(row)
    return rows


def state(gid: str, cycle: float | None = None, at_s: float | None = None,
          with_life: bool = False) -> dict:
    canonical = _canonical(gid)
    prefix = _load(canonical)
    result = state_from_prefix(prefix, cycle=cycle, at_s=at_s)
    if with_life:
        if canonical != "main-016":
            raise ValueError("life is only available for main-016")
        from web.main_online import life_from_prefix

        result["life"] = life_from_prefix(prefix, result["state"]["cycle"])
    return result
