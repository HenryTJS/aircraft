# -*- coding: utf-8 -*-
"""Build as-of prefix tables for L1 specimens.

The table contains only values at or before a timestamp.  It contains no
``t85``, no ``n_f`` and no final total, so an online query cannot leak the end
of the test.

Two source layouts are supported:

* C3/C4 frame cache: ``_l1cyc_<gid>.npz`` + ``_l1ae_frames_<gid>.npz``.
  These give frame hits and are the preferred source.
* C1 block cache: ``_l1_hi_<gid>.npz`` with 30 absolute-cycle blocks and
  per-block AE energy.  These are labelled ``resolution="block"``; they are
  coarser than C3/C4 and must not be presented as frame-level counts.

C2 is not built here.  Its cached 100-point ``life`` grid is normalised by the
completed test's ``n_f``, so using it online would leak the end of the test.

Usage:
    python tools/build_prefix.py --gid L1-13
    python tools/build_prefix.py --all
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
SHM = Path(os.environ.get("SHM_DATA_ROOT", "D:/shm"))
RESULTS = SHM / "l1" / "results"
OUT = ROOT / "prefix"
CASES = ROOT / "cases" / "l1.json"


def _pzt_rows(gid: str) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    path = RESULTS / "pzt_crosslab.csv"
    cycles: list[float] = []
    dvals: list[float] = []
    tofs: list[float] = []
    if not path.exists():
        return (np.asarray([], dtype=float),
                np.asarray([], dtype=float),
                np.asarray([], dtype=float))
    with path.open(encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            if row.get("gid") != gid:
                continue
            try:
                cycle = float(row["cycle"])
            except (KeyError, TypeError, ValueError):
                continue
            d = (row.get("D") or "").strip()
            tof = (row.get("tof_us") or "").strip()
            if not d or not tof:
                continue
            try:
                dval = float(d)
                tofval = float(tof)
            except ValueError:
                continue
            cycles.append(cycle)
            dvals.append(dval)
            tofs.append(tofval)
    order = np.argsort(np.asarray(cycles, dtype=float))
    return (np.asarray(cycles, dtype=float)[order],
            np.asarray(dvals, dtype=float)[order],
            np.asarray(tofs, dtype=float)[order])


def _pzt_payload(gid: str) -> dict:
    pzt_cycle, pzt_d, pzt_tof = _pzt_rows(gid)
    if len(pzt_cycle):
        pzt_tof_drift = pzt_tof - pzt_tof[0]
    else:
        pzt_tof_drift = np.asarray([], dtype=float)
    return {
        "pzt_cycle": pzt_cycle,
        "pzt_d": pzt_d,
        "pzt_tof_drift": pzt_tof_drift,
    }


def _save(gid: str, dataset: str, resolution: str, source: str,
          t_s: np.ndarray, cycle: np.ndarray, frame_s: float,
          pzt: dict, **columns: np.ndarray) -> Path:
    OUT.mkdir(parents=True, exist_ok=True)
    out = OUT / f"{gid}.npz"
    np.savez_compressed(
        out,
        gid=np.asarray(gid),
        dataset=np.asarray(dataset),
        resolution=np.asarray(resolution),
        source=np.asarray(source),
        t_s=t_s,
        cycle=cycle,
        frame_s=np.asarray(frame_s),
        **pzt,
        **columns,
    )
    return out


def _build_frames(gid: str) -> Path:
    cyc_path = RESULTS / f"_l1cyc_{gid}.npz"
    fr_path = RESULTS / f"_l1ae_frames_{gid}.npz"
    if not cyc_path.exists() or not fr_path.exists():
        raise SystemExit(f"missing frame cache for {gid}")
    cyc = np.load(cyc_path, allow_pickle=True)
    fr = np.load(fr_path, allow_pickle=True)
    if "t_epoch" not in cyc or "cycle" not in cyc or "n" not in fr:
        raise SystemExit(f"unexpected frame cache layout for {gid}")

    t_epoch = np.asarray(cyc["t_epoch"], dtype=float)
    cycle = np.asarray(cyc["cycle"], dtype=float)
    n = np.asarray(fr["n"], dtype=float)
    m = min(len(t_epoch), len(cycle), len(n))
    if m < 2:
        raise SystemExit(f"not enough frames for {gid}: {m}")
    t_epoch = t_epoch[:m]
    cycle = cycle[:m]
    n = n[:m]
    frame_s = float(np.asarray(fr["frame_s"]).reshape(-1)[0]) if "frame_s" in fr else 600.0
    t_s = t_epoch - t_epoch[0]
    cum_hits = np.cumsum(n)
    hit_rate_h = n / (frame_s / 3600.0)
    return _save(
        gid, "L1", "frame", "_l1cyc+_l1ae_frames",
        t_s, cycle, frame_s, _pzt_payload(gid),
        frame_hits=n,
        cum_hits=cum_hits,
        hit_rate_h=hit_rate_h,
    )


def _build_blocks(gid: str) -> Path:
    path = RESULTS / f"_l1_hi_{gid}.npz"
    if not path.exists():
        raise SystemExit(f"missing block cache for {gid}")
    z = np.load(path, allow_pickle=True)
    if "cyc" not in z or "ae_energy" not in z:
        raise SystemExit(f"unexpected block cache layout for {gid}")
    cycle = np.asarray(z["cyc"], dtype=float)
    energy = np.asarray(z["ae_energy"], dtype=float)
    m = min(len(cycle), len(energy))
    if m < 2:
        raise SystemExit(f"not enough blocks for {gid}: {m}")
    cycle = cycle[:m]
    energy = np.maximum(energy[:m], 0.0)
    order = np.argsort(cycle)
    cycle = cycle[order]
    energy = energy[order]
    # C1 is a 2 Hz load; this is a documented conversion, not a raw clock.
    t_s = cycle / 2.0
    frame_s = float(np.median(np.diff(cycle)) / 2.0) if len(cycle) > 1 else 0.0
    cum_energy = np.cumsum(energy)
    ce_log = np.cumsum(np.log1p(energy))
    return _save(
        gid, "L1", "block", "_l1_hi",
        t_s, cycle, frame_s, _pzt_payload(gid),
        frame_energy=energy,
        cum_energy=cum_energy,
        ce_log=ce_log,
    )


def _build_anchor(gid: str) -> Path:
    """Build a 500-cycle block prefix from the project's HI_AE anchor series."""
    sys.path[:0] = [str(SHM), str(SHM / "l1")]
    import evaluate_l1_hi_ae as e

    state = e.hi_of_group(gid)
    if not state:
        raise SystemExit(f"no HI_AE anchor series for {gid}")
    cycle = np.asarray(state["cyc"], dtype=float)
    hits = np.asarray(state["hit_bin"], dtype=float)
    m = min(len(cycle), len(hits))
    if m < 2:
        raise SystemExit(f"not enough anchor blocks for {gid}: {m}")
    cycle = cycle[:m]
    hits = np.maximum(hits[:m], 0.0)
    order = np.argsort(cycle)
    cycle = cycle[order]
    hits = hits[order]
    t_s = cycle / 2.0
    frame_s = float(np.median(np.diff(cycle)) / 2.0) if len(cycle) > 1 else 0.0
    return _save(
        gid, "L1", "block-500cyc", "evaluate_l1_hi_ae.hi_of_group",
        t_s, cycle, frame_s, _pzt_payload(gid),
        frame_hits=hits,
        cum_hits=np.cumsum(hits),
        hit_rate_h=hits / (frame_s / 3600.0),
    )


def build(gid: str = "L1-13") -> Path:
    if (RESULTS / f"_l1cyc_{gid}.npz").exists() and (RESULTS / f"_l1ae_frames_{gid}.npz").exists():
        return _build_frames(gid)
    if (RESULTS / f"_l1_hi_{gid}.npz").exists():
        return _build_blocks(gid)
    try:
        return _build_anchor(gid)
    except Exception as exc:
        raise SystemExit(f"no frame/block/anchor cache for {gid}: {exc}")


def _all_gids() -> list[str]:
    data = json.loads(CASES.read_text(encoding="utf-8"))
    return sorted(data)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--gid", default="L1-13")
    ap.add_argument("--all", action="store_true")
    args = ap.parse_args()

    if not args.all:
        path = build(args.gid)
        z = np.load(path, allow_pickle=True)
        print(f"wrote {path}")
        print(f"  frames={len(z['cycle'])} resolution={z['resolution']} "
              f"first_cycle={z['cycle'][0]:.1f} last_cycle={z['cycle'][-1]:.1f} "
              f"pzt_states={len(z['pzt_cycle'])}")
        return 0

    built: list[str] = []
    skipped: list[str] = []
    for gid in _all_gids():
        try:
            build(gid)
        except SystemExit as exc:
            skipped.append(f"{gid}: {exc}")
            print(f"SKIP {gid}: {exc}")
        else:
            built.append(gid)
            print(f"OK   {gid}")
    print(f"built={len(built)} skipped={len(skipped)}")
    if skipped:
        print("skipped detail:")
        for item in skipped:
            print(f"  {item}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
