"""The retrospective as one logical table across stage 7 and stage 7b.

Stage 7 fetched the reaches the EVENT run needed; stage 7b fetched the rest of
what the every-day run needs. They are two files because stage 7's rows are
positional and regrowing it in place would renumber them -- see that stage's
docstring. Nothing downstream should have to know there are two, so this is the
one place that joins them.

The two stores do NOT have the same number of columns. The retrospective grows
as days are added, so stage 7's copy ends earlier than stage 7b's. Each store
therefore carries its own time axis and a day number is resolved against the
store it is being read from, never by assuming a shared column index.
"""

from __future__ import annotations

import os
from pathlib import Path as _Path

import numpy as np
import pyarrow.parquet as pq


class RetroStore:
    """river_id + day number -> the retrospective's daily mean discharge."""

    def __init__(self, dirs: list[_Path], verbose: bool = True):
        self.parts: list[dict] = []
        for d in dirs:
            for npy, reaches, tnpy in (
                ("retro_daily.npy", "retro_reaches.parquet", "retro_time.npy"),
                ("retro_extra.npy", "retro_extra_reaches.parquet", "retro_extra_time.npy"),
            ):
                a, r, t = d / npy, d / reaches, d / tnpy
                if not (a.exists() and r.exists() and t.exists()):
                    continue
                tb = pq.read_table(r)
                rid = tb.column("river_id").to_numpy()
                row = tb.column("row").to_numpy()
                order = np.argsort(rid)
                self.parts.append({
                    "path": a,
                    "rid": rid[order].astype("int64"),
                    "row": row[order].astype("int64"),
                    "days": np.load(t).astype("int64"),
                })
                if verbose:
                    print(f"  retrospective: {len(rid):,} reaches from {a.name} "
                          f"in {d}")
        if not self.parts:
            raise SystemExit("no retrospective store found")
        seen: set[int] = set()
        for p in self.parts:                 # first store wins a duplicate reach
            p["new"] = np.array([r not in seen for r in p["rid"].tolist()])
            seen.update(p["rid"][p["new"]].tolist())
        self.n_reaches = len(seen)

    def slab(self, river_ids: np.ndarray, day_lo: int, day_hi: int):
        """(values, have) for the given reaches over an inclusive day range.

        One pass over each store, so the strided read happens once rather than
        once per day. `have` is False where the reach is in no store or the day
        falls outside that store's own record.
        """
        n_day = day_hi - day_lo + 1
        out = np.full((river_ids.size, n_day), np.nan, dtype="float32")
        have = np.zeros(river_ids.size, dtype=bool)
        for p in self.parts:
            pos = np.searchsorted(p["rid"], river_ids)
            pos_c = np.clip(pos, 0, p["rid"].size - 1)
            hit = (p["rid"][pos_c] == river_ids) & p["new"][pos_c] & ~have
            if not hit.any():
                continue
            d = p["days"]
            c_lo = int(np.searchsorted(d, day_lo, "left"))
            c_hi = int(np.searchsorted(d, day_hi, "right"))
            if c_hi <= c_lo:
                continue
            A = np.load(p["path"], mmap_mode="r")
            rows = p["row"][pos_c[hit]]
            order = np.argsort(rows)         # ascending rows read far faster
            blk = np.asarray(A[rows[order], c_lo:c_hi], dtype="float32")
            # place each store's columns at the right day offset
            lo_off = int(d[c_lo]) - day_lo
            tgt = np.nonzero(hit)[0][order]
            out[tgt, lo_off:lo_off + blk.shape[1]] = blk
            have[np.nonzero(hit)[0]] = True
        return out, have


    def percentiles(self, river_ids: np.ndarray, grid, chunk: int = 512):
        """(curves, have) -- each reach's whole record reduced to `grid`.

        Chunked rather than sliced, because the full record for every reach is
        3 GB and a flow-duration curve never needs more than one block of rows
        in memory at a time.
        """
        grid = np.asarray(grid, dtype="float64")
        out = np.full((river_ids.size, grid.size), np.nan, dtype="float32")
        have = np.zeros(river_ids.size, dtype=bool)
        for p in self.parts:
            pos = np.searchsorted(p["rid"], river_ids)
            pos_c = np.clip(pos, 0, p["rid"].size - 1)
            hit = (p["rid"][pos_c] == river_ids) & p["new"][pos_c] & ~have
            tgt = np.nonzero(hit)[0]
            if not tgt.size:
                continue
            rows = p["row"][pos_c[tgt]]
            order = np.argsort(rows)
            tgt, rows = tgt[order], rows[order]
            A = np.load(p["path"], mmap_mode="r")
            for s in range(0, rows.size, chunk):
                blk = np.asarray(A[rows[s:s + chunk]], dtype="float32")
                blk = np.where(np.isfinite(blk), blk, np.nan)
                with np.errstate(invalid="ignore"):
                    out[tgt[s:s + chunk]] = np.nanpercentile(blk, grid, axis=1).T
            have[tgt] = True
        return out, have


def default_dirs() -> list[_Path]:
    """Stage 7's directory and stage 7b's, in that order."""
    import config as C
    # Defaults to the run directory. Point GAUGE_EVAL_RETRO at another run's
    # output to borrow its retrospective instead of re-fetching one.
    ev = _Path(os.environ.get("GAUGE_EVAL_RETRO", C.OUT))
    dirs = [ev]
    if C.OUT.resolve() != ev.resolve():
        dirs.append(C.OUT)
    return dirs
