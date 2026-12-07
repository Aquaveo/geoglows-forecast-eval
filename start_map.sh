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
#   no GAUGE_EVAL_GRID_DIR -> no All-days layers, no rank histograms
#
# GAUGE_EVAL_OUT is the EVENT run, because gauge_map.parquet is built there and
# it is the spine of the map. Everything scored on every day is in the grid run.
# Machine paths are checked in deliberately: this repository is private and
# never leaves the machine the data sits on.
set -euo pipefail

EVENT_RUN=/home/rhuber/development/geoglows-evax/.gauge-eval-full
GRID_RUN=/mnt/d/geoglows-forecast-eval/.gauge-eval-all
PEAKBOX_RUN=/mnt/d/geoglows-forecast-eval/peakbox
PY=/home/rhuber/miniconda3/envs/geoglows-eval/bin/python

cd "$(dirname "$0")"

export GAUGE_EVAL_OUT="$EVENT_RUN"
export GAUGE_EVAL_GRID_DIR="$GRID_RUN"
export GAUGE_EVAL_BOXES="$GRID_RUN/boxes_grid.parquet"
export GAUGE_EVAL_FDC="$GRID_RUN/fdc.parquet"
export GAUGE_EVAL_PEAKBOX="$PEAKBOX_RUN/peakbox.parquet"

for f in "$GAUGE_EVAL_OUT/gauge_map.parquet" "$GAUGE_EVAL_BOXES" \
         "$GAUGE_EVAL_FDC" "$GAUGE_EVAL_PEAKBOX"; do
  [ -e "$f" ] || echo "warning: $f is missing -- the page will be short a panel" >&2
done

exec "$PY" ./serve_map.py "$@"
