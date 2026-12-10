"""Stage 3b -- plan a COMPREHENSIVE run: every eligible gauge, every init date.

Stage 3 plans from the event inventory: it picks (reach, init) pairs by their
distance from a flood. This plans the opposite way. There is no event anchor --
every gauge that could be verified is fetched on every init date in the grid,
so the result can answer the questions an event-only sample structurally
cannot: false alarm rate, reliability, ROC, and anything else that needs the
days on which nothing happened.

WHY THIS COSTS SO LITTLE MORE THAN THE EVENT RUN

One Qout chunk holds 686 reaches and you pay for all of them however few you
want. The event run used 1,913 chunks to reach 13,484 reaches -- 7 per chunk.
Widening to every eligible gauge reaches 23,338 reaches in 2,356 chunks, which
is 1.23x the chunks for 1.7x the reaches. The waste was already paid for.

ELIGIBILITY

A gauge is in if it is `assigned` to a reach, records discharge, has
coordinates, and its record reaches into the archive window. A gauge whose
record stopped in 2003 cannot verify a 2024 forecast however good its history.

THE DATE GRID

Defaults to the IFS medium-range re-forecast schedule -- the 1st, 5th, 9th,
13th, 17th, 21st, 25th and 29th of each month, 29 February excluded. That is
not an arbitrary subsample: it is the cadence the re-forecasts will arrive on,
so a number computed now and a number computed then sit on the same calendar
dates and pool instead of interleave. `--all-dates` takes every init instead,
and `--stride N` keeps every Nth date of whichever grid is chosen, which is how
a cheap first pass is planned before the full one.

Writes fetch_plan.parquet in the same schema stage 3 uses, so stage 4 reads it
unchanged. Event columns are filled with sentinels: there is no event here.
"""

from __future__ import annotations

import argparse
import datetime as dt

import duckdb
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))

import config as C
import forecast as F

GRID_DAYS = (1, 5, 9, 13, 17, 21, 25, 29)


def eligible_reaches(arch_start: dt.date):
    """Gauges that could verify a forecast, and the reaches they sit on."""
    con = duckdb.connect()
    con.execute(f"attach '{C.require_gauge_db()}' as g (read_only)")
    df = con.execute(f"""
        select final_river_id as river_id, min(gid) as gid, count(*) as n_gauges
        from g.locations
        where river_status = 'assigned' and n_discharge > 0
          and final_river_id is not null
          and latitude is not null and longitude is not null
          and last_time >= epoch(date '{arch_start.isoformat()}')
        group by 1
    """).df()
    return df


def grid_dates(have: set[dt.date], all_dates: bool, stride: int) -> list[dt.date]:
    ds = sorted(have)
    if not all_dates:
        ds = [d for d in ds if d.day in GRID_DAYS and not (d.month == 2 and d.day == 29)]
    return ds[::stride] if stride > 1 else ds


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--all-dates", action="store_true",
                    help="every init in the archive, not the re-forecast grid")
    ap.add_argument("--stride", type=int, default=1,
                    help="keep every Nth date of the chosen grid (a cheap first pass)")
    ap.add_argument("--max-reaches", type=int, default=0,
                    help="cap the reach set for a smoke test")
    args = ap.parse_args()

    C.ensure_out()
    arch_start, arch_end, have = F.archive_bounds()

    df = eligible_reaches(arch_start)
    rivid = np.load(C.RIVID_NPY) if C.RIVID_NPY.exists() else F.fetch_rivid()
    pos = {int(r): i for i, r in enumerate(rivid)}

    rows_r = []
    unmapped = 0
    for rid, gid in zip(df.river_id, df.gid):
        i = pos.get(int(rid))
        if i is None:
            unmapped += 1
            continue
        rows_r.append((int(rid), int(gid), i, i // C.CHUNK_REACH, i % C.CHUNK_REACH))
    if args.max_reaches:
        rows_r = rows_r[: args.max_reaches]

    dates = grid_dates(have, args.all_dates, max(1, args.stride))

    rows = []
    for d in dates:
        ds = d.isoformat()
        for rid, gid, idx, chunk, col in rows_r:
            rows.append({
                "chunk": chunk, "date": ds, "column": col, "idx": idx,
                "river_id": rid, "gid": gid,
                # No event here. -1 is the sentinel the scorer reads as "grid".
                "eid": -1, "kind": "grid", "lead": -1,
                "start_day": -1, "end_day": -1, "rp_class": 0, "tier": "",
            })

    pq.write_table(pa.Table.from_pylist(rows), C.PLAN)

    pairs = {(r["chunk"], r["date"]) for r in rows}
    chunks = {r["chunk"] for r in rows}
    gb = len(pairs) * C.CHUNK_MB / 1000
    hrs = gb * 1000 / C.PLAN_RATE_MBPS / 3600

    print(f"COMPREHENSIVE PLAN  --  no event anchor, every eligible gauge")
    print(f"  grid                : {'every init' if args.all_dates else '1/5/9/13/17/21/25/29'}"
          f"{f', stride {args.stride}' if args.stride > 1 else ''}")
    print(f"  init dates          : {len(dates):,}  ({dates[0]} .. {dates[-1]})")
    print(f"  eligible reaches    : {len(rows_r):,}"
          + (f"   ({unmapped:,} absent from rivid)" if unmapped else ""))
    print(f"  gauges behind them  : {int(df.n_gauges.sum()):,}")
    print(f"  distinct chunks     : {len(chunks):,}"
          f"   ({len(rows_r)/len(chunks):.1f} of {C.CHUNK_REACH} reaches used per chunk)")
    print(f"  reach-inits         : {len(rows):,}")
    print(f"  chunk-fetches       : {len(pairs):,}")
    print(f"  estimated transfer  : {gb:,.0f} GB at ~{C.CHUNK_MB:.1f} MB/chunk")
    print(f"  estimated wall clock: {hrs:.1f} h at {C.PLAN_RATE_MBPS:.0f} MB/s")
    print(f"\n  extracts on disk    : ~{len(rows)*C.N_MEMBERS*C.N_STEPS*4/1e9:,.0f} GB "
          f"(3-hourly, all {C.N_MEMBERS} members)")
    print(f"wrote {C.PLAN}")


if __name__ == "__main__":
    main()
