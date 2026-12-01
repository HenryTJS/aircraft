# -*- coding: utf-8 -*-
"""Write prefix/registry.json from the actual .npz prefix files.

The registry is an audit artifact, not an input to the API: the API scans the
same directory.  Keeping both derived from the files avoids a stale allow-list.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
PREFIX = ROOT / "prefix"
OUT = PREFIX / "registry.json"


def main() -> int:
    entries = []
    files: dict[str, Path] = {}
    for path in sorted(PREFIX.glob("*.npz")):
        stem = path.stem
        if stem.endswith("_1s"):
            files[stem[:-3]] = path
        else:
            files.setdefault(stem, path)
    for path in sorted(files.values()):
        with np.load(path, allow_pickle=True) as z:
            cycle = np.asarray(z["cycle"], dtype=float)
            entries.append(
                {
                    "gid": str(z["gid"]),
                    "dataset": str(z["dataset"]),
                    "resolution": str(z["resolution"]),
                    "frames": int(len(cycle)),
                    "first_cycle": float(cycle[0]),
                    "last_cycle": float(cycle[-1]),
                    "source": str(z["source"]),
                    "cycle_quality": str(z.get("cycle_quality", "legacy")),
                    "cycle_source": str(z.get("cycle_source", "legacy")),
                    "has_pzt": bool(len(z["pzt_cycle"])) if "pzt_cycle" in z.files else False,
                }
            )
    OUT.write_text(json.dumps(entries, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    l1 = sum(1 for e in entries if e["dataset"] == "L1")
    main = sum(1 for e in entries if e["dataset"] == "main")
    print(f"wrote {OUT}: total={len(entries)} L1={l1} main={main}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
