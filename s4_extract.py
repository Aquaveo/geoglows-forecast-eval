"""Stage 4 -- fetch the planned chunks and extract the reaches we want.

This is the whole cost of the run. Everything else is minutes; this is hours.
Measured on this machine: ~84 MB/s sustained, saturating at 16 concurrent
streams (32 and 48 were no faster). Decompression is ~6 ms per 40 MB chunk, so
CPU is idle and threads -- not processes -- are the right tool.

Work is ordered DATE-MAJOR, for two reasons: all the chunks for one init date
share a store, and a partial run is then a complete answer for a date range
rather than a ragged subset of every event.

Nothing is cached to disk except the extracts. A chunk is streamed, decoded,
stripped of the handful of reaches we need, and dropped -- so the terabyte of
transfer never lands anywhere. What persists is [51 members, 120 steps] per
reach-init, 24.5 KB each, written one .npz per init date.

Resume is per date: a date is recorded complete only after its file is written,
so re-running skips finished dates and redoes nothing by halves. The checkpoint
is tied to a PLAN FINGERPRINT, because a date's extract holds only the reaches
that plan wanted on that date. A wider plan -- lower RP floor, tier B, a longer
ladder -- needs the same dates again for different reaches, so reusing the old
checkpoint would silently skip them. A mismatch stops the run rather than
guessing; `--reset` clears the checkpoint and the extracts and starts over.
"""

from __future__ import annotations

import argparse
import collections
import datetime as dt
import hashlib
import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pyarrow.parquet as pq

import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))

import config as C
import forecast as F

EPOCH = dt.date(1970, 1, 1)


def date_signature(rows: list[dict]) -> str:
    """Fingerprint the REACH SET one date asks for.

    A date's extract holds exactly the reaches its plan wanted on that date, so
    that reach set -- not the plan as a whole -- is what decides whether the
    file on disk still satisfies the current plan.

    The signature used to be global, over every (date, chunk, idx) triple. That
    conflated two different changes. Widening the REACHES genuinely invalidates
    the dates already fetched. Widening the DATES does not: the reaches wanted
    on an already-finished date are identical, its extract is still complete,
    and only the new dates need fetching. Under the old guard a second pass
    over more dates refused to resume and refetched everything for nothing.
    """
    h = hashlib.sha1()
    for key in sorted({(r["chunk"], r["idx"]) for r in rows}):
        h.update(f"{key[0]}:{key[1]}\n".encode())
    return h.hexdigest()[:16]


def check_signature(by_date: dict[str, list[dict]], reset: bool) -> None:
    """Keep the finished dates whose reach set is unchanged; drop the rest."""
    if reset:
        n = len(load_done())
        for f in C.EXTRACTS.glob("*.npz"):
            f.unlink()
        C.CHECKPOINT.unlink(missing_ok=True)
        C.CHECKPOINT_SIG.unlink(missing_ok=True)
        print(f"--reset: cleared {n:,} checkpointed dates and their extracts")
        return

    done = load_done()
    if not done:
        return

    stale, unsigned = [], []
    for d, sig in done.items():
        want = date_signature(by_date[d]) if d in by_date else None
        if want is None:            # the new plan does not want this date at all
            continue
        if not sig:
            unsigned.append(d)
        elif sig != want:
            stale.append(d)

    if unsigned:
        raise SystemExit(
            f"{len(unsigned):,} checkpointed dates predate per-date signatures, so "
            "whether their\nextracts match this plan cannot be established. Re-run "
            "with --reset to start clean."
        )
    if stale:
        for d in stale:
            (C.EXTRACTS / f"{d.replace('-', '')}.npz").unlink(missing_ok=True)
        keep = {d: s for d, s in done.items() if d not in set(stale)}
        C.CHECKPOINT.write_text("".join(f"{d}\t{s}\n" for d, s in sorted(keep.items())))
        print(f"{len(stale):,} dates wanted a different reach set and were dropped; "
              f"{len(keep):,} kept")


def load_done() -> dict[str, str]:
    """date -> reach-set signature. An empty signature means a legacy line."""
    if not C.CHECKPOINT.exists():
        return {}
    out = {}
    for ln in C.CHECKPOINT.read_text().splitlines():
        ln = ln.strip()
        if not ln:
            continue
        date, _, sig = ln.partition("\t")
        out[date] = sig
    return out


def mark_done(date: str, sig: str = "") -> None:
    with C.CHECKPOINT.open("a") as fh:
        fh.write(f"{date}\t{sig}\n")


def extract_batch(dates: list[str], by_date: dict[str, list[dict]]):
    """Fetch every chunk a GROUP of dates needs, in one pool.

    Grouping matters for narrow plans. A high-return-period selection touches
    ~8 chunks per date, so a strictly date-at-a-time pool would leave 16 workers
    mostly idle and run at a fraction of the measured 84 MB/s. The full Tier A
    plan averages ~87 chunks per date and would not notice; the narrow ones do.
    """
    jobs = []
    for d in dates:
        for chunk in sorted({r["chunk"] for r in by_date[d]}):
            jobs.append((d, chunk))

    per_date: dict[str, dict] = {
        d: {"q": [], "meta": {k: [] for k in ("river_id", "gid", "eid", "column", "idx")}}
        for d in dates
    }
    rows_by: dict[tuple[str, int], list[dict]] = collections.defaultdict(list)
    for d in dates:
        for r in by_date[d]:
            rows_by[(d, r["chunk"])].append(r)

    nbytes = 0

    def one(job):
        date_s, chunk = job
        arr, nb = F.fetch_chunk(dt.date.fromisoformat(date_s), chunk)
        return date_s, nb, [(r, F.extract(arr, r["column"]).copy())
                            for r in rows_by[(date_s, chunk)]]

    with ThreadPoolExecutor(max_workers=C.WORKERS) as ex:
        for date_s, nb, got in ex.map(one, jobs):
            nbytes += nb
            slot = per_date[date_s]
            for r, series in got:
                slot["q"].append(series)
                for k in slot["meta"]:
                    slot["meta"][k].append(r[k])

    out = {}
    for d, slot in per_date.items():
        q = (np.stack(slot["q"]).astype("float32") if slot["q"]
             else np.zeros((0, C.N_MEMBERS, C.N_STEPS), "float32"))
        out[d] = (q, slot["meta"])
    return out, nbytes


def write_observed(con_path: str | None = None) -> None:
    """Daily observed discharge over each event's scoring window.

    Wide enough to cover every forecast the ladder fetches: the earliest run is
    MAX_LEAD_DAYS before onset and the latest reaches MAX_LEAD_DAYS past the end.
    """
    import duckdb

    pad = C.MAX_LEAD_DAYS + C.OBS_PAD_DAYS
    con = duckdb.connect(str(C.OUT / "work.duckdb"))
    con.execute(f"pragma threads={C.DUCKDB_THREADS}")
    con.execute(f"attach '{C.require_gauge_db()}' as g (read_only)")
    con.execute(
        f"""
        copy (
          select e.gid, e.eid, (m.time/86400)::int as day, m.discharge
          from inventory e
          join g.measurements m on m.gid = e.gid
          where m.discharge is not null
            and (m.time/86400)::int between e.start_day - {pad} and e.end_day + {pad}
        ) to '{C.OBSERVED}' (format parquet)
        """
    )
    n = con.execute(f"select count(*) from read_parquet('{C.OBSERVED}')").fetchall()[0][0]
    print(f"wrote {C.OBSERVED}  ({n:,} daily observations)")


def write_climatology() -> None:
    """The gauge's own record, restricted to the event's season.

    RPSS and CRPSS are skill scores, and a skill score is meaningless without a
    reference. `references.ts` builds both from a historical TimeSeries; passing
    null -- which this harness did at first -- makes rpss null 100% of the time,
    measured over 48,525 per-lead records.

    `seasonalClimatology` keeps only historical days within CLIMATOLOGY_WINDOW_DAYS
    (15) of a scored observation's calendar date, so filtering to that season here
    is EXACT, not an approximation: it is the same filter, applied earlier, to
    avoid carrying 55 million rows into the bundles. The event's own days are a
    few tenths of a percent of its reference and are left in, because dropping
    them would be our own methodological choice rather than the app's.
    """
    import duckdb

    pad = C.MAX_LEAD_DAYS + C.OBS_PAD_DAYS
    half = 15                      # CLIMATOLOGY_WINDOW_DAYS in src/lib
    con = duckdb.connect(str(C.OUT / "work.duckdb"))
    con.execute(f"pragma threads={C.DUCKDB_THREADS}")
    con.execute(f"attach '{C.require_gauge_db()}' as g (read_only)")
    con.execute(
        f"""
        copy (
          with w as (
            select gid, eid,
                   dayofyear(date '1970-01-01' + (start_day - {pad})) as lo,
                   dayofyear(date '1970-01-01' + (end_day   + {pad})) as hi,
                   (end_day + {pad}) - (start_day - {pad}) + 1 as span
            from inventory
          ),
          b as (
            select gid, eid, span,
                   ((lo - {half} - 1) % 366 + 366) % 366 + 1 as a,
                   ((hi + {half} - 1) % 366 + 366) % 366 + 1 as b
            from w
          )
          select b.gid, b.eid, (m.time/86400)::int as day, m.discharge
          from b
          join g.measurements m on m.gid = b.gid
          where m.discharge is not null
            and (
              b.span >= 366
              or (b.a <= b.b and dayofyear(date '1970-01-01' + (m.time/86400)::int)
                                   between b.a and b.b)
              or (b.a >  b.b and (dayofyear(date '1970-01-01' + (m.time/86400)::int) >= b.a
                               or dayofyear(date '1970-01-01' + (m.time/86400)::int) <= b.b))
            )
        ) to '{C.CLIMATOLOGY}' (format parquet)
        """
    )
    n, g = con.execute(
        f"select count(*), count(distinct gid) from read_parquet('{C.CLIMATOLOGY}')"
    ).fetchall()[0]
    mb = C.CLIMATOLOGY.stat().st_size / 1e6
    print(f"wrote {C.CLIMATOLOGY}  ({n:,} seasonal days over {g:,} gauges, {mb:,.0f} MB)")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--limit-dates", type=int, default=0,
                    help="stop after this many init dates (for a smoke test)")
    ap.add_argument("--reset", action="store_true",
                    help="discard the checkpoint and extracts and start over")
    ap.add_argument("--observed-only", action="store_true")
    ap.add_argument("--skip-observed", action="store_true")
    args = ap.parse_args()

    C.ensure_out()
    if not args.skip_observed:
        write_observed()
    if args.observed_only:
        return

    plan = pq.read_table(C.PLAN).to_pylist()

    by_date: dict[str, list[dict]] = collections.defaultdict(list)
    for r in plan:
        by_date[r["date"]].append(r)

    check_signature(by_date, args.reset)
    done = load_done()
    dates = sorted(d for d in by_date if d not in done)
    if args.limit_dates:
        dates = dates[: args.limit_dates]

    total_chunks = sum(len({r["chunk"] for r in by_date[d]}) for d in dates)
    print(f"{len(by_date):,} init dates in the plan, {len(done):,} already done")
    print(f"fetching {len(dates):,} dates / {total_chunks:,} chunks "
          f"with {C.WORKERS} workers")

    t0 = time.time()
    bytes_in = 0
    n_series = 0
    done_dates = 0

    # Group dates until the batch holds enough chunks to keep every worker busy.
    target = C.WORKERS * 4
    batches: list[list[str]] = []
    cur: list[str] = []
    cur_n = 0
    for d in dates:
        cur.append(d)
        cur_n += len({r["chunk"] for r in by_date[d]})
        if cur_n >= target:
            batches.append(cur)
            cur, cur_n = [], 0
    if cur:
        batches.append(cur)

    for batch in batches:
        results, nb = extract_batch(batch, by_date)
        bytes_in += nb
        for date_s, (q, meta) in results.items():
            date = dt.date.fromisoformat(date_s)
            np.savez_compressed(
                C.EXTRACTS / f"{date:%Y%m%d}.npz",
                q=q,
                **{k: np.asarray(v) for k, v in meta.items()},
            )
            mark_done(date_s, date_signature(by_date[date_s]))
            n_series += len(q)
            done_dates += 1
        el = time.time() - t0
        eta = (el / max(done_dates, 1)) * (len(dates) - done_dates)
        print(f"  {done_dates:,}/{len(dates):,} dates  {bytes_in/1e9:,.1f} GB  "
              f"{bytes_in/el/1e6:,.0f} MB/s  {n_series:,} series  "
              f"eta {eta/3600:,.1f} h", flush=True)

    el = max(time.time() - t0, 1e-9)
    print(f"\ndone: {n_series:,} reach-inits from {bytes_in/1e9:,.1f} GB "
          f"in {el/3600:.2f} h ({bytes_in/el/1e6:,.0f} MB/s)")
    print(f"extracts in {C.EXTRACTS}")


if __name__ == "__main__":
    main()
