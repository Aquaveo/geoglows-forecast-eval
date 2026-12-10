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
from retro_store import RetroStore, default_dirs

OUT_NAME = "fdc.parquet"
NP = 101                                   # percentile 0..100 inclusive
GRID = np.arange(NP, dtype="float64")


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

    Several gauges sit on one reach, so the reach curves are computed once and
    handed to every gauge that points at them. Reaches come from BOTH
    retrospective stores -- stage 7's event set and stage 7b's extension --
    through retro_store, which is why this now covers the whole every-day run
    rather than the 13,371 reaches the flood events happened to need.
    """
    mt = pq.read_table(C.OUT / "gauges_grid_model.parquet",
                       columns=["gid", "river_id"])
    g = mt.column("gid").to_numpy().astype("int64")
    riv = mt.column("river_id").to_numpy(zero_copy_only=False)
    order = np.argsort(g)
    g, riv = g[order], riv[order]

    # each gauge's reach, -1 where it has none
    gpos = np.clip(np.searchsorted(g, gid_want), 0, max(g.size - 1, 0))
    ok = (g.size > 0) & (g[gpos] == gid_want)
    rv = np.array([int(riv[i]) if (o and riv[i] is not None) else -1
                   for i, o in zip(gpos, ok)], dtype="int64")

    want = np.unique(rv[rv >= 0])
    print(f"  {want.size:,} distinct reaches under these gauges", flush=True)
    store = RetroStore(default_dirs())
    t0 = time.time()
    curves, have = store.percentiles(want, GRID)
    print(f"  {int(have.sum()):,} of them carry a retrospective  "
          f"{time.time()-t0:.0f}s", flush=True)

    out = np.full((gid_want.size, NP), np.nan, dtype="float32")
    p2 = np.clip(np.searchsorted(want, rv), 0, max(want.size - 1, 0))
    good = (rv >= 0) & (want.size > 0) & (want[p2] == rv) & have[p2]
    out[good] = curves[p2[good]]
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
