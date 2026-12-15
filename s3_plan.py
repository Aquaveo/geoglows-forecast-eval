"""Stage 3 -- decide which (chunk, date) pairs to download.

One Qout chunk is [52, 280, 686]: a single river costs a whole chunk and brings
685 neighbours with it. Because `rivid` runs in VPU and topological order and
gauge networks are spatially clustered, event reaches are far more concentrated
than their count suggests -- 13,145 reaches land in 1,893 chunks. So fetching is
planned as a DEDUPLICATED SET of (chunk, date) pairs, never per event.

Two kinds of init date per event:

  ladder        days before the event's start. This is the warning-time
                question: how far ahead did a run see the onset coming.
  continuation  for events that outlast a single run. A 00Z run covers 357 h =
                14 d 21 h, so the lead-1 run reaches start+13. Events longer
                than that get further inits every 14 days through the body, so
                every event day is covered at short lead. Costs ~1.3% more.

Note the ladder tops out at 14, not 15: a run initialised 15 days before an
event ends at 21:00 the day BEFORE it and never sees the event day at all.

Writes fetch_plan.parquet: one row per (chunk, date, river_id, event).
"""

from __future__ import annotations

import argparse
import datetime as dt

import pyarrow as pa
import pyarrow.parquet as pq

import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))

import config as C
import forecast as F

EPOCH = dt.date(1970, 1, 1)


def build_plan(ladder: str, tiers: tuple[str, ...], min_rp: int,
               complete_only: bool, include_overlong: bool,
               include_clipped: bool = False, min_years: float = 0.0):
    arch_start, arch_end, have = F.archive_bounds()
    leads = C.LADDERS[ladder]

    cols = ["gid", "eid", "river_id", "start_day", "end_day", "rp_class",
            "tier", "nyears", "obs_days", "window_days", "overlong"]
    # Added by a later stage 1; tolerated as missing so an older inventory still
    # plans, just without the clipped-onset filter.
    have_clipped = "onset_clipped" in pq.read_schema(C.INVENTORY).names
    if have_clipped:
        cols.append("onset_clipped")
    inv = pq.read_table(C.INVENTORY, columns=cols).to_pylist()
    imap = {
        r["river_id"]: (r["chunk"], r["column"], r["idx"])
        for r in pq.read_table(C.INDEX_MAP).to_pylist()
        if r["idx"] >= 0
    }

    rows = []
    kept = skipped_unmapped = skipped_filter = 0
    skipped_clipped = no_init = 0
    for e in inv:
        if e["rp_class"] < min_rp:
            skipped_filter += 1
            continue
        if min_years > 0:
            # PER-RUNG, not per-gauge. The published convention in flood
            # frequency analysis is not to extrapolate a fitted curve much
            # beyond twice the record length, with a floor of about ten years
            # below which the fit is not worth making at all. A gauge is
            # therefore admitted at the rung its own record supports, instead
            # of being admitted or refused whole on a single 20-maxima cut.
            #
            # It cuts both ways and that is the point. A fifteen-year gauge
            # that --tiers A refuses entirely is good to RP30 and contributes
            # at RP2; a twenty-five-year gauge that --tiers A trusts to RP100
            # is only good to RP50 and is refused at the top of the ladder.
            need = max(min_years, e["rp_class"] / 2.0)
            ny = e.get("nyears")
            if ny is None or ny < need:
                skipped_filter += 1
                continue
        elif e["tier"] not in tiers:
            skipped_filter += 1
            continue
        # An event whose flood began before the archive opened reports the window
        # edge as its onset, and every lead is measured back from that. Planning
        # it would produce runs whose leads are fiction -- and in practice all its
        # rungs fall outside the archive anyway, so it contributes nothing.
        if e.get("onset_clipped") and not include_clipped:
            skipped_clipped += 1
            continue
        if complete_only and e["obs_days"] < e["window_days"]:
            skipped_filter += 1
            continue
        if e["overlong"] and not include_overlong:
            skipped_filter += 1
            continue
        hit = imap.get(e["river_id"])
        if hit is None:
            skipped_unmapped += 1
            continue
        chunk, column, idx = hit
        start = EPOCH + dt.timedelta(days=int(e["start_day"]))
        end = EPOCH + dt.timedelta(days=int(e["end_day"]))
        if (end - start).days + 1 > C.MAX_EVENT_DAYS:
            end = start + dt.timedelta(days=C.MAX_EVENT_DAYS - 1)

        inits: list[tuple[dt.date, str, int]] = []
        for lead in leads:
            inits.append((start - dt.timedelta(days=lead), "ladder", lead))
        # Continuation: the shortest-lead run reaches start + (MAX_LEAD - 1).
        reach = start + dt.timedelta(days=C.MAX_LEAD_DAYS - 1)
        while reach < end:
            inits.append((reach, "continuation", 0))
            reach += dt.timedelta(days=C.CONTINUATION_STRIDE_DAYS)

        any_kept = False
        for init, kind, lead in inits:
            if init < arch_start or init > arch_end or init not in have:
                continue
            rows.append({
                "chunk": chunk, "date": init.isoformat(), "column": column,
                "idx": idx, "river_id": e["river_id"], "gid": e["gid"],
                "eid": e["eid"], "kind": kind, "lead": lead,
                "start_day": e["start_day"], "end_day": e["end_day"],
                "rp_class": e["rp_class"], "tier": e["tier"],
            })
            any_kept = True
        kept += 1 if any_kept else 0
        no_init += 0 if any_kept else 1

    pairs = {(r["chunk"], r["date"]) for r in rows}
    return rows, pairs, kept, skipped_unmapped, skipped_filter, skipped_clipped, no_init


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--ladder", default=C.DEFAULT_LADDER, choices=sorted(C.LADDERS))
    ap.add_argument("--tiers", default="A", help="comma-separated, e.g. A or A,B")
    ap.add_argument("--min-years", type=float, default=0.0,
                    help="replace --tiers with a per-rung record-length floor: "
                         "keep an event at RP R only where the gauge has at "
                         "least max(MIN_YEARS, R/2) annual maxima. 10 is the "
                         "published floor for attempting the fit at all.")
    ap.add_argument("--out", default=None,
                    help="write the plan here instead of over the run's "
                         "fetch_plan.parquet, so a candidate plan can be "
                         "diffed against the one the run was fetched from")
    ap.add_argument("--min-rp", type=int, default=2)
    ap.add_argument("--complete-only", action="store_true",
                    help="keep only events with a gap-free observed window")
    ap.add_argument("--include-overlong", action="store_true")
    ap.add_argument("--include-clipped", action="store_true",
                    help="keep events whose flood began before the archive opened; "
                         "their start_day is the window edge, not an onset")
    ap.add_argument("--max-events", type=int, default=0,
                    help="cap the plan for a smoke test (takes the first N events)")
    args = ap.parse_args()

    tiers = tuple(t.strip().upper() for t in args.tiers.split(","))
    rows, pairs, kept, unmapped, filtered, clipped, no_init = build_plan(
        args.ladder, tiers, args.min_rp, args.complete_only, args.include_overlong,
        args.include_clipped, args.min_years,
    )
    if args.max_events:
        seen, trimmed = set(), []
        for r in rows:
            k = (r["gid"], r["eid"])
            if k not in seen and len(seen) >= args.max_events:
                continue
            seen.add(k)
            trimmed.append(r)
        rows = trimmed
        pairs = {(r["chunk"], r["date"]) for r in rows}
        kept = len(seen)

    pq.write_table(pa.Table.from_pylist(rows), args.out or C.PLAN)

    mb = C.CHUNK_MB
    bw = C.PLAN_RATE_MBPS
    gb = len(pairs) * mb / 1000
    gate = (f"min years max({args.min_years:g}, RP/2)" if args.min_years > 0
            else f"tiers {','.join(tiers)}")
    print(f"ladder {args.ladder} {C.LADDERS[args.ladder]}  {gate}  "
          f"min RP {args.min_rp}")
    if args.out:
        print(f"  written to          : {args.out}")
    print(f"  events planned      : {kept:,}")
    print(f"  events filtered out : {filtered:,}")
    print(f"  events unmapped     : {unmapped:,}")
    print(f"  events onset-clipped: {clipped:,}   (flood began before the archive)")
    print(f"  events with no init : {no_init:,}   (every rung outside the archive)")
    print(f"  reach-inits         : {len(rows):,}")
    print(f"  chunk-fetches       : {len(pairs):,}   (dedup "
          f"{len(rows)/max(len(pairs),1):.2f}x)")
    print(f"  estimated transfer  : {gb:,.0f} GB at ~{mb:.1f} MB/chunk")
    print(f"  estimated wall clock: {gb*1000/bw/3600:.1f} h at {bw:.0f} MB/s")
    by_kind = {}
    for r in rows:
        by_kind[r["kind"]] = by_kind.get(r["kind"], 0) + 1
    print(f"  by kind             : {by_kind}")
    print(f"wrote {args.out or C.PLAN}")


if __name__ == "__main__":
    main()
