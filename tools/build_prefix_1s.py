#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Build a true 1 s online prefix from raw L1 DTA + raw FBG.

This deliberately does NOT read the old 600 s `_l1cyc_*` / `_l1_hi_*`
caches.  It uses the freshly generated 1 s `_l1ae_frames1s_*` table, which
comes from a direct `ae_frames.group_frames(..., frame_s=1.0)` pass over raw
`.DTA`, plus the raw FBG text files (through ae_cycle.group_load).

ae_frames only emits seconds that contain hits.  We expand that sparse event
table into a dense 1 s grid: seconds without hits are real zeros, not missing
values, and are not interpolated.

Cycle is reconstructed on the dense 1 s grid with a causal FBG hold state
(only the latest burst at or before the second).  To keep the AE-silence guard
tractable at 1 s, silence is evaluated on 60 s bins and mapped back to the
1 s rows; no cycle interpolation.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
SHM = Path("D:/shm")
L1 = SHM / "l1"
RES = L1 / "results"
PREFIX = ROOT / "prefix"
L1_JSON = ROOT / "cases" / "l1.json"


def _nominal_f_hz(gid: str) -> tuple[float, str]:
    """Nominal load frequency from the case file, never from final n_f."""
    cfg = json.loads(L1_JSON.read_text(encoding="utf-8"))
    entry = cfg.get(gid, {})
    value = entry.get("load_frequency_hz")
    if value is None:
        raise SystemExit(
            "%s has no load_frequency_hz in cases/l1.json; refusing to "
            "calibrate the online cycle axis from n_f" % gid
        )
    source = entry.get("load_frequency_source") or "cases/l1.json:load_frequency_hz"
    return float(value), str(source)


def _load_modules():
    for p in (str(SHM), str(L1)):
        if p not in sys.path:
            sys.path.insert(0, p)
    with contextlib.redirect_stdout(sys.stderr):
        import ae_cycle  # type: ignore
        import ae_frames  # type: ignore
        from datasets import N_F  # type: ignore
    return ae_frames, ae_cycle, N_F


def _pzt(gid: str) -> dict:
    import csv

    p = RES / "pzt_crosslab.csv"
    rows = []
    if p.exists():
        with p.open(newline="", encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                if str(r.get("gid", "")).strip() != gid:
                    continue
                try:
                    rows.append((float(r["cycle"]), float(r["D"]), float(r["tof_us"])))
                except (KeyError, TypeError, ValueError):
                    continue
    rows.sort()
    if not rows:
        return {"pzt_cycle": np.array([]), "pzt_d": np.array([]), "pzt_tof_drift": np.array([])}
    cyc = np.array([r[0] for r in rows], dtype=float)
    d = np.array([r[1] for r in rows], dtype=float)
    tof = np.array([r[2] for r in rows], dtype=float)
    return {
        "pzt_cycle": cyc,
        "pzt_d": d,
        "pzt_tof_drift": tof - tof[0],
    }


def _silent_1s(frame: np.ndarray, n_hits: np.ndarray, bin_s: int = 60) -> np.ndarray:
    """AE silence on 60 s bins, mapped back to the dense 1 s rows."""
    first = int(frame[0])
    last = int(frame[-1])
    nbin = (last - first) // bin_s + 1
    counts = np.zeros(nbin, dtype=float)
    np.add.at(counts, (frame - first) // bin_s, n_hits)

    # 100 min half-window, expressed in 60 s bins.
    win = max(1, int(round(100 * 60 / bin_s)))
    k = 2 * win + 1
    if nbin < k:
        local = counts
    else:
        from numpy.lib.stride_tricks import sliding_window_view
        local = np.median(
            sliding_window_view(np.pad(counts, win, mode="edge"), k), axis=1
        )
    ref = max(float(np.median(counts)), 1.0)
    silent_bin = local < 0.05 * ref
    return silent_bin[(frame - first) // bin_s]


def _build_pridb(gid: str) -> dict:
    """C1/C2: 1 s hit bins from raw .pridb, cycle from the campaign anchor.

    C1 has FBG block anchors, C2 has DFOS segment anchors.  The anchor maps
    wall time to cycle using the published test schedule; it does not use the
    damage state of later rows.  Rows are clipped to n_f and made monotone,
    so the online stream never moves backwards.  This is a 1 s hit axis, not
    an encoder-measured cycle axis.
    """
    _load_modules()
    metric_dir = str(ROOT / "skills" / "metric")
    if metric_dir not in sys.path:
        sys.path.insert(0, metric_dir)
    from datasets import N_F as NF_TABLE
    from pridb import _read_bins  # type: ignore

    ae = RES.parent / gid / "AE"
    files = sorted(ae.glob("*.pridb")) if ae.exists() else []
    if not files:
        raise SystemExit("no .pridb for %s" % gid)
    times: list[np.ndarray] = []
    counts: list[np.ndarray] = []
    offset = 0.0
    for f in files:
        t, c, _ = _read_bins(f)
        if not len(t):
            continue
        times.append(t + offset)
        counts.append(c)
        offset = float(times[-1][-1]) + 1.0
    if not times:
        raise SystemExit("no hits in %s" % ae)
    t_bins = np.concatenate(times)
    hits_sparse = np.concatenate(counts)

    # Dense 1 s grid: empty seconds are real zeros, not missing values.
    frame = np.arange(int(t_bins[0]), int(t_bins[-1]) + 1, dtype=np.int64)
    hits = np.zeros(len(frame), dtype=float)
    np.add.at(hits, (t_bins.astype(np.int64) - frame[0]), hits_sparse)

    n_f = float(NF_TABLE.get(gid) or 0.0)
    if n_f <= 0:
        raise SystemExit("no n_f for %s" % gid)
    with contextlib.redirect_stdout(sys.stderr):
        import evaluate_l1_hi_ae as e  # type: ignore
    raw_cycle = np.asarray(e._cycle_of(gid, frame.astype(float) + 0.5, n_f), dtype=float)
    raw_end = float(np.nanmax(raw_cycle)) if np.isfinite(raw_cycle).any() else 0.0
    cycle = np.nan_to_num(raw_cycle, nan=0.0)
    cycle = np.clip(cycle, 0.0, n_f)
    cycle = np.maximum.accumulate(cycle)
    rel = abs(raw_end - n_f) / n_f if n_f else 1.0
    if rel <= 0.05 and raw_end <= n_f * 1.05:
        quality = "anchor"
    elif raw_end > n_f * 1.05:
        quality = "anchor-clipped"
    elif rel <= 0.15:
        quality = "anchor-low"
    else:
        quality = "anchor-unverified"

    cum_hits = np.cumsum(hits)
    out = {
        "gid": np.array(gid),
        "dataset": np.array("L1"),
        "resolution": np.array("frame-1s"),
        "source": np.array(
            "raw .pridb 1s -> dense; campaign anchor time->cycle; "
            "clip to n_f; no per-row final n_f"
        ),
        "cycle_source": np.array(
            "C1 FBG block / C2 DFOS segment anchor time->cycle; "
            "C2 segment normalization uses n_f; not a causal cycle axis"
        ),
        "cycle_quality": np.array(quality),
        "cycle_note": np.array(
            "anchor mapping, not encoder measured; C2 uses n_f in segment "
            "normalization and both clip to n_f; not a strictly causal cycle"
        ),
        "f_hz_source": np.array("campaign anchor (C1 FBG block, C2 DFOS segment)"),
        "t_s": (frame - frame[0]).astype(float),
        "cycle": cycle,
        "frame_s": np.array(1.0),
        "frame_hits": hits,
        "cum_hits": cum_hits,
        "hit_rate_h": hits * 3600.0,
        "n_windows": np.array(len(frame), dtype=np.int64),
        "frame_index": frame,
    }
    out.update(_pzt(gid))
    PREFIX.mkdir(parents=True, exist_ok=True)
    dst = PREFIX / ("%s_1s.npz" % gid)
    np.savez_compressed(dst, **out)
    return {
        "gid": gid,
        "out": str(dst),
        "frames": int(len(frame)),
        "first_cycle": float(cycle[0]),
        "last_cycle": float(cycle[-1]),
        "raw_anchor_end_cycle": raw_end,
        "cycle_quality": quality,
        "n_f_check": n_f,
        "pzt_states": int(len(out["pzt_cycle"])),
        "bytes": int(dst.stat().st_size),
    }


def build(gid: str) -> dict:
    _, ae_cycle, N_F = _load_modules()

    src = RES / ("_l1ae_frames1s_%s.npz" % gid)
    if not src.exists():
        raise SystemExit(
            "missing 1s raw frame cache %s; run: python l1/ae_frames.py "
            "--frame-s 1 --tag 1s --groups %s" % (src, gid)
        )
    fr = np.load(src, allow_pickle=True)
    sparse_frame = np.asarray(fr["frame"], dtype=np.int64)
    sparse_hits = np.asarray(fr["n"], dtype=float)
    sparse_energy = np.asarray(fr["ener_sum"], dtype=float)

    # Make a dense 1 s grid.  ae_frames only emits seconds with at least one
    # hit; those empty seconds are real zeros, not missing values to interpolate.
    frame = np.arange(int(sparse_frame[0]), int(sparse_frame[-1]) + 1, dtype=np.int64)
    n_hits = np.zeros(len(frame), dtype=float)
    ener = np.zeros(len(frame), dtype=float)
    np.add.at(n_hits, sparse_frame - frame[0], sparse_hits)
    np.add.at(ener, sparse_frame - frame[0], sparse_energy)
    t_s = (frame - frame[0]).astype(float)

    pts = ae_cycle.group_load(gid)
    if not pts:
        raise SystemExit("no raw FBG for %s" % gid)
    tf = np.asarray([p[0] for p in pts], dtype=float)
    lf = np.asarray([1.0 if p[1] > ae_cycle.P2P_LOAD else 0.0 for p in pts])

    tb, sb = ae_cycle._bursts(tf, lf)
    # Causal hold: only the latest FBG burst at or before this second.  Never
    # use a future burst, even if it is closer in time.
    idx = np.searchsorted(tb, frame.astype(float), side="right") - 1
    g = np.zeros(len(frame), dtype=float)
    ok = idx >= 0
    g[ok] = sb[idx[ok]]
    far = np.zeros(len(frame), dtype=bool)
    far[ok] = (frame[ok] - tb[idx[ok]]) > ae_cycle.MAX_CARRY
    silent = _silent_1s(frame, n_hits)
    # Without a prior FBG burst (before the first burst) or during a long gap
    # (> MAX_CARRY), AE activity is the only causal load evidence available.
    # Treat an active second as loaded; only AE silence means stopped.
    g = np.where((~ok) | far, np.where(silent, 0.0, 1.0), g)

    f_nom, f_src = _nominal_f_hz(gid)
    cycle = np.cumsum(g * 1.0 * f_nom)
    load_s = float(np.sum(g)) * 1.0
    n_f = N_F.get(gid)
    n_f_check = float(n_f or 0)
    cycle_end = float(cycle[-1]) if len(cycle) else 0.0
    cycle_end_vs_nf_pct = (
        100.0 * (cycle_end - n_f_check) / n_f_check
        if n_f_check > 0 else None
    )
    if cycle_end_vs_nf_pct is None:
        cycle_quality = "unverified"
    elif abs(cycle_end_vs_nf_pct) <= 5.0:
        cycle_quality = "nominal"
    elif abs(cycle_end_vs_nf_pct) <= 15.0:
        cycle_quality = "nominal-low"
    else:
        cycle_quality = "nominal-unverified"

    cum_hits = np.cumsum(n_hits)
    cum_energy = np.cumsum(ener)
    ce_log = np.log(np.maximum(cum_energy, 1e-12))

    out = {
        "gid": np.array(gid),
        "dataset": np.array("L1"),
        "resolution": np.array("frame-1s"),
        "source": np.array("raw .DTA -> dense 1s; raw FBG causal hold; 60s AE-silence guard"),
        "cycle_source": np.array(
            "causal FBG load state x nominal load frequency; no final n_f"
        ),
        "cycle_quality": np.array(cycle_quality),
        "cycle_note": np.array(
            "nominal load frequency, not encoder measured; "
            "quality is a post-run end-cycle check, not used to compute rows"
        ),
        "f_hz_source": np.array(f_src),
        "f_nominal_hz": np.array(f_nom),
        "t_s": t_s,
        "cycle": cycle,
        "frame_s": np.array(1.0),
        "frame_hits": n_hits,
        "cum_hits": cum_hits,
        "hit_rate_h": n_hits * 3600.0,
        "frame_energy": ener,
        "cum_energy": cum_energy,
        "ce_log": ce_log,
        "n_windows": np.array(len(frame), dtype=np.int64),
        "frame_index": frame,
    }
    out.update(_pzt(gid))
    PREFIX.mkdir(parents=True, exist_ok=True)
    dst = PREFIX / ("%s_1s.npz" % gid)
    np.savez_compressed(dst, **out)
    return {
        "gid": gid,
        "out": str(dst),
        "frames": int(len(frame)),
        "first_cycle": float(cycle[0]),
        "last_cycle": cycle_end,
        "f_nominal_hz": f_nom,
        "f_hz_source": f_src,
        "n_f_check": n_f_check,
        "cycle_end_vs_nf_pct": cycle_end_vs_nf_pct,
        "pzt_states": int(len(out["pzt_cycle"])),
        "bytes": int(dst.stat().st_size),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--gid", default=None)
    ap.add_argument("--all", action="store_true", help="all C3/C4 groups in cases/l1.json")
    ap.add_argument("--c1c2", action="store_true", help="all C1/C2 groups (raw .pridb)")
    args = ap.parse_args()

    if args.all:
        cfg = json.loads(L1_JSON.read_text(encoding="utf-8"))
        gids = [gid for gid, entry in cfg.items() if entry.get("campaign") in ("C3", "C4")]
        results = [build(gid) for gid in gids]
        print(json.dumps(results, ensure_ascii=False, indent=2))
        return 0
    if args.c1c2:
        cfg = json.loads(L1_JSON.read_text(encoding="utf-8"))
        gids = [gid for gid, entry in cfg.items() if entry.get("campaign") in ("C1", "C2")]
        results = [_build_pridb(gid) for gid in gids]
        print(json.dumps(results, ensure_ascii=False, indent=2))
        return 0

    gid = args.gid or "L1-13"
    print(json.dumps(build(gid), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
