#!/usr/bin/env bash
# Wait for pass 1 to finish, then re-plan at the FULL re-forecast grid and
# resume. Pass 1's 29 dates are kept: the checkpoint now signs each date with
# its reach set, and widening the DATE set leaves those unchanged.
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

LOG="$GAUGE_EVAL_OUT/pass2.log"
PID="${1:-}"

say(){ echo "[$(date '+%F %T')] $*" >> "$LOG"; }

say "waiting for pass 1 (pid ${PID:-none})"
if [ -n "$PID" ]; then
  while kill -0 "$PID" 2>/dev/null; do sleep 60; done
fi
say "pass 1 process has exited"

n=$(ls "$GAUGE_EVAL_OUT"/extracts/*.npz 2>/dev/null | wc -l)
say "pass 1 left $n extract files"
if [ "$n" -lt 20 ]; then
  say "ABORT: expected ~29 extract files, found $n. Not starting pass 2."
  exit 1
fi

say "re-planning at the full grid (229 dates)"
$PY run.py plan-all >> "$LOG" 2>&1 || { say "ABORT: plan-all failed"; exit 1; }

say "resuming extract -- the $n finished dates should be kept, not refetched"
$PY run.py extract --skip-observed >> "$LOG" 2>&1
rc=$?
say "pass 2 finished with exit code $rc"
say "extracts now: $(ls "$GAUGE_EVAL_OUT"/extracts/*.npz 2>/dev/null | wc -l) files, $(du -sh "$GAUGE_EVAL_OUT/extracts" | cut -f1)"
