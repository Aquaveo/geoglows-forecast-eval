#!/usr/bin/env bash
# Re-copy the metric code from a geoglows-evax checkout, or report drift.
# See vendor/README.md. The app is the source of truth; this is the copy.
set -euo pipefail

FILES=(
  alignment arrayStats floodCheck leadBuckets types
  ingest/cadence ingest/grid
  metrics/contingency metrics/crps metrics/csi metrics/csiByLead
  metrics/kge metrics/peakTimingByRun metrics/references metrics/rps
  metrics/season metrics/thresholdCrossing
)

CHECK=0
[ "${1:-}" = "--check" ] && { CHECK=1; shift; }
APP="${1:-${GEOGLOWS_EVAX:-../geoglows-evax}}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEST="$HERE/evax-lib"

[ -d "$APP/src/lib" ] || {
  echo "no src/lib under: $APP" >&2
  echo "pass the geoglows-evax checkout, or set GEOGLOWS_EVAX" >&2
  exit 2
}

drift=0
for f in "${FILES[@]}"; do
  src="$APP/src/lib/$f.ts"
  dst="$DEST/$f.ts"
  [ -f "$src" ] || { echo "MISSING UPSTREAM  src/lib/$f.ts"; drift=1; continue; }
  if ! diff -q "$src" "$dst" >/dev/null 2>&1; then
    drift=1
    if [ "$CHECK" = 1 ]; then
      echo "DRIFTED  $f.ts"
      diff -u "$dst" "$src" | sed 's/^/    /' | head -20
    else
      mkdir -p "$(dirname "$dst")"
      cp "$src" "$dst"
      echo "synced   $f.ts"
    fi
  fi
done

if [ "$CHECK" = 1 ]; then
  [ "$drift" = 0 ] && { echo "in sync with $APP"; exit 0; } || exit 1
fi
git -C "$APP" rev-parse HEAD > "$DEST/.synced-from" 2>/dev/null || true
[ "$drift" = 0 ] && echo "already in sync" || echo "synced from $(cat "$DEST/.synced-from" 2>/dev/null)"
