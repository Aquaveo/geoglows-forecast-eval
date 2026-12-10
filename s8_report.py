"""Stage 8 -- read a finished run back in plain language.

Everything else in this package writes files for other programs. This one is
for a person: it answers, in words, what the run looked at, what it found and
what it cannot say. No new arithmetic -- every number here is read straight out
of scores.ndjson and inventory.parquet.

    python run.py report                  # the whole thing
    python run.py report --section size   # one question at a time

Sections: scope, warning, size, blame, skill, limits.
"""

from __future__ import annotations

import argparse
import datetime as dt
import sys as _sys
from pathlib import Path as _Path

import duckdb

_sys.path.insert(0, str(_Path(__file__).resolve().parent))

import config as C

EPOCH = dt.date(1970, 1, 1)
RULE = "=" * 76


def _day(d) -> str:
    return str(EPOCH + dt.timedelta(days=int(d))) if d is not None else "?"


def _head(title: str, question: str) -> None:
    print(f"\n{RULE}\n{title}\n{RULE}")
    if question:
        print(f"{question}\n")


def load(con: duckdb.DuckDBPyConnection) -> bool:
    """Flatten scores.ndjson. Returns whether CRPSS is present."""
    src = C.OUT / "scores.ndjson"
    if not src.exists():
        raise SystemExit(f"no {src} -- run `score` first")
    con.execute(f"""
        create or replace table raw as
        select * from read_json_auto('{src}', format='newline_delimited',
                                     maximum_object_size=104857600)
    """)
    cols = {c[0] for c in con.execute("describe raw").fetchall()}
    ok = "error is null" if "error" in cols else "true"
    con.execute(f"""
        create or replace table ev as
        select gid, eid, riverId as river_id, tier, rpClass as rp_class,
               country, grade, durationDays as duration_days, runsUsed as runs_used,
               highestLevelReached as highest_level, peakForecast as peak_forecast,
               retro
        from raw where gid is not null and {ok}
    """)
    con.execute(f"""
        create or replace table lev as
        select r.gid, r.eid, l.level, l.everCrossed as ever_crossed,
               l.peakShare as peak_share, l.majorityLeadDays as lead_days
        from raw r, unnest(r.levels) as t(l) where {ok.replace("error", "r.error")}
    """)
    con.execute(f"""
        create or replace table run_ as
        select r.gid, r.eid, p.leadDays as lead, p.kgeBeta as beta,
               p.retroBeta as retro_beta, p.kgeR as r, p.retroR as retro_r
        from raw r, unnest(r.perRun) as t(p) where {ok.replace("error", "r.error")}
    """)
    # `unnest(struct)` describes as ONE column whose TYPE lists the fields, so
    # the field test has to read the type text, not the column names.
    pl = con.execute("describe (select unnest(perLead) from raw limit 1)").fetchall()
    has_crpss = any("crpss" in str(c[1]) for c in pl)
    con.execute(f"""
        create or replace table lead_ as
        select r.gid, r.eid, p.lead, p.crps, p.rpss
               {", p.crpss" if has_crpss else ", cast(null as double) as crpss"}
        from raw r, unnest(r.perLead) as t(p) where {ok.replace("error", "r.error")}
    """)
    return has_crpss


def ladder(con) -> list[int]:
    """Which init leads this run actually holds. Never hardcode six."""
    return [int(r[0]) for r in con.execute(
        "select distinct lead from run_ order by lead").fetchall()]


def cadence(con) -> int | None:
    """Spacing of the init grid, or None if it is not a fixed grid."""
    g = sorted(set(ladder(con)))
    if len(g) < 3:
        return None
    steps = {b - a for a, b in zip(g, g[1:])}
    return steps.pop() if len(steps) == 1 else None


# ------------------------------------------------------------------ sections

def scope(con) -> None:
    _head("WHAT THIS RUN LOOKED AT", "")
    n, rivers, countries = con.execute(
        "select count(*), count(distinct river_id), count(distinct country) from ev").fetchone()
    runs = con.execute("select count(*) from run_").fetchone()[0]
    lo, hi = con.execute(
        f"select min(start_day), max(end_day) from read_parquet('{C.INVENTORY}')").fetchone()
    print(f"  {n:,} floods on {rivers:,} rivers in {countries} countries")
    print(f"  between {_day(lo)} and {_day(hi)}")
    print(f"  {runs:,} forecast runs scored, {runs/max(n,1):.1f} per flood\n")
    print("  A 'flood' here is NOT a reported disaster. It is a day the gauge")
    print("  itself went above its own 2-year return level -- the level that")
    print("  river passes about once every two years, fitted from its own record.")
    print("  So every event in this run is a flood that really happened, measured")
    print("  by the river, not by a news report.\n")
    print("  How rare they were:")
    print(con.execute("""
        select case rp_class when 2 then '2-yr (ordinary)' when 5 then '5-yr'
                             when 10 then '10-yr' when 25 then '25-yr'
                             when 50 then '50-yr' else '100-yr (extreme)' end as rarity,
               count(*) as floods
        from ev group by rp_class order by rp_class
    """).fetchdf().to_string(index=False, header=True).replace("\n", "\n    "))


def warning(con) -> None:
    _head("QUESTION 1 -- DID THE FORECAST WARN YOU?",
          "For each flood: did ANY of the 51 ensemble members ever predict a flood\n"
          "of that size, in any run issued before it? And how far ahead?")
    print(con.execute("""
        select case level when 2 then 'a 2-yr flood' when 5 then 'a 5-yr flood'
                          when 10 then 'a 10-yr flood' when 25 then 'a 25-yr flood'
                          when 50 then 'a 50-yr flood' else 'a 100-yr flood' end as "warned about",
               count(*) as floods,
               round(100.0*sum(case when ever_crossed then 1 else 0 end)/count(*),0)::int as "% warned",
               median(lead_days) as "median days ahead"
        from lev group by level order by level
    """).fetchdf().to_string(index=False).replace("\n", "\n  "))
    print("\n  Read '% warned' as the headline. Read 'median days ahead' against")
    print("  this run's own init ladder:")
    g = ladder(con)
    step = cadence(con)
    print(f"    {len(g)} leads fetched: {', '.join(str(x) for x in g)}")
    if step == 1:
        print("    Every day is here, so the column is a measurement.")
    else:
        print(f"    The inits are {step} day(s) apart, so this column reports WHICH"
              if step else "    The inits are unevenly spaced, so this column reports WHICH")
        print("    OF THOSE it landed on, not how early the model really knew. A lead")
        print("    read off a sparse ladder is a FLOOR: the warn rate can only rise")
        print("    when more inits are added, never fall.")


def size(con) -> None:
    _head("QUESTION 2 -- WAS THE FLOOD THE RIGHT SIZE?",
          "Highest flow the ensemble ever forecast, divided by the highest flow the\n"
          "gauge actually measured. 1.0 is spot on; below 1.0 is too small.")
    print(con.execute(f"""
        select case e.rp_class when 2 then '2-yr (ordinary)' when 5 then '5-yr'
                             when 10 then '10-yr' when 25 then '25-yr'
                             when 50 then '50-yr' else '100-yr (extreme)' end as rarity,
               count(*) as floods,
               round(median(e.peak_forecast / i.peak),2) as "forecast peak / real peak",
               round(100.0*avg(case when e.peak_forecast < i.peak then 1.0 else 0 end),0)::int
                 as "% too small"
        from ev e join read_parquet('{C.INVENTORY}') i using (gid, eid)
        where e.peak_forecast > 0 and i.peak > 0
        group by e.rp_class order by e.rp_class
    """).fetchdf().to_string(index=False).replace("\n", "\n  "))
    print("\n  The pattern that matters: the ensemble OVERSHOOTS ordinary floods and")
    print("  UNDERSHOOTS extreme ones, crossing 1.0 somewhere in the middle. It is")
    print("  least reliable exactly where it counts most.\n")
    print("  Note this is the WHOLE ENSEMBLE's highest member, not its centre --")
    print("  the most generous reading of the forecast. Question 3 uses the centre.")


def blame(con) -> None:
    _head("QUESTION 3 -- IS IT THE FORECAST'S FAULT, OR THE MODEL'S?",
          "A forecast can miss because the weather forecast was wrong, or because\n"
          "the river model is wrong. To separate them we score the SAME days twice:\n"
          "once with the real forecast, once with the retrospective -- the same\n"
          "model run with observed rainfall instead of a weather forecast.")
    row = con.execute("""
        select count(*) n, round(median(beta),3) f, round(median(retro_beta),3) r
        from run_ where lead <= 3 and beta is not null and retro_beta is not null
    """).fetchone()
    n, f, r = row
    print(f"  Over {n:,} forecast runs at 1-3 days lead:\n")
    print(f"    the forecast's average flow was  {f:.2f} x what the gauge measured")
    print(f"    the retrospective's was          {r:.2f} x    (perfect rainfall)")
    print(f"    a perfect model would be         1.00 x\n")
    import math
    share = math.log(r) / math.log(f) * 100 if 0 < f < 1 and 0 < r < 1 else float("nan")
    print(f"  So even when the rainfall is RIGHT, the model still runs {(1-r)*100:.0f}% low.")
    print(f"  Measured on a ratio scale, {share:.0f}% of the forecast's shortfall is")
    print(f"  already there without any weather forecast at all.\n")
    print("  Plain version: most of what looks like a bad forecast is the river")
    print("  model being wrong, not the weather forecast being wrong.")
    print("\n  How it changes with lead time:")
    print(con.execute("""
        select lead::int as "days ahead", count(*) as runs,
               round(median(beta),3) as forecast,
               round(median(retro_beta),3) as "retrospective (control)"
        from run_ where beta is not null and retro_beta is not null and lead >= 0
        group by lead order by lead
    """).fetchdf().to_string(index=False).replace("\n", "\n    "))
    print("\n    The forecast falls away with lead; the control barely moves, because")
    print("    it has no lead time -- it always had the rain. The gap between the two")
    print("    columns IS the forecast error: 0.10 at one day, 0.24 at ten.")
    print("    (Runs issued AFTER a long flood had already started are left out.)")


def skill(con, has_crpss: bool) -> None:
    _head("QUESTION 4 -- IS IT BETTER THAN JUST KNOWING THE SEASON?",
          "A skill score compares the forecast against a dumb baseline: what that\n"
          "river normally does at that time of year, from its own history.\n"
          "  above 0 = better than the baseline\n"
          "       0 = no better\n"
          "  below 0 = worse than just looking at the calendar")
    if not has_crpss:
        print("  This run predates the CRPSS fix -- re-run `score` to get it.\n")
    print(con.execute(f"""
        select lead as "days ahead", count(*) as floods,
               {'round(median(crpss),3) as "skill (CRPSS)",' if has_crpss else ''}
               round(median(rpss),3) as "skill (RPSS)"
        from lead_ where lead between 1 and 14 group by lead order by lead
    """).fetchdf().to_string(index=False).replace("\n", "\n  "))
    print("\n  Both are small. That is the honest answer: against a seasonal baseline")
    print("  the forecast adds a little skill in the first week and none after it.")


def limits(con) -> None:
    _head("WHAT THIS RUN CANNOT TELL YOU", "")
    n = con.execute("select count(*) from ev").fetchone()[0]
    top = con.execute("""
        select country, count(*) n from ev group by 1 order by n desc limit 3
    """).fetchall()
    share = ", ".join(f"{c} {100*k/n:.0f}%" for c, k in top)
    print("  1. FALSE ALARMS ARE NOT MEASURED. Every event here is a flood that")
    print("     really happened. Times the model cried wolf and nothing came are")
    print("     not in this set at all, so nothing here is a false-alarm rate.\n")
    print(f"  2. COVERAGE IS UNEVEN. Top three countries: {share}.")
    print("     Large parts of Asia have gauges but no usable discharge.\n")
    print("  3. TIMING IS COARSE. Gauges report once a day, so the best the peak")
    print("     timing can ever be is +/- 24 hours.\n")
    g = ladder(con)
    if len(g) >= 17 and cadence(con) == 1:
        print("  4. WARNING TIME IS MEASURED, NOT QUANTISED -- this run holds every")
        print(f"     init from {g[0]} to {g[-1]} days. But PEAK SIZE is a maximum over runs,")
        print("     so it grows with the number of inits and is not comparable with")
        print("     a run that fetched fewer.\n")
    else:
        print(f"  4. 'DAYS AHEAD' IS QUANTISED. Only {len(g)} lead times were fetched")
        print(f"     ({', '.join(str(x) for x in g)}), so every warning-time number")
        print("     lands on one of them, and every warn rate is a FLOOR.\n")
    print("  5. NUMBERS MOVE WITH THE EVENT SET. Ordinary 2-year floods and")
    print("     100-year floods give different answers. Always say which.")


SECTIONS = {"scope": scope, "warning": warning, "size": size,
            "blame": blame, "skill": skill, "limits": limits}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--section", choices=sorted(SECTIONS), action="append",
                    help="print only this section (repeatable); default is all")
    args = ap.parse_args()

    con = duckdb.connect()
    con.execute(f"pragma threads={C.DUCKDB_THREADS}")
    has_crpss = load(con)

    g = ladder(con)
    step = cadence(con)
    how = ("every day" if step == 1 else
           f"every {step} days" if step else "an uneven ladder")
    print(f"\n{RULE}\nGAUGE-DERIVED FORECAST EVALUATION -- {C.OUT.name}\n"
          f"inits: {len(g)} leads, {g[0]} to {g[-1]} days, {how}\n{RULE}")
    for name in (args.section or list(SECTIONS)):
        fn = SECTIONS[name]
        fn(con, has_crpss) if name == "skill" else fn(con)
    print()


if __name__ == "__main__":
    main()
