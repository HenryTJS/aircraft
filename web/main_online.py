# -*- coding: utf-8 -*-
"""Pure Bayes capacity inversion for the main-016 online prefix.

This is intentionally *not* the KNN/fusion path.  The main-sample validation
showed that ``bayes_pct`` is the strongest estimator on this library
(MAE 6.77 vs 13.93 for the fused output and 19.92 for KNN).  The model bundle
contains 016 itself, so the capacity prior here is rebuilt from the other 23
specimens; otherwise the final capacity of 016 would leak into its own query.
"""
from __future__ import annotations

import pickle
from functools import lru_cache
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
BUNDLE = Path("D:/shm/main/cdio_baseline/model_bundle_24.pkl")
GID = "main-016"
_EXCLUDE = {"016"}


@lru_cache(maxsize=1)
def _prior() -> tuple[float, float, int]:
    with BUNDLE.open("rb") as fh:
        bundle = pickle.load(fh)
    keep = [r for r in bundle["library"] if str(r.get("id")) not in _EXCLUDE]
    if len(keep) < 2:
        raise RuntimeError("not enough leave-one-out specimens for main-016")
    logs = np.asarray(
        [np.log(float(np.max(np.asarray(r["CElog"], dtype=float)))) for r in keep],
        dtype=float,
    )
    mu = float(logs.mean())
    sig = float(logs.std(ddof=1))
    min_warmup = int(bundle.get("alarm", {}).get("min_warmup", 30))
    return mu, sig, min_warmup


def _quantile(u: np.ndarray, w: np.ndarray, q: float) -> float:
    order = np.argsort(u)
    cs = np.cumsum(w[order])
    if cs[-1] <= 0:
        return float("nan")
    return float(np.interp(q, cs / cs[-1], u[order]) * 100.0)


def life_from_prefix(prefix: dict, cycle: float) -> dict:
    """Return a life-fraction estimate from CElog at or before ``cycle``.

    No future window is read: the caller passes the current prefix cycle, and
    only ``prefix['ce_log']`` at that row is used.
    """
    cycles = np.asarray(prefix["cycle"], dtype=float)
    if len(cycles) == 0:
        raise ValueError("empty prefix")
    idx = int(np.searchsorted(cycles, float(cycle), side="right") - 1)
    idx = min(max(idx, 0), len(cycles) - 1)
    n = idx + 1
    mu, sig, min_warmup = _prior()
    if n < min_warmup:
        return {
            "life_pct": None,
            "bayes_p05": None,
            "bayes_p95": None,
            "n_windows": n,
            "status": ["WARMUP 预热中（窗数不足）"],
            "basis": "CElog capacity inversion; 23-specimen leave-one-out; not RUL",
        }

    x = float(np.asarray(prefix["ce_log"], dtype=float)[idx])
    if not np.isfinite(x) or x <= 0:
        return {
            "life_pct": None,
            "bayes_p05": None,
            "bayes_p95": None,
            "n_windows": n,
            "status": ["NO_CAPACITY 当前累积量为零，无法反解"],
            "basis": "CElog capacity inversion; 23-specimen leave-one-out; not RUL",
        }

    # y is log capacity; the prior is lognormal on capacity, so the density on
    # log scale carries the exp(-y) Jacobian (same formula as live_predictor).
    y = np.linspace(0.0, 80.0, 200001)
    y = y[y >= np.log(x) - 1e-12]
    w = np.exp(-0.5 * ((y - mu) / sig) ** 2) / (sig * np.sqrt(2.0 * np.pi))
    w *= np.exp(-y)
    w_sum = float(w.sum())
    if w_sum <= 0:
        return {
            "life_pct": None,
            "bayes_p05": None,
            "bayes_p95": None,
            "n_windows": n,
            "status": ["NO_CAPACITY 容量后验为空"],
            "basis": "CElog capacity inversion; 23-specimen leave-one-out; not RUL",
        }
    w /= w_sum
    u = np.clip(x / np.exp(y), 0.0, 1.0)
    mean = float(np.sum(w * u) * 100.0)
    lo = _quantile(u, w, 0.05)
    hi = _quantile(u, w, 0.95)
    status = ["OK 容量后验可用"]
    if mean >= 85.0:
        status.append("CAPACITY_LOW 接近库容量上界，末期外推不确定性高")
    return {
        "life_pct": round(mean, 2),
        "bayes_p05": round(lo, 2),
        "bayes_p95": round(hi, 2),
        "n_windows": n,
        "status": status,
        "basis": "CElog capacity inversion; 23-specimen leave-one-out; not RUL",
    }
