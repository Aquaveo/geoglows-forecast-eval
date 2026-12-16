#!/usr/bin/env bash
# Start the gauge map against the comprehensive run.
#
# This exists because the outputs of one evaluation live in FOUR directories and
# the server silently serves a half-empty page if any of them is unnamed. Each
# omission looks like a result rather than a misconfiguration:
#
#   no GAUGE_EVAL_PEAKBOX  -> "No peak-box table in this run" on both peak cards,
#                             when the table is right there on disk
#   no GAUGE_EVAL_BOXES    -> no ensemble panel on any gauge
#   no GAUGE_EVAL_FDC      -> the two percentile axes disappear, m3/s only
#   no GAUGE_EVAL_GRID_DIR -> no every-day layers, no rank histograms
#   no GAUGE_EVAL_SD       -> "the Series Distance layers will be empty", because
#                             the default looks for the table in the EVENT run
#                             while s5f_series_distance.py writes it to the GRID run
#   no GAUGE_EVAL_HIST_DIR -> no Retrospective layer group and no Retrospective
#                             section on any gauge. This one is OPTIONAL and
#                             lives in a different repository, so its absence
#                             is a configuration, not a mistake.
#
# GAUGE_EVAL_OUT is the EVENT run, because gauge_map.parquet is built there and
# it is the spine of the map. Everything scored on every day is in the grid run.
#
# The roots come from the environment, not from this file. Put your own paths in
# local.env beside this script -- untracked, so a machine's layout stays out of
# the repository -- or export them yourself:
#
#   GAUGE_EVAL_EVENT_RUN    the event run, which holds gauge_map.parquet
#   GAUGE_EVAL_GRID_RUN     the every-day run: boxes, fdc, the grid parquets
#   GAUGE_EVAL_PEAKBOX_RUN  where peakbox.parquet sits
#   GAUGE_EVAL_PY           the interpreter, when it is not the one on PATH
#   GAUGE_EVAL_DB           the gauge database, needed only by the optional
#                           Retrospective group below
#   GAUGE_EVAL_HIST_RUN     optional: a geoglows-historical-eval global output
#                           directory, the same one its own `serve.py --global`
#                           reads. Normally a v2 run, because the forecast
#                           archive is v2 and the retrospective earns its place
#                           as a reference by being the SAME model.
set -euo pipefail

cd "$(dirname "$0")"
if [ -f ./local.env ]; then . ./local.env; fi

EVENT_RUN=${GAUGE_EVAL_EVENT_RUN:-$PWD/.gauge-eval-full}
GRID_RUN=${GAUGE_EVAL_GRID_RUN:-$PWD/.gauge-eval-all}
PEAKBOX_RUN=${GAUGE_EVAL_PEAKBOX_RUN:-$GRID_RUN/peakbox}
PY=${GAUGE_EVAL_PY:-python}
HIST_RUN=${GAUGE_EVAL_HIST_RUN:-}

export GAUGE_EVAL_OUT="$EVENT_RUN"
export GAUGE_EVAL_GRID_DIR="$GRID_RUN"
export GAUGE_EVAL_BOXES="$GRID_RUN/boxes_grid.parquet"
export GAUGE_EVAL_FDC="$GRID_RUN/fdc.parquet"
export GAUGE_EVAL_PEAKBOX="$PEAKBOX_RUN/peakbox.parquet"
export GAUGE_EVAL_SD="$GRID_RUN/series_distance.parquet"
# The server did not need the gauge database until the Retrospective group:
# that group's join key is the GAUGE, and the historical run's metrics parquet
# carries no gid, so the fname->gid bridge is rebuilt from `locations` and
# `providers` here. local.env sets this variable but does not export it, which
# is why it has to be re-exported rather than inherited.
export GAUGE_EVAL_DB="${GAUGE_EVAL_DB:-river-gauges.duckdb}"
# Optional and in another repository, so it is exported only when it is named.
# Exporting an empty value would be the same as not exporting it, but being
# explicit here keeps the "four directories" list above honest about which ones
# the page cannot do without.
if [ -n "$HIST_RUN" ]; then export GAUGE_EVAL_HIST_DIR="$HIST_RUN"; fi

for f in "$GAUGE_EVAL_OUT/gauge_map.parquet" "$GAUGE_EVAL_BOXES" \
         "$GAUGE_EVAL_FDC" "$GAUGE_EVAL_PEAKBOX" "$GAUGE_EVAL_SD"; do
  [ -e "$f" ] || echo "warning: $f is missing -- the page will be short a panel" >&2
done

exec "$PY" ./serve_map.py "$@"
