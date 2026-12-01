"""Stage 6 -- aggregate per-event scores into the tables that answer the question.

No new per-event arithmetic happens here. floodCheck already returns, per
return-period level, majorityInit / majorityLeadDays / majorityShare /
peakShare / majorityForecasts / anyForecasts; the roll-up groups those and the
observation-based scores by the dimensions worth cutting on.

On an event list prefer CSI and POD/FAR over MCC and HSS. Correct negatives
never enter CSI, so it does not move with how many quiet days a window happens
to include; MCC and HSS do, and src/lib/metrics/csi.ts documents a measured case
where a forecast that was systematically one category low went from -0.50 to
+0.35 purely by padding the window.
"""

from __future__ import annotations

import json

import duckdb

import sys as _sys
from pathlib import Path as _Path

_sys.path.insert(0, str(_Path(__file__).resolve().parent))

import config as C

CUTS = ("tier", "rp_class", "event_rp", "country", "grade", "duration_bucket")


def main() -> None:
    src = C.OUT / "scores.ndjson"
    if not src.exists():
        raise SystemExit("no scores.ndjson -- run s5_score.py first")

    con = duckdb.connect()
    con.execute(f"pragma threads={C.DUCKDB_THREADS}")

    # Flatten: one row per (event, lead), plus one per (event, level).
    con.execute(f"""
        create or replace table raw as
        select * from read_json_auto('{src}', format='newline_delimited',
                                     maximum_object_size=104857600)
    """)
    cols = {c[0] for c in con.execute("describe raw").fetchall()}
    # score.ts emits an {gid, eid, error} row for an event it could not score.
    # With none in the file the column does not exist at all, so every later
    # query has to be written for both shapes.
    has_err = "error" in cols
    ok = "error is null" if has_err else "true"
    n_err = (con.execute("select count(*) from raw where error is not null")
             .fetchall()[0][0]) if has_err else 0

    con.execute(f"""
        create or replace table ev as
        select gid, eid, riverId as river_id, tier, rpClass as rp_class,
               eventRp as event_rp, country, grade, nyears,
               durationDays as duration_days, overlong, completeWindow as complete_window,
               runsUsed as runs_used, highestLevelReached as highest_level,
               peakForecast as peak_forecast, peakOffsetDays as peak_offset_days,
               case when durationDays = 1 then '1'
                    when durationDays <= 3 then '2-3'
                    when durationDays <= 7 then '4-7'
                    when durationDays <= 15 then '8-15'
                    else '16+' end as duration_bucket
        from raw where gid is not null and {ok}
    """)

    con.execute(f"""
        create or replace table per_level as
        select r.gid, r.eid, l.level, l.everCrossed as ever_crossed,
               l.peakShare as peak_share, l.majorityLeadDays as majority_lead_days,
               l.majorityShare as majority_share,
               l.majorityForecasts as majority_forecasts, l.anyForecasts as any_forecasts
        from raw r, unnest(r.levels) as t(l)
        where {ok.replace("error", "r.error")}
    """)

    # Pointwise metrics stay on leads; hydrograph metrics live per RUN, over
    # that run's own consecutive days. See score.ts -- a lead bucket holds one
    # point per run and is not a hydrograph.
    con.execute(f"""
        create or replace table per_lead as
        select r.gid, r.eid, p.lead, p.crps, p.rps, p.rpss, p.crpss,
               p.rpssSkipped as rpss_skipped
        from raw r, unnest(r.perLead) as t(p)
        where {ok.replace("error", "r.error")}
    """)

    con.execute(f"""
        create or replace table per_run as
        select r.gid, r.eid, p.init, p.leadDays as lead, p.kge, p.kgeBeta as kge_beta,
               p.kgeR as kge_r, p.nse,
               p.peakTimingHours as peak_timing_hours,
               p.crossingHours as crossing_hours,
               p.crossedObs as crossed_obs, p.crossedFcst as crossed_fcst,
               p.meanBeta as mean_beta,
               p.retroBeta as retro_beta, p.retroR as retro_r,
               p.retroKge as retro_kge, p.retroNse as retro_nse, p.retroN as retro_n
        from raw r, unnest(r.perRun) as t(p)
        where {ok.replace("error", "r.error")}
    """)

    con.execute(f"""
        copy (
          select e.tier, e.rp_class, e.event_rp, e.duration_bucket, e.country, e.grade,
                 l.level,
                 count(*) as events,
                 avg(l.peak_share) as mean_peak_share,
                 median(l.majority_lead_days) as median_majority_lead_days,
                 sum(case when l.ever_crossed then 1 else 0 end) as events_crossed,
                 sum(l.majority_forecasts) as majority_forecasts,
                 sum(l.any_forecasts) as any_forecasts
          from ev e join per_level l on l.gid = e.gid and l.eid = e.eid
          group by all
        ) to '{C.ROLLUP}' (format parquet)
    """)

    con.execute(f"""
        copy (
          select e.tier, e.rp_class, e.duration_bucket, p.lead,
                 count(*) as n,
                 median(p.crps) as median_crps,
                 median(p.rpss) as median_rpss,
                 median(p.crpss) as median_crpss,
                 count(p.rpss) as n_rpss,
                 count(p.crpss) as n_crpss,
                 median(q.kge) as median_kge,
                 median(q.kge_beta) as median_kge_beta,
                 median(q.retro_beta) as median_retro_beta,
                 median(q.retro_kge) as median_retro_kge,
                 median(q.nse) as median_nse,
                 median(q.peak_timing_hours) as median_peak_timing_h,
                 median(q.crossing_hours) as median_crossing_h,
                 avg(case when q.crossed_fcst then 1.0 else 0.0 end) as pod_proxy
          from ev e
          join per_lead p on p.gid = e.gid and p.eid = e.eid
          left join per_run q on q.gid = e.gid and q.eid = e.eid and q.lead = p.lead
          group by all
        ) to '{C.OUT / "rollup_by_lead.parquet"}' (format parquet)
    """)

    # The retrospective is the control: the same model without a weather
    # forecast, scored on each run's own days. Printed beside the forecast so a
    # roll-up never shows one without the other.
    retro = con.execute("""
        select count(*) n,
               median(kge_beta) f_beta, median(retro_beta) r_beta,
               median(kge_r) f_r, median(retro_r) r_r,
               avg(case when kge_beta < retro_beta then 1.0 else 0.0 end) share_lower
        from per_run
        where lead <= 3 and kge_beta is not null and retro_beta is not null
    """).fetchall()[0]

    n_ev = con.execute("select count(*) from ev").fetchall()[0][0]
    print(f"events scored: {n_ev:,}" + (f"  ({n_err:,} errored)" if n_err else ""))
    print("\nwarning time -- median lead (days) at which a MAJORITY of members "
          "crossed each level:")
    for row in con.execute("""
        select l.level, count(*) n,
               median(l.majority_lead_days) med,
               avg(case when l.ever_crossed then 1.0 else 0.0 end) share_any
        from ev e join per_level l on l.gid=e.gid and l.eid=e.eid
        group by 1 order by 1
    """).fetchall():
        med = "n/a" if row[2] is None else f"{row[2]:.1f}"
        print(f"  RP{row[0]:<4} n={row[1]:>7,}  median lead {med:>5}  "
              f"any member ever crossed: {row[3]*100:.0f}%")
    if retro[0]:
        print(f"\nforecast vs retrospective, paired on the same days "
              f"(lead <= 3, n={retro[0]:,}):")
        print(f"  KGE beta   forecast {retro[1]:.3f}   retrospective {retro[2]:.3f}")
        print(f"  KGE r      forecast {retro[3]:.3f}   retrospective {retro[4]:.3f}")
        print(f"  the forecast is the lower of the two in {retro[5]*100:.0f}% of runs")

    print(f"\nwrote {C.ROLLUP}")
    print(f"wrote {C.OUT / 'rollup_by_lead.parquet'}")


if __name__ == "__main__":
    main()
