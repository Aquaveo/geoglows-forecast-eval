"""Stage 5k -- the retrospective as the reference for the CATEGORY scores.

Stage 5e swapped the CRPSS reference from the gauge's seasonal climatology to
the model's own reanalysis-driven run, for the reason set out in its docstring:
climatology is already on the gauge's scale, the forecast is model discharge,
and in cumecs the reach-level offset lands entirely in the numerator. This
stage does the same for the two category scores -- RPS over the return-period
bands, and the Brier score at RP2 -- so that every skill score on the gauge map
divides by the same thing and a reader can compare them.

WHY A DETERMINISTIC REFERENCE WORKS HERE AT ALL.

    RPS of a point forecast over ordered bands = |band(x) - band(y)|
    Brier of a point forecast                  = 1 when it disagrees, else 0

Both follow from the definitions once the forecast's CDF is a step function,
and they are the same identity that lets stage 5e divide a CRPS by an absolute
error.

THE OBVIOUS OBJECTION, AND WHY IT DOES NOT BITE. The return-period ladder is
the top ~1% of days, so one expects the retrospective and the observation to
sit in the same bottom band nearly always, the reference to score zero, and the
skill score to be undefined or absurd. Measured, that is not what happens: the
retrospective lands in the observed band on 98.29% of days, and the 1.71% where
it does not is enough to carry a denominator of 0.0222 per day -- LARGER than
climatology's 0.0132, so it is the weaker reference of the two, not a
near-perfect one. Only 104 gauges of 13,344 are left with no denominator at all.

The reason is the split threshold. The retrospective is model discharge and
bands on the MODEL's return levels; the observation bands on the GAUGE's, whose
RP2 is a median 1.3x the model's. The two ladders disagree often enough that
the reference is genuinely wrong sometimes -- which is exactly what a reference
has to be to be usable.

WHAT IT SAYS. Pooled, the forecast scores 0.0241 per day against the
retrospective's 0.0222: RPSS = -0.085, where against climatology it is -0.828.
The sign does not flip the way it does for CRPSS. It is worth saying plainly
what the first number means: a single deterministic line beats a 51-member
ensemble at putting the day in the right return-period band.

CHEAP BY CONSTRUCTION, like stage 5e. per_init/*.parquet already carries the
observation per (gauge, lead) for each init date and the file name is the init
date, so the target day is init + lead. The only new inputs are the two return
level ladders and the retrospective's value at that reach on that day.
"""

from __future__ import annotations

import argparse
import datetime as dt
import glob
import time
from pathlib import Path

import duckdb
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

import config as C
from retro_store import RetroStore, default_dirs

EPOCH = dt.date(1970, 1, 1)
N_LEAD = 15
OUT_NAME = "retro_cat_refs.parquet"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", default=None,
                    help=f"output parquet (default {OUT_NAME} beside the grid run)")
    a = ap.parse_args()
    out = Path(a.out) if a.out else (C.OUT / OUT_NAME)

    files = sorted(glob.glob(str(C.OUT / "per_init" / "*.parquet")))
    if not files:
        raise SystemExit(f"no per_init/*.parquet under {C.OUT} -- run stage 5c first")
    days = [(dt.datetime.strptime(Path(f).stem, "%Y%m%d").date() - EPOCH).days
            for f in files]
    day_lo, day_hi = min(days), max(days) + N_LEAD - 1
    print(f"{len(files):,} init dates, target days {day_lo}..{day_hi}", flush=True)

    con = duckdb.connect()
    con.execute(f"pragma threads={C.DUCKDB_THREADS}")
    # stage 5c's own gate: BOTH ladders present, finite and strictly positive.
    # Scoring a gauge the forecast was not scored on would make the reference
    # span a different sample from the numerator it is divided into.
    lad = con.execute(f"""
        select g.gid, m.river_id,
               g.rp2 as g2, g.rp5 as g5, g.rp10 as g10,
               m.rp2 as m2, m.rp5 as m5, m.rp10 as m10
          from read_parquet('{C.OUT / "gauges_grid.parquet"}') g
          join read_parquet('{C.OUT / "gauges_grid_model.parquet"}') m using (gid)
         where m.river_id is not null
           and g.rp2 > 0 and g.rp5 > 0 and g.rp10 > 0
           and m.rp2 > 0 and m.rp5 > 0 and m.rp10 > 0
         order by g.gid""").df()
    g_all = lad.gid.values.astype("int64")
    r_all = lad.river_id.values.astype("int64")
    G = g_all.size
    GL = np.column_stack([lad.g2, lad.g5, lad.g10]).astype("float64")
    ML = np.column_stack([lad.m2, lad.m5, lad.m10]).astype("float64")
    print(f"{G:,} gauges carrying both ladders", flush=True)

    store = RetroStore(default_dirs())
    t0 = time.time()
    slab, have = store.slab(r_all, day_lo, day_hi)
    print(f"retrospective slab {slab.shape[0]:,} reaches x {slab.shape[1]:,} days, "
          f"{int(have.sum()):,} present, {time.time() - t0:,.0f}s", flush=True)

    shape = (G, N_LEAD)
    n_rt = np.zeros(shape, dtype="int64")
    s_rps = np.zeros(shape)
    s_bs = np.zeros(shape)
    s_obs = np.zeros(shape)
    # observed band x retrospective band, so the stage can show its own working
    pairs = np.zeros((4, 4), dtype="int64")

    t0 = time.time()
    for k, (f, init) in enumerate(zip(files, days), 1):
        t = pq.read_table(f, columns=["gid", "lead", "obs"])
        gid = t.column("gid").to_numpy().astype("int64")
        lead = t.column("lead").to_numpy().astype("int64")
        obs = t.column("obs").to_numpy().astype("float64")
        p = np.searchsorted(g_all, gid)
        pc = np.clip(p, 0, G - 1)
        ok = ((g_all[pc] == gid) & (lead >= 0) & (lead < N_LEAD)
              & np.isfinite(obs))
        if not ok.any():
            continue
        gi, li, o = pc[ok], lead[ok], obs[ok]
        tgt = init + li
        rv = np.where(have[gi], slab[gi, tgt - day_lo], np.nan).astype("float64")
        m = np.isfinite(rv)
        if not m.any():
            continue
        gi, li, o, rv = gi[m], li[m], o[m], rv[m]
        flat = gi * N_LEAD + li
        # band 0..3: below RP2, RP2-5, RP5-10, above RP10. The observation on
        # the gauge's ladder, the retrospective on the model's.
        ob = (o[:, None] > GL[gi]).sum(axis=1).astype("int16")
        rb = (rv[:, None] > ML[gi]).sum(axis=1).astype("int16")
        np.add.at(n_rt.reshape(-1), flat, 1)
        np.add.at(s_rps.reshape(-1), flat, np.abs(rb - ob).astype("float64"))
        np.add.at(s_bs.reshape(-1), flat,
                  ((rb > 0).astype("float64") - (ob > 0).astype("float64")) ** 2)
        np.add.at(s_obs.reshape(-1), flat, (ob > 0).astype("float64"))
        np.add.at(pairs, (ob, rb), 1)
        if k % 40 == 0 or k == len(files):
            el = time.time() - t0
            print(f"  {k:,}/{len(files):,} dates  {el / 60:,.1f} min  "
                  f"eta {el / k * (len(files) - k) / 60:,.1f} min", flush=True)

    N = int(n_rt.sum())
    if not N:
        raise SystemExit("no scored days -- nothing written")
    print(f"\n{N:,} gauge-days")
    print(f"  RPS of the retrospective   {s_rps.sum() / N:.6f} per day")
    print(f"  Brier of the retrospective {s_bs.sum() / N:.6f} per day")
    print(f"  observed RP2 base rate     {s_obs.sum() / N:.6f}")
    print(f"  retrospective in the observed band on "
          f"{np.trace(pairs) / pairs.sum():.4%} of days")

    nz = n_rt.sum(axis=1) > 0
    gi = np.nonzero(nz)[0]
    tbl = pa.table({
        "gid": pa.array(np.repeat(g_all[gi], N_LEAD), pa.int64()),
        "lead": pa.array(np.tile(np.arange(N_LEAD, dtype="int64"), gi.size),
                         pa.int8()),
        "n_retro": pa.array(n_rt[gi].reshape(-1), pa.int64()),
        "sum_rps_retro": pa.array(s_rps[gi].reshape(-1), pa.float64()),
        "sum_bs_retro": pa.array(s_bs[gi].reshape(-1), pa.float64()),
        "sum_obs_rp2": pa.array(s_obs[gi].reshape(-1), pa.float64()),
    })
    out.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(tbl, out, compression="zstd")
    print(f"wrote {tbl.num_rows:,} rows -> {out}", flush=True)


if __name__ == "__main__":
    main()
