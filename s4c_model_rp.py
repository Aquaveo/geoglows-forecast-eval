"""Stage 4c -- the MODEL's own return levels, keyed by gauge.

The grid scores threshold two different things, and from this stage on they use
two different reference distributions:

  * the forecast side  -- what share of the 51 members is above the level --
    uses the levels fitted to RFS's own retrospective for that reach;
  * the observation side -- did the river actually flood -- keeps the levels
    fitted to the gauge's own annual maxima.

Each series is therefore measured against its own climatology, which is what
GloFAS and EFAS do. The alternative, asking whether the real river passed the
MODEL's 2-year level, has no hydrological meaning on a reach where the model
runs low: it fires on ordinary flows. The alternative in the other direction --
the gauge's level on both sides, which is what this pipeline did until now --
charges the forecast for the model's reach-level bias before it has said
anything about the weather.

Input is `sim_return_periods.parquet` (stage 2b), which is keyed by river_id;
this joins it onto gid through the gauge database's reach assignment.
"""
from __future__ import annotations

import os
from pathlib import Path as _Path

import duckdb
import pyarrow.parquet as pq

import config as C

RP_COLS = (2, 5, 10, 25, 50, 100)
OUT_NAME = "gauges_grid_model.parquet"

# Stage 2b writes exactly this file into the run directory, so that is the
# default. It used to point at one machine's home directory, in a DIFFERENT
# repository, which made the obvious default -- the output of the stage that
# produces it -- unreachable without setting an environment variable nobody
# had been told about.
SIM_RP = _Path(os.environ.get("GAUGE_EVAL_SIM_RP", C.OUT / "sim_return_periods.parquet"))


def main() -> None:
    C.ensure_out()
    grid = C.OUT / "gauges_grid.parquet"
    if not grid.exists():
        raise SystemExit(f"missing {grid} -- run `run.py grid-inputs` first")
    if not SIM_RP.exists():
        raise SystemExit(f"missing {SIM_RP} -- run stage 2b, or set "
                         f"GAUGE_EVAL_SIM_RP")

    con = duckdb.connect(str(C.GAUGE_DB), read_only=True)
    con.execute(f"pragma threads={C.DUCKDB_THREADS}")
    sel = ", ".join(f"s.sim_rp{rp} as rp{rp}" for rp in RP_COLS)
    q = f"""
    with g as (select gid from read_parquet('{grid}')),
         l as (select gid, final_river_id as river_id from locations
               where final_river_id is not null),
         s as (select * from read_parquet('{SIM_RP}'))
    select g.gid, l.river_id, {sel}
    from g left join l using (gid)
           left join s on s.river_id = l.river_id
    order by g.gid
    """
    t = con.execute(q).to_arrow_table()
    con.close()

    out = C.OUT / OUT_NAME
    pq.write_table(t, out, compression="zstd")

    import pyarrow.compute as pc
    rp2 = t.column("rp2")
    have = pc.sum(pc.and_(pc.is_valid(rp2), pc.greater(rp2, 0))).as_py() or 0
    print(f"wrote {out}")
    print(f"  {t.num_rows:,} grid gauges, {have:,} with a model return level "
          f"({100.0*have/max(t.num_rows,1):.1f}%)")
    print(f"  gauges without one keep no threshold score -- they are dropped "
          f"from Brier, reliability and RPS, not scored on gauge levels")


if __name__ == "__main__":
    main()
