"""Reliability bins kept PER GAUGE, for both threshold configurations at once.

`s5c_score_grid.py` writes `reliability_grid.parquet` summed over gauges, which
is the right table for drawing a reliability curve and the wrong one for asking
where the resolution comes from.

Pooled Brier resolution rewards a forecast for sorting cases into groups that
flood at different rates -- and "which gauge it is" is such a group. A forecast
that issued each gauge's own climatological rate every day, knowing nothing
about the weather, scores positive resolution. Separating that from genuine
day-to-day ordering needs the gauge axis kept:

    RES_full   = (1/N) sum_gk n_gk (o_gk - o)^2      gauge x bin partition
    RES_gauge  = (1/N) sum_g  n_g  (o_g  - o)^2      gauge alone
    RES_within = RES_full - RES_gauge                what the probability adds

Both configurations are scored in the same pass over the same members, so the
comparison cannot drift: the observation side is identical by construction and
only the level the members are compared against changes.

    control -- members vs the GAUGE's return level   (what stage 5c did before)
    split   -- members vs the MODEL's return level   (what it does now)

Writes `reliability_gauge.parquet`. Reads nothing the app serves and writes
nothing it reads, so it is safe to run against a live server.
"""
import datetime as dt
import glob
import time
from pathlib import Path as _Path
import sys as _sys

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import config as C
from s5c_score_grid import (EPOCH, BRIER_LEVELS, PROB_BINS, MODEL_THRESHOLDS,
                            load_observed, load_thresholds, lookup)

OUT_NAME = "reliability_gauge.parquet"
N_LEAD = 15
N_LVL = len(BRIER_LEVELS)


def main() -> None:
    import argparse
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--limit", type=int, default=0, help="score only N dates")
    args = ap.parse_args()

    C.ensure_out()
    t0 = time.time()
    print("loading observations ...", flush=True)
    obs_key, obs_q = load_observed(C.OUT / "observed_grid.parquet")
    print(f"  {obs_key.size:,} gauge-days  {time.time()-t0:.0f}s", flush=True)

    thr_key, thr_val = load_thresholds(C.OUT / "gauges_grid.parquet")
    fth_key, fth_val = load_thresholds(C.OUT / MODEL_THRESHOLDS)
    print(f"  {thr_key.size:,} gauge fits, {fth_key.size:,} model fits",
          flush=True)

    # Only gauges carrying BOTH fits can be scored, and that is exactly the
    # set stage 5c scores. Compact them to 0..G-1 so the bin counters are a
    # flat array rather than a dict of millions of keys.
    okf = np.isfinite(fth_val[:, 0]) & (fth_val[:, 0] > 0)
    both = np.intersect1d(thr_key, fth_key[okf])
    gidx_key = both
    G = both.size
    print(f"  {G:,} gauges carry both fits", flush=True)

    # One counter block per (lead, level), so each bincount writes over G*11
    # slots instead of the whole 7M-slot space. Same memory, 45x less traffic.
    GB = G * PROB_BINS
    shape = (N_LEAD, N_LVL, GB)
    acc = {cfg: dict(n=np.zeros(shape), ev=np.zeros(shape), sp=np.zeros(shape))
           for cfg in ("control", "split")}

    files = sorted(glob.glob(str(C.EXTRACTS / "*.npz")))
    if args.limit:
        files = files[: args.limit]
    print(f"scoring {len(files):,} init dates", flush=True)

    scored = 0
    for fn, path in enumerate(files, 1):
        date = dt.datetime.strptime(_Path(path).stem, "%Y%m%d").date()
        init_day = (date - EPOCH).days
        z = np.load(path)
        q, gids = z["q"], z["gid"].astype("int64")
        if q.size == 0:
            continue
        daily = np.nanmedian(q.reshape(q.shape[0], C.N_MEMBERS, 15, 8), axis=3)

        for lead in range(N_LEAD):
            target = init_day + lead
            po, oko = lookup(obs_key, gids * 100000 + target)
            mem = daily[:, :, lead].astype("float64")
            y_all = np.where(oko, obs_q[po], np.nan)
            good = oko & np.isfinite(mem).all(axis=1) & np.isfinite(y_all)
            sel = np.nonzero(good)[0]
            if sel.size == 0:
                continue
            M, y, g = mem[sel], y_all[sel], gids[sel]

            pt, okt = lookup(thr_key, g)
            pf, okfs = lookup(fth_key, g)
            pg, okg = lookup(gidx_key, g)

            for li in range(N_LVL):
                lv = np.where(okt, thr_val[pt, li], np.nan)    # gauge level
                lf = np.where(okfs, fth_val[pf, li], np.nan)   # model level
                keep = (okt & np.isfinite(lv) & (lv > 0) & okg
                        & okfs & np.isfinite(lf) & (lf > 0))
                if not keep.any():
                    continue
                jj = np.nonzero(keep)[0]
                o = (y[jj] > lv[jj]).astype("float64")
                base = pg[jj] * PROB_BINS
                for cfg, lvl in (("control", lv), ("split", lf)):
                    p = (M[jj] > lvl[jj, None]).mean(axis=1)
                    b = np.minimum((p * 10).astype(np.int64), PROB_BINS - 1)
                    idx = base + b
                    a = acc[cfg]
                    a["n"][lead, li] += np.bincount(idx, minlength=GB)
                    a["ev"][lead, li] += np.bincount(idx, weights=o,
                                                     minlength=GB)
                    a["sp"][lead, li] += np.bincount(idx, weights=p,
                                                     minlength=GB)
                scored += jj.size

        el = time.time() - t0
        print(f"  {fn}/{len(files)}  {_Path(path).stem}  {scored:,} scored  "
              f"{el/60:.1f} min  eta {(len(files)-fn)*el/fn/60:.1f} min",
              flush=True)

    rows = {k: [] for k in ("gid", "lead", "level", "bin", "cfg",
                            "n", "events", "sum_p")}
    for cfg in ("control", "split"):
        a = {k: v.reshape(-1) for k, v in acc[cfg].items()}
        nz = np.nonzero(a["n"])[0]
        rest, gb = np.divmod(nz, GB)
        ld, li = np.divmod(rest, N_LVL)
        gi, b = np.divmod(gb, PROB_BINS)
        rows["gid"].append(gidx_key[gi])
        rows["lead"].append(ld.astype("int8"))
        rows["level"].append(np.array(BRIER_LEVELS)[li].astype("int16"))
        rows["bin"].append(b.astype("int8"))
        rows["cfg"].append(np.full(nz.size, cfg, dtype=object))
        rows["n"].append(a["n"][nz])
        rows["events"].append(a["ev"][nz])
        rows["sum_p"].append(a["sp"][nz])

    tbl = pa.table({k: np.concatenate(v) if k != "cfg"
                    else pa.array(np.concatenate(v).tolist(), pa.string())
                    for k, v in rows.items()})
    out = C.OUT / OUT_NAME
    pq.write_table(tbl, out, compression="zstd")
    print(f"\nwrote {out}")
    print(f"  {tbl.num_rows:,} (gauge, lead, level, bin, config) rows")
    print(f"  {scored:,} forecast-observation pairs, "
          f"{out.stat().st_size/1e6:.1f} MB, {(time.time()-t0)/60:.1f} min")


if __name__ == "__main__":
    main()
