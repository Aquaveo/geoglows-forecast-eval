#!/usr/bin/env bash
# Wait for the comprehensive fetch to finish, then score it and write a summary.
#
# The scoring accumulators are additive, so a partial fetch would score fine --
# it would just be a smaller sample. This waits anyway, because a number read
# tomorrow morning should not quietly rest on half the archive. If the fetch
# ends early the log says how many dates it actually had.
#
# Paths come from local.env beside this script, or from the environment:
# GAUGE_EVAL_DB, GAUGE_EVAL_OUT, and GAUGE_EVAL_PY for the interpreter.
set -uo pipefail
cd "$(dirname "$0")"
if [ -f ./local.env ]; then . ./local.env; fi

export GAUGE_EVAL_DB=${GAUGE_EVAL_DB:-river-gauges.duckdb}
export GAUGE_EVAL_OUT=${GAUGE_EVAL_OUT:-$PWD/.gauge-eval-all}
export PYTHONUNBUFFERED=1
PY=${GAUGE_EVAL_PY:-python}

[ -d "$GAUGE_EVAL_OUT" ] || {
  echo "GAUGE_EVAL_OUT=$GAUGE_EVAL_OUT does not exist. Set it in local.env." >&2
  exit 1; }

LOG="$GAUGE_EVAL_OUT/after_download.log"
PID="${1:-}"
EXPECT=229

say(){ echo "[$(date '+%F %T')] $*" >> "$LOG"; }

say "waiting for the fetch (pid ${PID:-none})"
if [ -n "$PID" ]; then
  while kill -0 "$PID" 2>/dev/null; do sleep 120; done
fi
say "fetch process has exited"

n=$(ls "$GAUGE_EVAL_OUT"/extracts/*.npz 2>/dev/null | wc -l)
say "extract files on disk: $n of $EXPECT expected"
if [ "$n" -lt 20 ]; then
  say "ABORT: only $n extracts. Not scoring."
  exit 1
fi
[ "$n" -lt "$EXPECT" ] && say "NOTE: partial archive. Scores are a smaller sample, not wrong ones."

say "scoring (expect roughly 18 s per date, so ~$(( n * 18 / 60 )) min)"
$PY run.py score-grid >> "$LOG" 2>&1
rc=$?
say "score-grid exited $rc"
[ "$rc" -ne 0 ] && exit 1

say "writing the morning summary"
$PY - >> "$LOG" 2>&1 <<'PYEOF'
import duckdb, os, numpy as np
out = os.environ["GAUGE_EVAL_OUT"]
con = duckdb.connect()
f = f"read_parquet('{out}/scores_grid.parquet')"
print("\n=== CRPSS BY LEAD, every gauge, every day ===")
print(f"  {'lead':<6}{'gauges':>9}{'pairs':>12}{'CRPSS':>9}{'fair':>9}")
for r in con.execute(f"""
  select lead, count(*) g, sum(n) pairs,
         1 - sum(crps)/nullif(sum(crps_ref),0) crpss,
         1 - sum(crps_fair)/nullif(sum(crps_ref),0) fair
  from {f} where n_ref > 0 group by 1 order by 1""").fetchall():
    print(f"  {r[0]:<6}{r[1]:>9,}{r[2]:>12,}{r[3]:>9.3f}{r[4]:>9.3f}")
r = con.execute(f"""
  select count(distinct gid) g, sum(n) pairs,
         1 - sum(crps)/sum(crps_ref) crpss
  from {f} where n_ref > 0""").fetchone()
print(f"\n  {r[0]:,} gauges, {r[1]:,} forecast-observation pairs, pooled CRPSS {r[2]:.3f}")

rk = con.execute(f"select rank_counts from {f}").df()
tot = np.zeros(52, dtype=np.int64)
for a in rk.rank_counts: tot += np.asarray(a)
n = tot.sum()
print(f"\n=== RANK HISTOGRAM, {n:,} pairs ===")
print(f"  below all 51 members: {tot[0]/n*100:5.1f}%   (uniform 1.9%)")
print(f"  above all 51 members: {tot[51]/n*100:5.1f}%")
print(f"  inside the ensemble : {tot[1:51].sum()/n*100:5.1f}%   (uniform 96.2%)")
print("\nThese are ALL DAYS. The event-only run gave 7.9% below / 43.7% above,")
print("so the sign of the bias depends on the regime -- read them together.")
PYEOF

say "DONE. scores_grid.parquet is ready; the map still needs a grid roll-up step."
