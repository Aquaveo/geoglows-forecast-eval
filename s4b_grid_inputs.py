"""Stage 4b -- the observation side of a comprehensive run.

The event pipeline builds both of these per EVENT: `observed.parquet` holds the
days around each flood, and `climatology.parquet` holds that event's season
pooled across years. Neither shape works for a grid run, which scores every
gauge on every day whether anything happened or not.

Two files are written.

OBSERVED  (gid, day, discharge) for every eligible gauge inside the archive
window. 16.4M rows, ~100 MB. This is just the truth, unaggregated.

CLIMATOLOGY QUANTILES  (gid, doy, q...) -- the reference a skill score needs.

The app's `seasonalClimatology` keeps historical values whose day-of-year falls
within CLIMATOLOGY_WINDOW_DAYS (15) of the day being scored, so the reference
depends on (gauge, day-of-year) and nothing else. There are only 366 of those
per gauge, while the raw record behind them is 404 MILLION rows -- so the
reference is computed once here rather than re-derived per scored day.

It is stored as quantiles rather than as the raw sample. The sample for one
(gauge, doy) is ~1,400 values and storing them all would be ~5 GB; these
quantiles are ~650 MB and hold in memory, which is what lets the scorer run
without touching disk per day. The levels are deliberately dense in the tails,
because that is where a flood forecast is judged -- a uniform 10% grid would
represent the top 1% of the distribution with a single point.

The approximation is small but it IS an approximation, and it is the one place
a grid CRPSS differs from an event CRPSS computed on the same data. The levels
are written to the file's metadata so the choice is auditable rather than
implicit.
"""

from __future__ import annotations

import argparse
import datetime as dt
import time

import duckdb
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))

import config as C
import forecast as F

# Dense at both ends: floods live in the top percent, and low-flow verification
# -- which this dataset finally makes possible -- lives in the bottom one.
LEVELS = np.array([0, 1, 2, 5, 10, 20, 30, 40, 50, 60, 70, 80, 90, 95, 98, 99, 99.5, 100],
                  dtype="float64")
HALF = 15                       # CLIMATOLOGY_WINDOW_DAYS in src/lib

OBSERVED_GRID = "observed_grid.parquet"
CLIMATOLOGY_Q = "climatology_q.parquet"
GAUGES_GRID = "gauges_grid.parquet"

ELIGIBLE = """
    select gid from g.locations
    where river_status = 'assigned' and n_discharge > 0
      and final_river_id is not null
      and latitude is not null and longitude is not null
      and last_time >= epoch(date '{start}')
"""


def connect(threads: int):
    con = duckdb.connect()
    con.execute(f"pragma threads={threads}")
    con.execute(f"attach '{C.require_gauge_db()}' as g (read_only)")
    return con


def write_observed_grid(threads: int) -> None:
    arch_start, _, _ = F.archive_bounds()
    out = C.OUT / OBSERVED_GRID
    con = connect(threads)
    t0 = time.time()
    con.execute(f"""
        copy (
          select m.gid, (m.time/86400)::int as day, m.discharge::float as discharge
          from g.measurements m
          semi join ({ELIGIBLE.format(start=arch_start.isoformat())}) e on e.gid = m.gid
          where m.discharge is not null
            and m.time >= epoch(date '{arch_start.isoformat()}')
          order by m.gid, day
        ) to '{out}' (format parquet, compression zstd)
    """)
    n, gauges = con.execute(
        f"select count(*), count(distinct gid) from read_parquet('{out}')").fetchone()
    print(f"wrote {out}")
    print(f"  {n:,} daily observations over {gauges:,} gauges, "
          f"{out.stat().st_size/1e6:,.0f} MB, {time.time()-t0:.0f}s")


def write_climatology_quantiles(threads: int, batch_gauges: int) -> None:
    """Per (gauge, day-of-year), the quantiles of a +/-15 day seasonal window.

    Done gauge by gauge in numpy rather than in SQL. The SQL way is to explode
    every measurement into the 31 day-of-year windows that contain it, which
    turns 404M rows into 12.5 BILLION. Per gauge the same thing is a sort and
    366 slices of a doubled array -- milliseconds.
    """
    arch_start, _, _ = F.archive_bounds()
    out = C.OUT / CLIMATOLOGY_Q
    con = connect(threads)

    gids = [r[0] for r in con.execute(
        ELIGIBLE.format(start=arch_start.isoformat()) + " order by gid").fetchall()]
    print(f"climatology reference for {len(gids):,} gauges, "
          f"{len(LEVELS)} levels x 366 days of year")

    writer = None
    t0 = time.time()
    done = n_rows = 0
    for i in range(0, len(gids), batch_gauges):
        batch = gids[i:i + batch_gauges]
        df = con.execute(f"""
            select gid,
                   dayofyear(epoch_ms((time)*1000)::date) as doy,
                   discharge::double as q
            from g.measurements
            where gid in ({",".join(str(g) for g in batch)})
              and discharge is not null
            order by gid, doy
        """).df()
        if df.empty:
            continue
        out_rows = {"gid": [], "doy": [], "n": []}
        qcols = {f"q{str(l).replace('.', '_')}": [] for l in LEVELS}
        for gid, grp in df.groupby("gid", sort=False):
            doy = grp.doy.to_numpy()
            val = grp.q.to_numpy()
            # Circular window: double the year so doy 1 can see doy 360.
            order = np.argsort(doy, kind="stable")
            doy, val = doy[order], val[order]
            doy2 = np.concatenate([doy - 366, doy, doy + 366])
            val2 = np.concatenate([val, val, val])
            for d in range(1, 367):
                lo = np.searchsorted(doy2, d - HALF, "left")
                hi = np.searchsorted(doy2, d + HALF, "right")
                s = val2[lo:hi]
                if s.size == 0:
                    continue
                qs = np.percentile(s, LEVELS)
                out_rows["gid"].append(int(gid))
                out_rows["doy"].append(d)
                out_rows["n"].append(int(s.size))
                for l, v in zip(LEVELS, qs):
                    qcols[f"q{str(l).replace('.', '_')}"].append(float(v))
        tbl = pa.Table.from_pydict(
            {**{k: pa.array(v) for k, v in out_rows.items()},
             **{k: pa.array(v, pa.float32()) for k, v in qcols.items()}},
            metadata={b"levels": ",".join(str(l) for l in LEVELS).encode(),
                      b"window_days": str(HALF).encode()},
        )
        if writer is None:
            writer = pq.ParquetWriter(out, tbl.schema, compression="zstd")
        writer.write_table(tbl)
        n_rows += tbl.num_rows
        done += len(batch)
        el = time.time() - t0
        print(f"  {done:,}/{len(gids):,} gauges  {n_rows:,} rows  "
              f"{el/60:.1f} min  eta {(len(gids)-done)*el/max(done,1)/60:.1f} min",
              flush=True)
    if writer:
        writer.close()
    print(f"wrote {out}  ({n_rows:,} rows, {out.stat().st_size/1e6:,.0f} MB)")


def _rp_expr(rp: float, mu: str = "mu", sd: str = "sd") -> str:
    """Gumbel Type-I by method of moments -- character for character what
    s1_inventory uses, so a threshold here and a threshold there are the same
    number. Copied rather than imported because importing stage 1 would pull in
    the whole event inventory for six columns.

A level at or below zero is NULL, not clamped and not kept.

    Gumbel is unbounded below, so the fit can place a return level under the
    physical floor. Only the 2-year level realistically can: its sigma
    coefficient is negative (0.7797*y_2 - 0.45 = -0.1642), so Q2 FALLS as the
    fitted spread grows, and it takes a long record of an intermittent river to
    get there.

    Keeping the negative number is the dangerous outcome here, worse than in
    the app. Every event in this pipeline is an excursion above rp2, so a
    negative rp2 makes `discharge > rp2` true for every reading the gauge ever
    took: the whole record becomes one flood. NULL makes the comparison NULL,
    the gauge yields no events, and the CASE ladder that classifies an event by
    return period falls through instead of matching.

    Mirrors `returnPeriodsFromSeries` in src/lib/gumbel.ts, which omits the key
    rather than clamping, for the same reason. gumbel.ts is NOT vendored, so
    vendor/sync.sh cannot catch a divergence here -- this comment is the only
    thing holding the two together.
    """
    q = f"-ln(-ln(1-1/{rp}))*{sd}*0.7797 + {mu} - 0.45*{sd}"
    return f"case when ({q}) > 0 then ({q}) end"


def write_gauge_fits(threads: int) -> None:
    """Each eligible gauge's own return levels, for the threshold scores.

    Brier, reliability and the contingency family all need a level to be above
    or below. The event pipeline fits only the gauges that had a flood, because
    that is all it looks at; a comprehensive run scores gauges that never
    flooded at all and still needs their levels to ask whether the forecast
    correctly said nothing would happen.

    `stddev_pop` matches the ddof=0 the TypeScript uses to mirror np.std, and
    year() on the UTC timestamp matches annualMaxima()'s getUTCFullYear. Both
    details decide which annual maximum lands in which year.
    """
    arch_start, _, _ = F.archive_bounds()
    out = C.OUT / GAUGES_GRID
    con = connect(threads)
    rp_cols = ",\n               ".join(
        f"{_rp_expr(float(rp))} as rp{rp}" for rp in C.RP_LEVELS)
    t0 = time.time()
    con.execute(f"""
        copy (
          with q as ({ELIGIBLE.format(start=arch_start.isoformat())}),
          am as (
            select m.gid,
                   year(timestamp '1970-01-01' + to_seconds(m.time)) as yr,
                   max(m.discharge) as amax
            from g.measurements m semi join q on q.gid = m.gid
            where m.discharge is not null
            group by 1, 2
          ),
          fit as (
            select gid, count(*) as nyears, min(yr) as first_yr, max(yr) as last_yr,
                   avg(amax) as mu, stddev_pop(amax) as sd
            from am group by gid
            having count(*) >= {C.TIER_B_MIN_MAXIMA} and stddev_pop(amax) > 0
          )
          select gid, nyears, first_yr, last_yr, mu, sd,
                 {rp_cols},
                 case when nyears >= {C.TIER_A_MIN_MAXIMA} then 'A' else 'B' end as tier
          from fit
        ) to '{out}' (format parquet, compression zstd)
    """)
    n, a = con.execute(
        f"select count(*), sum(case when tier='A' then 1 else 0 end) "
        f"from read_parquet('{out}')").fetchone()
    print(f"wrote {out}")
    print(f"  {n:,} gauges fitted ({a:,} tier A, {n-a:,} tier B), "
          f"{out.stat().st_size/1e6:,.0f} MB, {time.time()-t0:.0f}s")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--observed-only", action="store_true")
    ap.add_argument("--climatology-only", action="store_true")
    ap.add_argument("--fits-only", action="store_true")
    ap.add_argument("--threads", type=int, default=4,
                    help="DuckDB threads; keep low while a fetch is running")
    ap.add_argument("--batch-gauges", type=int, default=400)
    args = ap.parse_args()

    C.ensure_out()
    only = args.observed_only or args.climatology_only or args.fits_only
    if args.observed_only or not only:
        write_observed_grid(args.threads)
    if args.fits_only or not only:
        write_gauge_fits(args.threads)
    if args.climatology_only or not only:
        write_climatology_quantiles(args.threads, args.batch_gauges)


if __name__ == "__main__":
    main()
