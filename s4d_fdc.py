"""Flow-duration curves, so the panels can be drawn in percentiles not m3/s.

A discharge axis is unreadable across gauges: 0.4 m3/s is a drought on one
river and a flood on another, and one panel pooling both wastes its whole axis
on the big river. Expressing a flow as its position in that river's own record
makes every gauge comparable on one 0-100 scale.

Two curves per gauge, because the two axes of the ensemble panel are not the
same quantity:

    gauge  -- percentiles of the GAUGE's observed daily record. The right
              transform for the observation.
    model  -- percentiles of RFS's own retrospective at the reach the gauge is
              assigned to. The right transform for the members, for the same
              reason stage 5c thresholds them on the model's return levels:
              scoring the model's discharge against the gauge's distribution
              charges the forecast for the model's reach-level bias before the
              weather is considered.

Using the gauge curve on both axes is also meaningful -- it is one monotone
transform applied to both, so no point crosses the 1:1 line and the picture
says exactly what the m3/s picture said, only legibly. Using the model curve on
the forecast axis is the plot-level twin of the split thresholds, and points DO
move. The panel offers both; neither is the default truth.

Writes `fdc.parquet`: gid, gauge_fdc[101], model_fdc[101] -- the discharge at
percentile 0, 1, ... 100. Mapping a flow back to a percentile is an interp
against those breakpoints.
"""
import os
import time
from pathlib import Path as _Path
import sys as _sys

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import config as C

OUT_NAME = "fdc.parquet"
NP = 101                                   # percentile 0..100 inclusive
GRID = np.arange(NP, dtype="float64")
RETRO = _Path(os.environ.get(
    "GAUGE_EVAL_RETRO",
    "/home/rhuber/development/geoglows-evax/.gauge-eval-full"))


def gauge_curves():
    """One flow-duration curve per gauge, from its own observed daily record."""
    import duckdb
    con = duckdb.connect()
    con.execute(f"pragma threads={C.DUCKDB_THREADS}")
    qs = ", ".join(f"{p/100:.2f}" for p in range(NP))
    t = con.sql(f"""
        select gid, quantile_cont(discharge, [{qs}]) as fdc
        from read_parquet('{C.OUT / "observed_grid.parquet"}')
        where discharge is not null and discharge >= 0
        group by gid order by gid""").to_arrow_table()
    gid = t.column("gid").to_numpy()
    fdc = np.array([np.asarray(r) for r in t.column("fdc").to_pylist()],
                   dtype="float32")
    return gid, fdc


def model_curves(gid_want):
    """One curve per gauge from the retrospective at its assigned reach.

    Several gauges can sit on one reach, so the reach curves are computed once
    and then handed to every gauge that points at them.
    """
    mt = pq.read_table(C.OUT / "gauges_grid_model.parquet",
                       columns=["gid", "river_id"])
    g = mt.column("gid").to_numpy()
    riv = mt.column("river_id").to_numpy(zero_copy_only=False)

    rr = pq.read_table(RETRO / "retro_reaches.parquet")
    r_id = rr.column("river_id").to_numpy()
    r_row = rr.column("row").to_numpy()
    order = np.argsort(r_id)
    r_id, r_row = r_id[order], r_row[order]

    A = np.load(RETRO / "retro_daily.npy", mmap_mode="r")

    # Which reach rows are actually needed, each computed once.
    want = np.unique(riv[np.isfinite(riv.astype("float64"))].astype("int64")) \
        if riv.dtype.kind == "f" else np.unique(riv[riv != None])  # noqa: E711
    pos = np.searchsorted(r_id, want)
    pos_c = np.clip(pos, 0, r_id.size - 1)
    hit = (pos_c < r_id.size) & (r_id[pos_c] == want)
    want, rows = want[hit], r_row[pos_c[hit]]
    print(f"  {want.size:,} distinct reaches carry a retrospective", flush=True)

    curves = np.full((want.size, NP), np.nan, dtype="float32")
    CH = 512
    t0 = time.time()
    for s in range(0, want.size, CH):
        sl = rows[s:s + CH]
        blk = np.asarray(A[sl], dtype="float32")
        blk = np.where(np.isfinite(blk), blk, np.nan)
        curves[s:s + CH] = np.nanpercentile(blk, GRID, axis=1).T
        if (s // CH) % 5 == 0:
            print(f"    {min(s+CH, want.size):,}/{want.size:,}  "
                  f"{time.time()-t0:.0f}s", flush=True)

    # hand each gauge its reach's curve
    out = np.full((gid_want.size, NP), np.nan, dtype="float32")
    gpos = np.searchsorted(g, gid_want) if (np.diff(g) >= 0).all() else None
    if gpos is None:
        o = np.argsort(g); g, riv = g[o], riv[o]
        gpos = np.searchsorted(g, gid_want)
    gpos_c = np.clip(gpos, 0, g.size - 1)
    ok = (g[gpos_c] == gid_want)
    rv = np.where(ok, riv[gpos_c], -1).astype("int64")
    p2 = np.searchsorted(want, rv)
    p2c = np.clip(p2, 0, max(want.size - 1, 0))
    ok2 = ok & (want.size > 0) & (want[p2c] == rv)
    out[ok2] = curves[p2c[ok2]]
    return out


def main() -> None:
    C.ensure_out()
    t0 = time.time()
    print("gauge flow-duration curves ...", flush=True)
    gid, gfdc = gauge_curves()
    print(f"  {gid.size:,} gauges   {time.time()-t0:.0f}s", flush=True)

    print("model flow-duration curves ...", flush=True)
    mfdc = model_curves(gid)
    have = np.isfinite(mfdc[:, -1])
    print(f"  {int(have.sum()):,} gauges carry a model curve", flush=True)

    # Variable-length lists, not fixed-size: a fixed_size_list writes a
    # missing curve as an empty list rather than a null, and the file then
    # fails to read back at all.
    bad = [i for i, r in enumerate(gfdc) if len(r) != NP]
    if bad:
        raise SystemExit(f"{len(bad)} gauge curves are not {NP} long "
                         f"(first gid {gid[bad[0]]})")
    tbl = pa.table({
        "gid": pa.array(gid, pa.int64()),
        "gauge_fdc": pa.array([r.tolist() for r in gfdc],
                              pa.list_(pa.float32())),
        "model_fdc": pa.array([r.tolist() if h else None
                               for r, h in zip(mfdc, have)],
                              pa.list_(pa.float32())),
    })
    out = C.OUT / OUT_NAME
    pq.write_table(tbl, out, compression="zstd")
    print(f"\nwrote {out}  ({tbl.num_rows:,} gauges, "
          f"{out.stat().st_size/1e6:.1f} MB, {(time.time()-t0)/60:.1f} min)")


if __name__ == "__main__":
    main()
