"""Day-of-year percentile boundaries for the MODEL, from its own retrospective.

HydroSOS-like categories put a flow in a band by where it sits in that river's
own distribution FOR THAT TIME OF YEAR.  Stage 5c already has the gauge side of
that -- `climatology_q.parquet`, 18 quantiles per (gauge, day of year), built
from the observed record.  There is no model equivalent, and `fdc.parquet`'s
`model_fdc` will not do: it is the WHOLE-RECORD curve, so on a monsoon river
"above the 90th percentile" collapses into "it is the wet season" and the
forecast is credited for knowing the calendar.

So this builds the missing half -- the four HydroSOS boundaries per (gauge,
day of year) off the retrospective, through the same reach assignment stage 4c
uses.  Members are then classified against the MODEL's own distribution and the
observation against the GAUGE's, which is the convention stage 5c already
applies to return levels and stage 4d to the panel axes.

WHAT THIS MAKES THE SCORE BLIND TO, deliberately and worth stating: classifying
each side on its own distribution absorbs the model's magnitude bias in full.
A reach whose model runs 3.5x low is scored only on whether it put the flow in
the right band OF ITS OWN record.  That is the right question for a status
product and the wrong one for a bias audit; the gauge-axis variant answers the
other, and the scorer carries both.

A +/- 15 day window, matching `seasonalValues`, over 87 years of retrospective
-- so each boundary rests on ~2,700 values rather than the ~87 a single
calendar day would give.
"""
from __future__ import annotations

import argparse
import datetime as dt
import warnings
import sys as _sys
import time
from pathlib import Path as _Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import config as C
from retro_store import RetroStore, default_dirs

OUT_NAME = "model_climatology_q.parquet"
QUANTILES = (10.0, 25.0, 75.0, 90.0)      # the HydroSOS band edges
QCOLS = ("q10", "q25", "q75", "q90")
WINDOW_DAYS = 15                          # +/- this many, as seasonalValues uses
EPOCH = dt.date(1970, 1, 1)
CHUNK = 384                               # reaches held in memory at once


def doy_windows(doys: np.ndarray) -> list[np.ndarray]:
    """For each day-of-year 1..366, the column indices within +/- WINDOW_DAYS.

    Circular, so 1 January draws on the previous late December.
    """
    out = []
    for d in range(1, 367):
        gap = np.abs(doys - d)
        gap = np.minimum(gap, 366 - gap)
        out.append(np.nonzero(gap <= WINDOW_DAYS)[0])
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--gauges", type=int, default=0,
                    help="cap the number of gauges, for a smoke test")
    args = ap.parse_args()

    src = C.OUT / "gauges_grid_model.parquet"
    if not src.exists():
        raise SystemExit(f"missing {src} -- run s4c_model_rp.py first")
    t = pq.read_table(src, columns=["gid", "river_id"])
    gid = t.column("gid").to_numpy().astype("int64")
    rid = t.column("river_id").to_numpy()
    keep = np.isfinite(np.asarray(rid, dtype="float64"))
    gid, rid = gid[keep], np.asarray(rid, dtype="int64")[keep]
    if args.gauges:
        gid, rid = gid[:args.gauges], rid[:args.gauges]
    print(f"  {gid.size:,} gauges with a reach assignment")

    store = RetroStore(default_dirs())
    day_lo = min(int(p["days"][0]) for p in store.parts)
    day_hi = max(int(p["days"][-1]) for p in store.parts)
    days = np.arange(day_lo, day_hi + 1)
    doys = np.array([(EPOCH + dt.timedelta(days=int(d))).timetuple().tm_yday
                     for d in days])
    print(f"  retrospective spans {EPOCH + dt.timedelta(days=day_lo)} to "
          f"{EPOCH + dt.timedelta(days=day_hi)} ({days.size:,} days)")
    windows = doy_windows(doys)

    n_out = gid.size * 366
    out_gid = np.repeat(gid, 366)
    out_doy = np.tile(np.arange(1, 367), gid.size)
    out_q = np.full((n_out, len(QUANTILES)), np.nan, dtype="float32")

    t0 = time.time()
    done = missing = 0
    for s in range(0, gid.size, CHUNK):
        sl = slice(s, min(s + CHUNK, gid.size))
        vals, have = store.slab(rid[sl], day_lo, day_hi)
        vals = np.where(np.isfinite(vals), vals, np.nan).astype("float32")
        for d in range(366):
            cols = windows[d]
            blk = vals[:, cols]
            with warnings.catch_warnings():
                # all-NaN rows are expected -- a reach outside the store
                warnings.simplefilter("ignore", RuntimeWarning)
                q = np.nanquantile(blk, np.array(QUANTILES) / 100.0, axis=1)
            rows = np.arange(sl.start, sl.stop) * 366 + d
            out_q[rows] = q.T.astype("float32")
        # A reach in no store stays NaN all the way through: slab leaves its
        # row untouched and nanquantile of an all-NaN slice is NaN. `have` is
        # read only to report coverage.
        missing += int((~have).sum())
        done += sl.stop - sl.start
        el = time.time() - t0
        print(f"    {done:,}/{gid.size:,} gauges  {el:,.0f}s  "
              f"eta {el / max(done, 1) * (gid.size - done):,.0f}s", flush=True)

    tbl = pa.table({
        "gid": pa.array(out_gid),
        "doy": pa.array(out_doy.astype("int64")),
        **{c: pa.array(out_q[:, i]) for i, c in enumerate(QCOLS)},
    })
    out = C.OUT / OUT_NAME
    pq.write_table(tbl, out, compression="zstd")
    good = int(np.isfinite(out_q[:, 0]).sum())
    print(f"\nwrote {out} -- {tbl.num_rows:,} rows, "
          f"{good:,} with a finite q10 ({good / max(n_out,1):.1%}); "
          f"{missing:,} gauges had no reach in the store")


if __name__ == "__main__":
    main()
