"""Stage 5e -- CRPS against the model's own retrospective, not only climatology.

WHY THIS EXISTS. Every skill score in this pipeline divides the forecast's CRPS
by the CRPS of the GAUGE's seasonal climatology (stage 4b, a +/-15 day window of
the gauge's own discharge). That reference is already on the gauge's scale by
construction. The forecast is model discharge, and on these reaches the model's
own 2-year level is a median 0.75x the gauge's with a p10-p90 of 0.28-2.69. So
CRPSS in cumecs charges the forecast the reach-level offset in full before the
weather is considered, and the reference pays none of it. That is the same
unfairness the split Brier threshold fixed in stage 4c, except CRPS is a
distance in m3/s, so here the whole offset lands in the numerator.

The retrospective is the SAME MODEL driven by reanalysis rainfall. Dividing by
it asks a different and much more answerable question: given this model on this
reach, how much of the error is the weather forecast's rather than the model's?
What the retrospective also gets wrong is the model's; what only the forecast
gets wrong is forecasting. That is the blame split stage 7 exists for, applied
to the every-day run instead of to flood events.

WHAT IS AND IS NOT COMPARABLE. The retrospective is one deterministic series,
so its CRPS is its absolute error -- CRPS reduces to |x - y| for a point
forecast, which is why the two can be divided at all. But an ensemble's CRPS is
not an absolute error, and a 51-member ensemble is allowed to hedge where a
point forecast is not. So the ensemble MEAN's absolute error is carried in the
output as well, and the honest point-against-point comparison is that column
against the retrospective's. Both are reported; quoting only the first flatters
the ensemble.

CHEAP BY CONSTRUCTION. This re-walks nothing. `per_init/*.parquet` already
carries crps, crps_ref, obs and fc per (gauge, lead) for each init date, and the
file name is the init date, so the target day is init + lead -- the same
arithmetic stage 5c used to find the observation. The only new input is the
retrospective's value at that reach on that day.
"""

from __future__ import annotations

import argparse
import datetime as dt
import glob
import os
import time
from pathlib import Path as _Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

import sys as _sys
_sys.path.insert(0, str(_Path(__file__).resolve().parent))

import config as C
from retro_store import RetroStore, default_dirs

EPOCH = dt.date(1970, 1, 1)
PER_INIT = "per_init"
OUT_NAME = "crpss_retro.parquet"
MODEL_RP = _Path(os.environ.get(
    "GAUGE_EVAL_MODEL_RP", str(C.OUT / "gauges_grid_model.parquet")))
N_LEAD = 15


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--limit", type=int, default=0,
                    help="score only the first N init dates (a smoke test)")
    args = ap.parse_args()

    pdir = C.OUT / PER_INIT
    files = sorted(glob.glob(str(pdir / "*.parquet")))
    if not files:
        raise SystemExit(f"no {pdir}/*.parquet -- "
                         f"re-run `s5c_score_grid.py --per-init`")
    if args.limit:
        files = files[:args.limit]
    days = [(dt.datetime.strptime(_Path(f).stem, "%Y%m%d").date() - EPOCH).days
            for f in files]
    day_lo, day_hi = min(days), max(days) + N_LEAD - 1
    print(f"{len(files):,} init dates, target days {day_lo} .. {day_hi} "
          f"({day_hi - day_lo + 1:,} days)")

    if not MODEL_RP.exists():
        raise SystemExit(f"missing {MODEL_RP} -- run `s4c_model_rp.py` first")
    mt = pq.read_table(MODEL_RP, columns=["gid", "river_id"])
    g_all = mt.column("gid").to_numpy().astype("int64")
    r_all = mt.column("river_id").to_numpy(zero_copy_only=False)
    keep = np.array([x is not None for x in r_all.tolist()])
    g_all, r_all = g_all[keep], r_all[keep].astype("int64")
    order = np.argsort(g_all)
    g_all, r_all = g_all[order], r_all[order]
    print(f"{g_all.size:,} gauges carry a reach assignment")

    store = RetroStore(default_dirs())
    t0 = time.time()
    slab, have = store.slab(r_all, day_lo, day_hi)
    print(f"retrospective slab {slab.shape[0]:,} reaches x {slab.shape[1]:,} days, "
          f"{int(have.sum()):,} reaches present, "
          f"{slab.nbytes/1e9:,.2f} GB, {time.time()-t0:,.0f}s")

    # per (gid, lead) running sums; gid axis is g_all's order
    G = g_all.size
    shape = (G, N_LEAD)
    n = np.zeros(shape, dtype="int64")
    n_r = np.zeros(shape, dtype="int64")
    s_crps = np.zeros(shape)
    s_ref = np.zeros(shape)
    n_ref = np.zeros(shape, dtype="int64")
    s_ae_retro = np.zeros(shape)
    s_ae_fc = np.zeros(shape)
    s_crps_r = np.zeros(shape)      # forecast CRPS on the rows the retro covers
    s_retro = np.zeros(shape)
    s_obs_r = np.zeros(shape)

    t0 = time.time()
    for k, (f, init_day) in enumerate(zip(files, days), 1):
        t = pq.read_table(f, columns=["gid", "lead", "crps", "crps_ref", "obs", "fc"])
        gid = t.column("gid").to_numpy().astype("int64")
        lead = t.column("lead").to_numpy().astype("int64")
        crps = t.column("crps").to_numpy().astype("float64")
        cref = t.column("crps_ref").to_numpy(zero_copy_only=False).astype("float64")
        obs = t.column("obs").to_numpy().astype("float64")
        fc = t.column("fc").to_numpy().astype("float64")

        pos = np.searchsorted(g_all, gid)
        pos_c = np.clip(pos, 0, G - 1)
        ok = (g_all[pos_c] == gid) & (lead >= 0) & (lead < N_LEAD)
        if not ok.any():
            continue
        gi = pos_c[ok]
        li = lead[ok]
        flat = gi * N_LEAD + li
        o = obs[ok]

        np.add.at(n.reshape(-1), flat, 1)
        np.add.at(s_crps.reshape(-1), flat, crps[ok])
        np.add.at(s_ae_fc.reshape(-1), flat, np.abs(fc[ok] - o))
        hr = np.isfinite(cref[ok])
        if hr.any():
            np.add.at(n_ref.reshape(-1), flat[hr], 1)
            np.add.at(s_ref.reshape(-1), flat[hr], cref[ok][hr])

        # the retrospective at this gauge's reach on the verifying day
        col = init_day + li - day_lo
        rv = np.where(have[gi], slab[gi, col], np.nan).astype("float64")
        gr = np.isfinite(rv)
        if gr.any():
            np.add.at(n_r.reshape(-1), flat[gr], 1)
            np.add.at(s_ae_retro.reshape(-1), flat[gr], np.abs(rv[gr] - o[gr]))
            np.add.at(s_crps_r.reshape(-1), flat[gr], crps[ok][gr])
            np.add.at(s_retro.reshape(-1), flat[gr], rv[gr])
            np.add.at(s_obs_r.reshape(-1), flat[gr], o[gr])

        if k % 40 == 0 or k == len(files):
            el = time.time() - t0
            print(f"  {k:,}/{len(files):,} dates  {el/60:,.1f} min  "
                  f"eta {el/k*(len(files)-k)/60:,.1f} min", flush=True)

    nz = n.sum(axis=1) > 0
    gi = np.nonzero(nz)[0]
    rows_g = np.repeat(g_all[gi], N_LEAD)
    rows_l = np.tile(np.arange(N_LEAD, dtype="int64"), gi.size)
    pick = lambda a: a[gi].reshape(-1)
    tbl = pa.table({
        "gid": pa.array(rows_g, pa.int64()),
        "lead": pa.array(rows_l, pa.int8()),
        "n": pa.array(pick(n), pa.int64()),
        "sum_crps": pa.array(pick(s_crps), pa.float64()),
        "n_ref": pa.array(pick(n_ref), pa.int64()),
        "sum_crps_ref": pa.array(pick(s_ref), pa.float64()),
        "sum_ae_fc": pa.array(pick(s_ae_fc), pa.float64()),
        # the retrospective-covered subset: every column below shares one sample
        "n_retro": pa.array(pick(n_r), pa.int64()),
        "sum_crps_on_retro": pa.array(pick(s_crps_r), pa.float64()),
        "sum_ae_retro": pa.array(pick(s_ae_retro), pa.float64()),
        "sum_retro": pa.array(pick(s_retro), pa.float64()),
        "sum_obs_on_retro": pa.array(pick(s_obs_r), pa.float64()),
    })
    out = C.OUT / OUT_NAME
    pq.write_table(tbl, out, compression="zstd")
    print(f"wrote {out}\n  {tbl.num_rows:,} (gauge, lead) rows over "
          f"{gi.size:,} gauges, {out.stat().st_size/1e6:,.1f} MB")

    # ---- the headline, pooled, so a run says something without a notebook ---
    tot_n = int(n_r.sum())
    if tot_n:
        f_crps = s_crps_r.sum() / tot_n
        r_mae = s_ae_retro.sum() / tot_n
        print(f"\npooled over {tot_n:,} forecast-observation pairs the "
              f"retrospective covers:")
        print(f"  forecast CRPS                 {f_crps:,.4f}")
        print(f"  retrospective absolute error  {r_mae:,.4f}")
        print(f"  CRPSS vs the retrospective    {1 - f_crps / r_mae:+.4f}")
        m = n_ref.sum()
        if m:
            print(f"  (CRPSS vs gauge climatology   "
                  f"{1 - s_crps.sum()/n.sum() / (s_ref.sum()/m):+.4f})")


if __name__ == "__main__":
    main()
