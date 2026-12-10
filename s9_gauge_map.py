"""Stage 9 -- one row per GAUGE, for the map. Forecast scores are one layer of it.

The spine is every gauge in the database that has coordinates, not every gauge
that had a flood and not even every gauge the forecast can reach. A gauge with
no event in the archive window, no reach assignment, or no discharge at all
still gets a row. Most of what a reader wants to know about a gauge -- what it
measures, whether they may use it, how long it ran, whether it is still
running -- does not depend on the forecast at all, and those layers should
cover the whole network rather than the 15% of it that flooded since
2024-07-01.

`n_events` and `river_status` say which gauges can carry a forecast number.
Everything else is null for them, and the page greys rather than hides.

WHAT THE LAYERS ARE
-------------------
  measures      n_discharge / n_water_level -> discharge, water level, or both
  rights        licence and shareable, from the provider table
  completeness  share of days in the gauge's own span that carry a reading
  length        span_years
  recency       last_day, days_since_last, covers_archive
  assignment    river_status, grade, distance_m, area_error
  forecast      everything from n_events rightwards -- events only

TEMPORAL RESOLUTION IS NOT A LAYER, AND THAT IS A MEASUREMENT
-------------------------------------------------------------
Measured over all 863M rows: 90,152 of 90,165 gauges hold one reading a day or
coarser. Ten are twice-daily, three are 4-6x daily, none is hourly. So there is
nothing to colour -- a resolution layer would be one shade everywhere.

What varies instead is COMPLETENESS, and badly: a daily record with years
missing from the middle looks sub-daily to a readings-per-day proxy and is not.
`completeness` is the honest version of that question, and `readings_per_day`
is carried beside it so the 13 exceptions stay visible.

THREE THINGS THE FORECAST COLUMNS WILL MISLEAD YOU ABOUT
--------------------------------------------------------
1. The median gauge with events has TWO of them. Per-gauge forecast scores are
   a 1-2 event sample almost everywhere; only 6.9% of scored gauges reach five.
   `n_events` and `n_runs` travel with every row and the page must show them
   wherever it colours by a forecast metric.

2. The paired `d_*` columns -- forecast minus retrospective, differenced per
   run BEFORE the median -- are better determined than either side alone,
   because whatever is wrong with the reach, the routing or the rating curve is
   in both terms and cancels. A raw `fc_kge` map is mostly gauge, not forecast.

3. The per-lead arrays are a COMB on a ladder run: a lead-L bucket holds the
   event's start day only when L is a rung, so rung leads score ~1.44x worse
   than their neighbours at six rungs. `ladder_rungs` in the sidecar JSON says
   which leads are real. It is a property of the run, not the model, and
   nothing in the perRun block is affected.
"""

from __future__ import annotations

import json
import sys as _sys
from pathlib import Path as _Path

_sys.path.insert(0, str(_Path(__file__).resolve().parent))

import os

import duckdb

import config as C

OUT_NAME = "gauge_map.parquet"

# Scores from a COMPREHENSIVE run, if one exists. They live in their own run
# directory -- the event run has the map, the grid run has these -- so the path
# is named rather than assumed to sit beside everything else.
GRID_SCORES = (_Path(os.environ["GAUGE_EVAL_GRID_SCORES"])
               if os.environ.get("GAUGE_EVAL_GRID_SCORES") else None)

# Peak boxes from s5d_peakbox.py, same arrangement: one row per (gauge, event,
# init), each holding the five percentiles of member peak TIME and of member
# peak MAGNITUDE. It is the only instrument here that puts timing and amplitude
# on separate axes, so it is the one that can say which of the two is failing.
PEAKBOX = (_Path(os.environ["GAUGE_EVAL_PEAKBOX"])
           if os.environ.get("GAUGE_EVAL_PEAKBOX") else None)

# The GEOGLOWS v2 network table, for stream order. It is a property of the
# REACH, not of the gauge, so it arrives by river_id and is null for any gauge
# the matcher never placed. Stream order divides this dataset's performance
# more sharply than anything else measured, so it belongs in the groupings.
# Optional: the map checks .exists() and simply reports no stream order when it
# is absent, so a run directory without it degrades rather than failing.
MODEL_TABLE = _Path(os.environ.get("GAUGE_EVAL_MODEL_TABLE", C.OUT / "v2-model-table.parquet"))
META_NAME = "gauge_map.json"

# Every gauge that can be drawn. No filter on river_status, on discharge, or on
# anything else -- those are columns, so the page can filter and the reader can
# see what the filter costs.
UNIVERSE = """
    select l.gid,
           l.final_river_id            as river_id,
           l.river_status,
           l.latitude, l.longitude,
           l.river_name, l.station_name,
           l.grade, l.distance_m, l.area_error,
           l.n_rows, l.n_discharge, l.n_water_level,
           l.first_time, l.last_time,
           p.provider, p.agency,
           p.country                   as country,
           p.licence, p.shareable,
           p.source                    as provider_source,
           p.retrieved_date
    from g.locations l
    left join g.providers p using (provider_id)
    where l.latitude is not null and l.longitude is not null
"""


def main() -> None:
    src = C.OUT / "scores.ndjson"
    have_scores = src.exists()
    if not have_scores:
        print(f"note: no {src} -- writing the gauge layers only, no forecast columns")

    con = duckdb.connect()
    con.execute(f"pragma threads={C.DUCKDB_THREADS}")
    con.execute(f"attach '{C.require_gauge_db()}' as g (read_only)")

    # ---- the gauge universe -------------------------------------------------
    con.execute(f"create or replace table universe as {UNIVERSE}")
    n_univ = con.execute("select count(*) from universe").fetchone()[0]

    # ---- stream order, from the reach the gauge was matched to -------------
    if MODEL_TABLE.exists():
        con.execute(f"""
            create or replace table strm as
            select LINKNO as river_id, strmOrder as strm_order
            from read_parquet('{MODEL_TABLE}')
        """)
        ns = con.execute("select count(*) from strm").fetchone()[0]
        print(f"stream order available for {ns:,} reaches from {MODEL_TABLE}")
    else:
        con.execute("create or replace table strm as select null::bigint as river_id,"
                    " null::bigint as strm_order where false")
        # Named loudly, with the variable to set. Stream order is the strongest
        # divider in the whole evaluation, so a map silently built without it
        # looks like a finished map rather than a missing input -- and the only
        # reason this used to find the file was a hard-coded path into one
        # machine's home directory.
        print(f"WARNING: no stream-order table at {MODEL_TABLE}\n"
              f"         every strm_order will be null, and the layers that split\n"
              f"         by river size will be empty. Set GAUGE_EVAL_MODEL_TABLE\n"
              f"         to the v2 model table if you want them.")

    # ---- how complete is each record ---------------------------------------
    # Distinct UTC days with a reading, against the days the gauge's own span
    # covers. Cheaper than sorting 863M rows and it answers the real question.
    con.execute("""
        create or replace table density as
        select gid,
               count(*)                                   as n_readings,
               count(distinct (time/86400)::int)          as days_with_data
        from g.measurements
        group by gid
    """)

    # ---- the per-event scores ----------------------------------------------
    if have_scores:
        con.execute(f"""
            create or replace table raw as
            select * from read_json_auto('{src}', format='newline_delimited',
                                         maximum_object_size=104857600)
        """)
        cols = {c[0] for c in con.execute("describe raw").fetchall()}
        has_err = "error" in cols
        ok = "r.error is null" if has_err else "true"
        okp = "error is null" if has_err else "true"

        con.execute(f"""
            create or replace table ev as
            select gid, eid, tier, rpClass as rp_class, eventRp as event_rp,
                   durationDays as duration_days, overlong,
                   completeWindow as complete_window, runsUsed as runs_used
            from raw where gid is not null and {okp}
        """)
        con.execute(f"""
            create or replace table per_run as
            select r.gid, p.leadDays as lead, p.kge, p.kgeR as kge_r,
                   p.kgeBeta as kge_beta, p.kgeGamma as kge_gamma, p.nse,
                   p.peakTimingHours as peak_timing_hours,
                   p.crossingHours as crossing_hours,
                   p.crossedObs as crossed_obs, p.crossedFcst as crossed_fcst,
                   p.retroKge as retro_kge, p.retroR as retro_r,
                   p.retroBeta as retro_beta, p.retroGamma as retro_gamma,
                   p.retroNse as retro_nse
            from raw r, unnest(r.perRun) as t(p) where {ok}
        """)
        con.execute(f"""
            create or replace table per_lead as
            select r.gid, p.lead, p.crps, p.crpss, p.rps, p.rpss
            from raw r, unnest(r.perLead) as t(p) where {ok}
        """)
        con.execute(f"""
            create or replace table per_level as
            select r.gid, l.level, l.everCrossed as ever_crossed,
                   l.peakShare as peak_share,
                   l.majorityLeadDays as majority_lead_days,
                   l.memberShareBest as member_share_best,
                   l.memberShareMean as member_share_mean,
                   l.anyForecasts as any_forecasts
            from raw r, unnest(r.levels) as t(l) where {ok}
        """)
        con.execute(f"""
            create or replace table per_csi as
            select r.gid, c.category, c.csi, c.pod, c.far
            from raw r, unnest(r.csi) as t(c) where {ok}
        """)

        rungs = [r[0] for r in con.execute(
            "select distinct lead from per_run where lead is not null order by 1").fetchall()]
        leads = [r[0] for r in con.execute(
            "select distinct lead from per_lead where lead is not null order by 1").fetchall()]
        levels = [r[0] for r in con.execute(
            "select distinct level from per_level where level is not null order by 1").fetchall()]

        con.execute("""
            create or replace table agg_run as
            select gid,
                   count(*)                        as n_runs,
                   median(kge)                     as fc_kge,
                   median(kge_r)                   as fc_r,
                   median(kge_beta)                as fc_beta,
                   median(kge_gamma)               as fc_gamma,
                   median(nse)                     as fc_nse,
                   median(retro_kge)               as retro_kge,
                   median(retro_r)                 as retro_r,
                   median(retro_beta)              as retro_beta,
                   median(retro_gamma)             as retro_gamma,
                   median(retro_nse)               as retro_nse,
                   -- paired per run BEFORE the median: the gauge's own error
                   -- is in both terms and cancels.
                   median(kge - retro_kge)         as d_kge,
                   median(kge_r - retro_r)         as d_r,
                   median(kge_beta - retro_beta)   as d_beta,
                   median(kge_gamma - retro_gamma) as d_gamma,
                   median(nse - retro_nse)         as d_nse,
                   count(kge - retro_kge)          as n_paired,
                   median(peak_timing_hours)       as peak_timing_h,
                   -- MAPTE. The absolute value is taken PER RUN, before any
                   -- aggregation, and that ordering is the whole point. The
                   -- signed median above cancels early against late: over the
                   -- archive it reads 0.00 h (p10 -48, p90 +48) while the
                   -- typical gauge is a full day out. Signed answers "does the
                   -- model run early or late", which is a BIAS; it cannot
                   -- answer "how far out is the peak", which is the ERROR.
                   -- Both are kept because a gauge with a large MAPTE and a
                   -- near-zero signed median is scattered, not biased, and the
                   -- pair is the only way to tell those apart.
                   avg(abs(peak_timing_hours))     as mapte_h,
                   median(abs(peak_timing_hours))  as mapte_med_h,
                   -- Backing count. peakTimingHours is null wherever the peak
                   -- sat on a run's own first or last finite sample, which is
                   -- a fact about the window, not a model failure -- so a thin
                   -- mark here means a short record, not a good forecast.
                   count(peak_timing_hours)        as n_peak_timing,
                   median(crossing_hours)          as crossing_h,
                   avg(case when crossed_fcst then 1.0 else 0.0 end) as share_fcst_crossed,
                   avg(case when crossed_obs  then 1.0 else 0.0 end) as share_obs_crossed
            from per_run group by gid
        """)
        con.execute("""
            create or replace table agg_ev as
            select gid,
                   count(*)              as n_events,
                   any_value(tier)       as fc_tier,
                   max(rp_class)         as max_rp_class,
                   median(event_rp)      as median_event_rp,
                   median(duration_days) as median_duration_days,
                   sum(case when overlong then 1 else 0 end)        as n_overlong,
                   sum(case when complete_window then 1 else 0 end) as n_complete_window
            from ev group by gid
        """)

        lead_list = ", ".join(str(x) for x in leads) or "1"
        level_list = ", ".join(str(x) for x in levels) or "2"
        con.execute(f"""
            create or replace table agg_lead as
            select g.gid,
                   list(p.med_crps  order by g.lead) as crps_by_lead,
                   list(p.med_crpss order by g.lead) as crpss_by_lead,
                   list(p.med_rps   order by g.lead) as rps_by_lead,
                   list(p.med_rpss  order by g.lead) as rpss_by_lead,
                   list(coalesce(p.n, 0) order by g.lead) as n_by_lead
            from (select u.gid, l.lead
                  from (select distinct gid from per_lead) u
                  cross join (select unnest([{lead_list}]) as lead) l) g
            left join (
                select gid, lead, count(*) as n,
                       median(crps) as med_crps, median(crpss) as med_crpss,
                       median(rps) as med_rps,  median(rpss) as med_rpss
                from per_lead group by gid, lead
            ) p on p.gid = g.gid and p.lead = g.lead
            group by g.gid
        """)
        con.execute(f"""
            create or replace table agg_level as
            select g.gid,
                   list(coalesce(p.n, 0) order by g.level)  as events_by_level,
                   list(p.share_crossed order by g.level)   as any_crossed_by_level,
                   list(p.mean_peak_share order by g.level) as peak_share_by_level,
                   list(p.med_lead order by g.level)        as warn_lead_by_level,
                   list(p.mean_member_share order by g.level) as member_share_by_level
            from (select u.gid, l.level
                  from (select distinct gid from per_level) u
                  cross join (select unnest([{level_list}]) as level) l) g
            left join (
                select gid, level, count(*) as n,
                       avg(case when ever_crossed then 1.0 else 0.0 end) as share_crossed,
                       avg(peak_share) as mean_peak_share,
                       avg(member_share_mean) as mean_member_share,
                       median(majority_lead_days) as med_lead
                from per_level group by gid, level
            ) p on p.gid = g.gid and p.level = g.level
            group by g.gid
        """)
        # CSI is prevalence-dependent, so a value pooled across categories is
        # not comparable between gauges. The category count rides along.
        con.execute("""
            create or replace table agg_csi as
            select gid, median(csi) as csi, median(pod) as pod, median(far) as far,
                   count(distinct category) as csi_categories
            from per_csi group by gid
        """)
    else:
        rungs, leads, levels = [], [], []
        for t in ("agg_run", "agg_ev", "agg_lead", "agg_level", "agg_csi"):
            con.execute(f"create or replace table {t} as "
                        "select null::bigint as gid where false")

    # ---- the fit from stage 1 ----------------------------------------------
    if C.GAUGES.exists():
        rp_cols = ", ".join(f"rp{rp}" for rp in C.RP_LEVELS)
        con.execute(f"""
            create or replace table fit as
            select gid, nyears as fit_nyears, first_yr as fit_first_yr,
                   last_yr as fit_last_yr, mu, sd, tier as fit_tier_all, {rp_cols}
            from read_parquet('{C.GAUGES}')
        """)
    else:
        print(f"note: {C.GAUGES} absent -- return levels will be null")
        con.execute("create or replace table fit as "
                    "select null::bigint as gid where false")

    if C.INVENTORY.exists():
        con.execute(f"""
            create or replace table inv as
            select gid, count(*) as n_events_found,
                   max(rp_class) as found_max_rp_class,
                   min(to_timestamp(start_day*86400)::date) as first_event_day,
                   max(to_timestamp(start_day*86400)::date) as last_event_day
            from read_parquet('{C.INVENTORY}') group by gid
        """)
    else:
        print(f"note: {C.INVENTORY} absent -- n_events_found will be null")
        con.execute("create or replace table inv as "
                    "select null::bigint as gid where false")

    # ---- comprehensive scores, if a grid run has produced any -------------
    if GRID_SCORES and GRID_SCORES.exists():
        con.execute(f"""
            create or replace table grid as
            with per as (
              select gid, lead,
                     n, crps, crps_ref, n_ref,
                     rps, rps_n, rps_ref, rps_ref_n,
                     sum_err2, sum_var,
                     bs_n_rp2, bs_rp2, bs_sumo_rp2,
                     rank_counts
              from read_parquet('{GRID_SCORES}')
            ),
            lead_arr as (
              select gid,
                     list(case when n > 0 then crps/n end order by lead) as grid_crps_by_lead,
                     list(case when n_ref > 0 then 1 - (crps/nullif(n,0))
                          /nullif(crps_ref/nullif(n_ref,0),0) end order by lead)
                       as grid_crpss_by_lead,
                     list(case when rps_ref_n > 0 then 1 - (rps/nullif(rps_n,0))
                          /nullif(rps_ref/nullif(rps_ref_n,0),0) end order by lead)
                       as grid_rpss_by_lead
              from per group by gid
            ),
            pooled as (
              select gid,
                     sum(n) as grid_pairs,
                     1 - sum(crps)/nullif(sum(crps_ref),0) as grid_crpss,
                     1 - sum(rps)/nullif(sum(rps_ref),0)  as grid_rpss,
                     sqrt(sum(sum_var)/nullif(sum(n),0))
                       / nullif(sqrt(sum(sum_err2)/nullif(sum(n),0)),0) as grid_spread_ratio,
                     sum(bs_rp2)/nullif(sum(bs_n_rp2),0) as grid_bs_rp2,
                     sum(bs_sumo_rp2)/nullif(sum(bs_n_rp2),0) as grid_base_rp2
              from per group by gid
            ),
            ranks as (
              select gid,
                     sum(r[1])::double  / nullif(sum(tot),0) as grid_rank_below,
                     sum(r[52])::double / nullif(sum(tot),0) as grid_rank_above
              from (select gid, rank_counts as r, list_sum(rank_counts) as tot from per)
              group by gid
            )
            select p.*, l.* exclude (gid), k.* exclude (gid),
                   -- Brier skill against this gauge's OWN base rate, which is
                   -- the only climatological reference a yes/no score has.
                   case when p.grid_base_rp2 > 0 and p.grid_base_rp2 < 1
                        then 1 - p.grid_bs_rp2
                             / (p.grid_base_rp2 * (1 - p.grid_base_rp2)) end as grid_bss_rp2
            from pooled p join lead_arr l using (gid) join ranks k using (gid)
        """)
        ng = con.execute("select count(*) from grid").fetchone()[0]
        print(f"comprehensive scores joined for {ng:,} gauges from {GRID_SCORES}")
    else:
        con.execute("create or replace table grid as "
                    "select null::bigint as gid where false")
        if GRID_SCORES:
            print(f"note: {GRID_SCORES} absent -- no comprehensive columns")

    # ---- peak boxes, if a peak-box run has produced any ------------------
    #
    # THE CONTAINMENT TEST PLACES THE OBSERVED PEAK AT THE START OF ITS DAY.
    # The observation is a daily value, so its peak has a day but no hour,
    # while member peaks are located to three hours. Treating the observed day
    # as the instant obs_t*24 is what the published run did and is kept here so
    # the numbers agree; it is also the conservative choice. Letting the whole
    # observed DAY count as a hit instead moves day-containment from 84.8% to
    # 93.9%, so this convention is worth about nine points and must be stated
    # wherever the number is.
    if PEAKBOX and PEAKBOX.exists():
        con.execute(f"""
            create or replace table pbx as
            with r as (
              select *,
                     s_tmin <= obs_t*24.0 and s_tmax >= obs_t*24.0 as day_in,
                     s_t25  <= obs_t*24.0 and s_t75  >= obs_t*24.0 as iqr_day,
                     obs_q between s_qmin and s_qmax               as height_in,
                     obs_q between s_q25  and s_q75                as iqr_height,
                     abs(s_tmed/24.0 - obs_t)                      as d_time
              from read_parquet('{PEAKBOX}')
              where obs_q > 0
            )
            select gid,
                   count(*)                                  as pb_runs,
                   count(distinct eid)                       as pb_events,
                   avg((day_in and height_in)::int)          as pb_hit,
                   avg((iqr_day and iqr_height)::int)        as pb_iqr_hit,
                   avg(day_in::int)                          as pb_day_in,
                   avg(height_in::int)                       as pb_height_in,
                   avg((obs_q > s_qmax)::int)                as pb_above_all,
                   avg((obs_q < s_qmin)::int)                as pb_below_all,
                   median(d_time)                            as pb_dtime,
                   avg((d_time <= 1)::int)                   as pb_within1d,
                   median((s_tmax - s_tmin)/24.0)            as pb_tspread,
                   median((s_t75  - s_t25 )/24.0)            as pb_iqr_tspread,
                   median(s_qmed/nullif(obs_q,0))            as pb_p50_ratio,
                   median(s_qmax/nullif(obs_q,0))            as pb_p100_ratio,
                   median(line_q/nullif(obs_q,0))            as pb_line_ratio
            from r group by gid
        """)
        npb = con.execute("select count(*) from pbx").fetchone()[0]
        print(f"peak boxes rolled up for {npb:,} gauges from {PEAKBOX}")
    else:
        con.execute("create or replace table pbx as "
                    "select null::bigint as gid where false")
        if PEAKBOX:
            print(f"note: {PEAKBOX} absent -- no peak-box columns")

    arch_start, arch_end = _archive_window()

    out = C.OUT / OUT_NAME
    con.execute(f"""
        copy (
          select
            -- identity and place
            u.gid, u.river_id, u.river_status, u.latitude, u.longitude,
            u.river_name, u.station_name, u.country, u.provider, u.agency,
            -- assignment quality: whether a forecast can be scored here at all
            u.grade, u.distance_m, u.area_error,
            -- LAYER/GROUP: the reach's Strahler stream order, as a label so it
            -- enum-codes like the other groupings rather than arriving as a
            -- number the group table would try to take a median of
            case when sm.strm_order is null then null
                 else 'order ' || sm.strm_order::varchar end as strm_order,
            -- LAYER: what the gauge measures
            u.n_discharge, u.n_water_level,
            case when u.n_discharge > 0 and u.n_water_level > 0 then 'both'
                 when u.n_discharge > 0 then 'discharge'
                 when u.n_water_level > 0 then 'water_level'
                 else 'none' end as measures,
            -- LAYER: what you may do with it
            u.licence, u.shareable, u.provider_source, u.retrieved_date,
            -- LAYER: how long, how complete, how recent
            to_timestamp(u.first_time)::date as first_day,
            to_timestamp(u.last_time)::date  as last_day,
            (u.last_time - u.first_time) / 86400.0 / 365.25 as span_years,
            d.days_with_data,
            d.n_readings,
            case when u.last_time > u.first_time
                 then d.days_with_data /
                      ((u.last_time - u.first_time) / 86400.0 + 1)
            end as completeness,
            case when d.days_with_data > 0
                 then d.n_readings::double / d.days_with_data
            end as readings_per_day,
            date_diff('day', to_timestamp(u.last_time)::date, current_date)
                as days_since_last,
            (u.last_time >= epoch(date '{arch_start}')) as covers_archive,
            -- the observed Gumbel fit
            f.* exclude (gid),
            -- events FOUND in the gauge record, scored or not
            iv.* exclude (gid),
            -- forecast scores: null wherever the gauge had no event
            e.* exclude (gid),
            r.* exclude (gid),
            ld.* exclude (gid),
            lv.* exclude (gid),
            c.* exclude (gid),
            gr.* exclude (gid),
            pb.* exclude (gid)
          from universe u
          left join strm sm      on sm.river_id = u.river_id
          left join density d    on d.gid  = u.gid
          left join fit f        on f.gid  = u.gid
          left join inv iv       on iv.gid = u.gid
          left join agg_ev e     on e.gid  = u.gid
          left join agg_run r    on r.gid  = u.gid
          left join agg_lead ld  on ld.gid = u.gid
          left join agg_level lv on lv.gid = u.gid
          left join agg_csi c    on c.gid  = u.gid
          left join grid gr      on gr.gid = u.gid
          left join pbx pb       on pb.gid = u.gid
        ) to '{out}' (format parquet)
    """)

    meta = {
        "gauges": n_univ,
        "archive_start": arch_start,
        "archive_end": arch_end,
        "ladder": list(C.LADDERS.get(C.DEFAULT_LADDER, ())),
        "lead_days_present": rungs,
        "continuation_leads": [x for x in rungs if x is not None and x < 1],
        "lead_slots": leads,
        "rp_levels": levels,
        "scores_from": str(src) if have_scores else None,
        "note_resolution": (
            "90,152 of 90,165 gauges hold one reading a day or coarser; "
            "10 are twice-daily and 3 are 4-6x daily. Resolution is not a "
            "useful layer -- completeness is."
        ),
    }
    (C.OUT / META_NAME).write_text(json.dumps(meta, indent=2))

    _report(con, out, n_univ, rungs, levels)
    print(f"\nwrote {out}")
    print(f"wrote {C.OUT / META_NAME}")


def _archive_window() -> tuple[str, str]:
    p = C.OUT / "archive.json"
    if p.exists():
        a = json.loads(p.read_text())
        return a.get("start", "2024-07-01"), a.get("end", "")
    return "2024-07-01", ""


def _report(con, out, n_univ, rungs, levels) -> None:
    q = lambda s: con.execute(s.replace("@", f"read_parquet('{out}')")).fetchall()
    print(f"\ngauge universe (has coordinates): {n_univ:,}")

    print("\nmeasures:")
    for k, n in q("select measures, count(*) from @ group by 1 order by 2 desc"):
        print(f"  {k:<12} {n:>7,}")

    print("\nshareable:")
    for k, n in q("select coalesce(shareable,'(none)'), count(*) from @ "
                  "group by 1 order by 2 desc"):
        print(f"  {str(k):<36} {n:>7,}")

    print("\nriver status:")
    for k, n in q("select coalesce(river_status,'(none)'), count(*) from @ "
                  "group by 1 order by 2 desc"):
        print(f"  {str(k):<12} {n:>7,}")

    print("\nrecency:")
    for k, n in q("""select case when days_since_last is null then 'unknown'
                                 when days_since_last <= 30 then 'last 30 days'
                                 when days_since_last <= 365 then 'last year'
                                 when days_since_last <= 1826 then 'last 5 years'
                                 when days_since_last <= 7305 then 'last 20 years'
                                 else 'over 20 years ago' end,
                          count(*) from @ group by 1 order by 2 desc"""):
        print(f"  {k:<18} {n:>7,}")

    row = q("""select count(*), median(span_years), median(completeness),
                      sum(case when covers_archive then 1 else 0 end)
               from @""")[0]
    print(f"\nspan: median {row[1]:.1f} years   completeness: median "
          f"{row[2]*100:.0f}%   reaching the archive window: {row[3]:,}")

    ev = q("select count(n_events), median(n_events), max(n_events), "
           "sum(case when n_events>=5 then 1 else 0 end) from @")[0]
    if ev[0]:
        print(f"\nforecast scores on {ev[0]:,} gauges  --  events per gauge: "
              f"median {ev[1]:.0f}, max {ev[2]}, five or more at {ev[3]:,}")
        ladder = sorted(x for x in rungs if x is not None and x >= 1)
    cont = sorted(x for x in rungs if x is not None and x < 1)
    print(f"ladder rungs: {ladder}    RP levels: {levels}")
    if cont:
        print(f"continuation inits at leads {cont} -- not rungs, "
              "they cover the body of an overlong event")
        print(f"gauges with NO forecast number, carried anyway: "
              f"{n_univ - ev[0]:,}")


if __name__ == "__main__":
    main()
