"""Stage 1 -- find flood events in the gauge record.

Thresholds come from the same Gumbel-I fit the app uses (src/lib/gumbel.ts):
annual maxima, POPULATION stdev, Q(rp) = -ln(-ln(1-1/rp))*s*0.7797 + mu - 0.45*s.
So "a 5-year event" means here exactly what it means in the app, except fitted
to observations rather than to the model's own retrospective.

Two requirements, deliberately kept separate:

  fit      enough annual maxima to build return periods. The data behind the
           fit may come from ANY era -- most of these records start decades
           before the forecast archive, and that is fine.
  scoring  observations present during the event being scored. A per-event
           test, carried as a column, not a property of the gauge.

Conflating them (an earlier ">=600 of the last 845 days" rule) deleted gauges
with century-long records that merely report sparsely today, and whole
countries with them.

A NOTE ON THE WINDOW. The exceedance filter below restricts the DAYS that go
into an event, not the events themselves, so a flood already under way when the
archive opens is clipped: the island starts at the window edge and the event then
reports that edge as its onset. Its duration, peak, peak day and RP class are all
properties of the surviving fragment. Because every lead downstream is measured
back from `start_day`, a fake onset makes every lead figure fake too.

Those events are found rather than silently relabelled. A second pass rebuilds the
islands over a LOOKBACK window reaching before the archive, and each in-window
event is matched to the island that really contains it, giving `true_start_day`
and `onset_clipped`. The event SET and the `eid` numbering are deliberately left
alone -- `eid` is a running index per gauge, so changing which events exist would
renumber every later event and break the (gid, eid) key that the extracts, the
bundles and the scores are all built on. The flag is a column; filtering is the
caller's choice, consistent with how `overlong` is handled.

Writes gauges.parquet (one row per fitted gauge) and inventory.parquet (one row
per event).
"""

from __future__ import annotations

import datetime as dt

import duckdb

import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))

import config as C
import forecast as F

EPOCH = dt.date(1970, 1, 1)


def _rp_expr(rp: float, mu: str = "mu", sd: str = "sd") -> str:
    """Gumbel Type-I by method of moments.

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


# How far before the archive to look when testing whether an event was already
# running. An event that has been above its own RP2 continuously for more than a
# year is a bad fit or a regulated river, not a flood, and is caught by
# MAX_EVENT_DAYS anyway.
LOOKBACK_DAYS = 400


def build(con: duckdb.DuckDBPyConnection, arch_start: dt.date, arch_end: dt.date) -> None:
    arch_s = int((arch_start - EPOCH).days) * 86400
    arch_day = int((arch_start - EPOCH).days)

    # --- fit: annual maxima over the WHOLE record, any era -------------------
    # year() on the UTC timestamp matches annualMaxima()'s getUTCFullYear().
    # stddev_pop matches the ddof=0 the TypeScript uses to mirror np.std.
    con.execute(
        """
        create or replace table fit as
        with q as (
          select gid from g.locations
          where river_status = 'assigned' and n_discharge > 0 and final_river_id is not null
        ),
        am as (
          select m.gid,
                 year(timestamp '1970-01-01' + to_seconds(m.time)) as yr,
                 max(m.discharge) as amax
          from g.measurements m semi join q on q.gid = m.gid
          where m.discharge is not null
          group by 1, 2
        )
        select gid, count(*) as nyears, min(yr) as first_yr, max(yr) as last_yr,
               avg(amax) as mu, stddev_pop(amax) as sd
        from am
        group by gid
        having count(*) >= ? and stddev_pop(amax) > 0
        """,
        [C.TIER_B_MIN_MAXIMA],
    )

    rp_cols = ",\n               ".join(
        f"{_rp_expr(float(rp))} as rp{rp}" for rp in C.RP_LEVELS
    )
    con.execute(
        f"""
        create or replace table thr as
        select gid, nyears, first_yr, last_yr, mu, sd,
               {rp_cols},
               case when nyears >= {C.TIER_A_MIN_MAXIMA} then 'A' else 'B' end as tier
        from fit
        """
    )

    # --- events: gap-tolerant exceedance islands above RP2 -------------------
    # Days more than MERGE_GAP_DAYS apart start a new event, which absorbs both
    # a real mid-event dip and a missing reading.
    con.execute(
        f"""
        create or replace table ev_raw as
        with ex as (
          select m.gid, (m.time/86400)::int as d, m.discharge
          from g.measurements m join thr t on t.gid = m.gid
          where m.time >= {arch_s} and m.discharge is not null
            and m.discharge > t.rp{C.EVENT_RP}
        ),
        marked as (
          select gid, d, discharge,
                 case when lag(d) over w is null
                        or d - lag(d) over w > {C.MERGE_GAP_DAYS}
                      then 1 else 0 end as nw
          from ex window w as (partition by gid order by d)
        ),
        grp as (
          select gid, d, discharge, sum(nw) over (partition by gid order by d) as eid
          from marked
        )
        select gid, eid,
               min(d) as start_day, max(d) as end_day,
               count(*) as exceed_days, max(discharge) as peak,
               arg_max(d, discharge) as peak_day
        from grp group by gid, eid
        """
    )

    # --- true onset: rebuild the islands with a pre-archive lookback ---------
    # Same merge rule, wider window. An in-window event is then matched to the
    # island that really contains its start day, so an event whose flood began
    # before the archive opened is identifiable instead of silently relabelled.
    con.execute(
        f"""
        create or replace table ev_true as
        with ex as (
          select m.gid, (m.time/86400)::int as d
          from g.measurements m join thr t on t.gid = m.gid
          where m.time >= {arch_s - LOOKBACK_DAYS * 86400} and m.discharge is not null
            and m.discharge > t.rp{C.EVENT_RP}
        ),
        marked as (
          select gid, d,
                 case when lag(d) over w is null
                        or d - lag(d) over w > {C.MERGE_GAP_DAYS}
                      then 1 else 0 end as nw
          from ex window w as (partition by gid order by d)
        ),
        grp as (
          select gid, d, sum(nw) over (partition by gid order by d) as island
          from marked
        )
        select gid, island, min(d) as true_start_day, max(d) as true_end_day
        from grp group by gid, island
        """
    )

    # Last day each gauge reports at all, for the symmetric case at the far end.
    con.execute(
        """
        create or replace table rec_end as
        select m.gid, max((m.time/86400)::int) as last_day
        from g.measurements m semi join thr t on t.gid = m.gid
        where m.discharge is not null
        group by m.gid
        """
    )

    # --- per-event context ---------------------------------------------------
    rp_class = " ".join(
        f"when e.peak > t.rp{rp} then {rp}" for rp in sorted(C.RP_LEVELS, reverse=True)
    )
    con.execute(
        f"""
        create or replace table inventory as
        select
          e.gid, e.eid, e.start_day, e.end_day, e.peak, e.peak_day, e.exceed_days,
          (e.end_day - e.start_day + 1) as duration_days,
          (e.peak_day - e.start_day) as peak_offset_days,
          (e.end_day - e.start_day + 1 + 2*{C.OBS_PAD_DAYS}) as window_days,
          (select count(*) from g.measurements m
            where m.gid = e.gid and m.discharge is not null
              and (m.time/86400)::int
                  between e.start_day - {C.OBS_PAD_DAYS} and e.end_day + {C.OBS_PAD_DAYS}
          ) as obs_days,
          case {rp_class} else 0 end as rp_class,
          (e.end_day - e.start_day + 1) > {C.MAX_EVENT_DAYS} as overlong,
          t.tier, t.nyears, t.first_yr, t.last_yr, t.mu, t.sd,
          {", ".join(f"t.rp{rp}" for rp in C.RP_LEVELS)},
          l.final_river_id as river_id, l.grade, l.distance_m, l.area_error,
          coalesce(tr.true_start_day, e.start_day) as true_start_day,
          coalesce(tr.true_start_day, e.start_day) < {arch_day} as onset_clipped,
          e.end_day >= re.last_day as end_clipped,
          l.latitude, l.longitude, l.river_name, l.station_name,
          coalesce(
            nullif(json_extract_string(l.metadata, 'country'), ''),
            p.country
          ) as country_raw,
          p.provider, p.licence, p.shareable
        from ev_raw e
        join thr t on t.gid = e.gid
        join g.locations l on l.gid = e.gid
        left join g.providers p on p.provider_id = l.provider_id
        left join ev_true tr on tr.gid = e.gid
             and e.start_day between tr.true_start_day and tr.true_end_day
        left join rec_end re on re.gid = e.gid
        """
    )

    # Country codes arrive 2-letter from some providers and 3-letter from others,
    # and GRDC files everything it supplies under provider country 'MULTI' -- so
    # a provider-level breakdown hides every country GRDC covers. Normalise to
    # upper case and keep the raw value alongside.
    con.execute(
        """
        alter table inventory add column country varchar;
        update inventory set country = upper(trim(country_raw))
        """
    )


def main() -> None:
    C.ensure_out()
    arch_start, arch_end, _ = F.archive_bounds()
    con = duckdb.connect(str(C.OUT / "work.duckdb"))
    con.execute(f"pragma threads={C.DUCKDB_THREADS}")
    con.execute(f"attach '{C.require_gauge_db()}' as g (read_only)")

    print(f"archive window {arch_start} -> {arch_end}")
    print("fitting Gumbel-I on the full record ...")
    build(con, arch_start, arch_end)

    n_fit = con.execute("select count(*) from fit").fetchall()[0][0]
    print(f"  fittable gauges (>= {C.TIER_B_MIN_MAXIMA} annual maxima, any era): {n_fit:,}")
    for tier, n in con.execute(
        "select tier, count(*) from thr group by 1 order by 1"
    ).fetchall():
        print(f"    tier {tier}: {n:,}")

    con.execute(
        f"copy (select * from thr) to '{C.GAUGES}' (format parquet)"
    )
    con.execute(
        f"copy (select * from inventory) to '{C.INVENTORY}' (format parquet)"
    )

    rows = con.execute(
        """
        select rp_class, tier, count(*) n,
               count(*) filter (obs_days >= window_days) complete
        from inventory group by 1,2 order by 1,2
        """
    ).fetchall()
    total = con.execute("select count(*), count(distinct gid) from inventory").fetchall()[0]
    print(f"\nevents: {total[0]:,} on {total[1]:,} gauges")
    print("  rp_class tier   events   complete window")
    for rp, tier, n, comp in rows:
        print(f"      {rp:>3}    {tier}   {n:>8,}   {comp:>8,}")
    long = con.execute("select count(*) from inventory where overlong").fetchall()[0][0]
    print(f"  longer than {C.MAX_EVENT_DAYS} days (flagged, not dropped): {long:,}")

    clip = con.execute(
        """
        select count(*) filter (onset_clipped), count(*) filter (end_clipped),
               median(start_day - true_start_day) filter (onset_clipped)
        from inventory
        """
    ).fetchall()[0]
    print(f"  onset before the archive opened (flagged, not dropped): {clip[0]:,}")
    if clip[0]:
        print(f"    their real onset precedes the recorded one by a median of "
              f"{clip[2]:.0f} days -- `start_day`, `duration_days`, `peak` and "
              f"`rp_class` all describe the fragment, not the flood")
    print(f"  truncated by the end of the gauge record: {clip[1]:,}")
    print(f"\nwrote {C.GAUGES}\nwrote {C.INVENTORY}")


if __name__ == "__main__":
    main()
