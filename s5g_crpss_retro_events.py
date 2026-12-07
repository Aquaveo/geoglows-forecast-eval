"""Stage 5g -- flood-window CRPS against the model's own retrospective.

WHY THIS EXISTS. Stage 5e asks "how much of the error is the weather forecast's
rather than the model's?" on the every-day run. The flood-window run -- the one
the Forecast layer group is built from -- could only ever ask it against the
GAUGE's seasonal climatology, which is the harshest reference there is inside a
flood window and charges the forecast the reach-level offset in full before the
weather is considered. Pooled, that reference puts the every-day CRPSS at -1.07
and the retrospective puts it at +0.08. The flood-window group had no such
twin, so the sign of its headline was a property of the reference alone.

HOW THE DENOMINATOR IS BUILT, EXACTLY. The retrospective has no lead -- it is
one deterministic series per reach-day -- so a per-lead denominator has to be
restricted to the days that lead actually scored, or the two sides are not
measured on the same weather. They are recoverable: `perRun` carries each run's
init date and `perLead` carries the horizon day, so lead L of a run initialised
on day I scored the target day I + L. The denominator at lead L is therefore
summed over exactly {I + L : runs I}, intersected with the scored window --
which is what the join to observed.parquet enforces, since a day with no
reading was never in the numerator either.

WHAT IS AND IS NOT COMPARABLE. CRPS reduces to |x - y| for a deterministic
point forecast, which is the only reason a one-member reference can stand inside
a CRPS skill score at all. But a 51-member ensemble may hedge where a point
forecast may not, so the ensemble MEAN's absolute error (`crpsMae`, already in
the scores) is carried through as well. The honest point-against-point figure is
that column over the retrospective's, not the first one. Both are written.

    GAUGE_EVAL_OUT=.gauge-eval-full python -I s5g_crpss_retro_events.py [out.parquet]
"""
from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config as C

RUN = Path(C.OUT)
SRC = RUN / "scores.ndjson"
RETRO = RUN / "retrospective.parquet"
OBS = RUN / "observed.parquet"
OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else RUN / "crpss_retro_events.parquet"
EPOCH = dt.date(1970, 1, 1)

for p in (SRC, RETRO, OBS):
    if not p.exists():
        sys.exit(f"missing input: {p}")

# ---- pass 1: the numerator, and the (init, lead) coverage it rests on ------
lead_rows = {k: [] for k in ("gid", "eid", "lead", "n", "crps", "crps_mae",
                             "crps_ref")}
cov_rows = {k: [] for k in ("gid", "eid", "lead", "day")}
skipped = {"no_perlead": 0, "no_perrun": 0, "bad_init": 0}
n_rec = 0

with SRC.open() as fh:
    for line in fh:
        if not line.strip():
            continue
        r = json.loads(line)
        if r.get("error") is not None or r.get("gid") is None:
            continue
        gid, eid = int(r["gid"]), float(r.get("eid") or 0)
        pl, pr = r.get("perLead") or [], r.get("perRun") or []
        if not pl:
            skipped["no_perlead"] += 1
            continue
        if not pr:
            skipped["no_perrun"] += 1
            continue
        inits = []
        for run in pr:
            s = str(run.get("init") or "")
            if len(s) != 8 or not s.isdigit():
                skipped["bad_init"] += 1
                continue
            inits.append((dt.date(int(s[:4]), int(s[4:6]), int(s[6:])) - EPOCH).days)
        if not inits:
            continue
        for p in pl:
            lead = p.get("lead")
            n = p.get("nSteps") or 0
            if lead is None or not n or p.get("crps") is None:
                continue
            lead = int(lead)
            lead_rows["gid"].append(gid)
            lead_rows["eid"].append(eid)
            lead_rows["lead"].append(lead)
            lead_rows["n"].append(int(n))
            lead_rows["crps"].append(float(p["crps"]))
            lead_rows["crps_mae"].append(
                None if p.get("crpsMae") is None else float(p["crpsMae"]))
            lead_rows["crps_ref"].append(
                None if p.get("crpsRef") is None else float(p["crpsRef"]))
            for i in inits:
                cov_rows["gid"].append(gid)
                cov_rows["eid"].append(eid)
                cov_rows["lead"].append(lead)
                cov_rows["day"].append(i + lead)
        n_rec += 1
        if n_rec % 5000 == 0:
            print(f"  {n_rec:,} events read")

print(f"events read: {n_rec:,}   skipped: {skipped}")
print(f"per-lead rows: {len(lead_rows['gid']):,}   coverage rows: {len(cov_rows['gid']):,}")

con = duckdb.connect()
con.register("lead_t", pa.table(lead_rows))
con.register("cov_t", pa.table(cov_rows))

# ---- pass 2: the denominator, on exactly those target days ----------------
# The join to observed.parquet is the window filter: a day with no reading was
# never scored on the forecast side either, so it must not be in the reference.
con.execute(f"""
    create or replace table den as
    select c.gid, c.eid, c.lead,
           count(*)                        as n_retro,
           sum(abs(r.retro - o.discharge)) as sum_ae_retro,
           sum(abs(o.discharge))           as sum_abs_obs
    from (select distinct gid, eid, lead, day from cov_t) c
    join read_parquet('{OBS}')   o
      on o.gid = c.gid and o.eid = c.eid and o.day = c.day
    join read_parquet('{RETRO}') r
      on r.gid = c.gid and r.eid = c.eid and r.day = c.day
    where o.discharge is not null and r.retro is not null
    group by c.gid, c.eid, c.lead
""")

# crps and crpsMae are MEANS over the lead's nSteps target days (1 - crps/ref
# reproduces the stored crpss exactly), so a sum needs the weight back.
out = con.execute("""
    select l.gid, l.lead,
           sum(l.n)                                   as n,
           sum(l.crps * l.n)                          as sum_crps,
           sum(l.crps_mae * l.n)                      as sum_crps_mae,
           sum(l.crps_ref * l.n)                      as sum_crps_ref,
           sum(d.sum_ae_retro / nullif(d.n_retro, 0) * l.n) as sum_ae_retro,
           sum(d.n_retro)                             as n_retro
    from lead_t l join den d
      on d.gid = l.gid and d.eid = l.eid and d.lead = l.lead
    group by l.gid, l.lead
    order by l.gid, l.lead
""").to_arrow_table()

pq.write_table(out, OUT)
print(f"\nwrote {OUT}  ({out.num_rows:,} gauge x lead rows)")

chk = con.execute(f"""
    select count(distinct gid)                                 as gauges,
           1 - sum(sum_crps)/nullif(sum(sum_ae_retro),0)       as crpss_retro_pooled,
           1 - sum(sum_crps_mae)/nullif(sum(sum_ae_retro),0)   as mean_ae_skill_pooled,
           1 - sum(sum_crps)/nullif(sum(sum_crps_ref),0)       as crpss_clim_pooled
    from read_parquet('{OUT}')
""").df()
print(chk.T.to_string(header=False))
