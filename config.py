"""Paths, constants and tunables for the gauge-derived forecast evaluation.

Everything a run depends on is here, and everything that could reasonably
change -- the gauge database, the forecast bucket, the archive window, the
output directory -- is overridable from the environment, because the forecast
source is expected to change: reforecasts will extend the archive backwards,
and they may not live in the same bucket.

Nothing in this package writes to the app. Method and reasoning live in
docs/03-gauge-derived-evaluation.md; findings in docs/04-gauge-derived-results.md.
"""

import os
from pathlib import Path

import numpy as np

# This package used to live at <app>/scripts/gauge_eval, two levels down; it is
# now its own repository, so the root is the directory this file sits in.
ROOT = Path(__file__).resolve().parent

# ---------------------------------------------------------------- inputs

# The gauge database. There is no useful default -- the file is several
# gigabytes and lives wherever it was built -- so this is a bare name and the
# real path comes from the environment.
GAUGE_DB = Path(os.environ.get("GAUGE_EVAL_DB", "river-gauges.duckdb"))

# Storage version 69 needs duckdb >= 2.0; an older client refuses to open it.
# Named rather than hard-coded: whichever interpreter you use has to satisfy it.
PYTHON_HINT = "a Python with duckdb >= 2.0"

def require_gauge_db() -> Path:
    """The gauge database, or a message saying how to point at it.

    Attaching a path that does not exist does not fail there: DuckDB attaches
    happily and the run dies three frames later on `table locations does not
    exist`, which reads as a schema problem rather than a missing file.
    """
    if not GAUGE_DB.exists():
        raise SystemExit(
            f"gauge database not found at: {GAUGE_DB}\n"
            f"Set GAUGE_EVAL_DB to point at it, and run with {PYTHON_HINT}:\n"
            f"    export GAUGE_EVAL_DB=/path/to/river-gauges.duckdb"
        )
    return GAUGE_DB


FORECAST_BASE = os.environ.get(
    "GAUGE_EVAL_FORECAST_BASE",
    "http://geoglows-v2-forecasts.s3-us-west-2.amazonaws.com",
)

# Bucket listing endpoint, used by `discover_archive` so the window is measured
# rather than assumed. Override together with FORECAST_BASE for a reforecast set.
FORECAST_LIST_URL = os.environ.get(
    "GAUGE_EVAL_FORECAST_LIST",
    "http://geoglows-v2-forecasts.s3-us-west-2.amazonaws.com/?list-type=2&delimiter=/",
)

# ---------------------------------------------------------------- outputs

OUT = Path(os.environ.get("GAUGE_EVAL_OUT", ROOT / ".gauge-eval"))
INVENTORY = OUT / "inventory.parquet"       # stage 1: one row per gauge event
GAUGES = OUT / "gauges.parquet"             # stage 1: one row per fitted gauge
INDEX_MAP = OUT / "reach_index.parquet"     # stage 2: river_id -> forecast index
RIVID_NPY = OUT / "rivid.npy"               # stage 2: cached, truncated rivid array
PLAN = OUT / "fetch_plan.parquet"           # stage 3: (chunk, date) -> reaches
EXTRACTS = OUT / "extracts"                 # stage 4: one .npz per init date
CHECKPOINT = OUT / "fetched.txt"            # stage 4: completed init dates
CHECKPOINT_SIG = OUT / "fetched.sig"        # stage 4: fingerprint of the plan
                                            #   those dates were fetched for
OBSERVED = OUT / "observed.parquet"         # stage 4: observed series per event
CLIMATOLOGY = OUT / "climatology.parquet"   # stage 4: seasonal reference record
SCORES = OUT / "scores.parquet"             # stage 5: per event x lead
ROLLUP = OUT / "rollup.parquet"             # stage 5: aggregated

# ---------------------------------------------------- forecast array layout

N_MEMBERS = 51          # ensemble members. Member 52 (index 51) is the hi-res
                        # deterministic run -- NOT a member, never scored.
HIRES_INDEX = 51
N_RIVERS = 6_838_900    # declared shape; the rivid chunks sum to 12 more
CHUNK_REACH = 686       # Qout chunk extent along the river axis
TIME_SLOTS = 280
N_STEPS = 120           # real ensemble steps
STEP_HOURS = 3
HORIZON_HOURS = 357     # (N_STEPS - 1) * STEP_HOURS

# The 280-slot time axis is the UNION of two cadences: hourly 0->240 h (241
# slots) then 3-hourly 240->357 h (39 slots). The hi-res run fills slots 0..239.
# The 51 ensemble members fill only every third slot of the hourly region plus
# the whole 3-hourly tail; everything else is NaN.
#
# Slicing [:120] therefore returns a NaN comb, not a series. Verified
# byte-for-byte against the npm client on reach 120389129 / 2025-03-03.
ENS_SLOTS = np.r_[np.arange(0, 241, 3), np.arange(241, TIME_SLOTS)]
assert len(ENS_SLOTS) == N_STEPS

# Lead hours of each retained step, measured from the run's 00Z initialisation.
ENS_LEAD_HOURS = np.arange(N_STEPS) * STEP_HOURS

# ---------------------------------------------------------------- windows

# A 00Z run covers its init day 00:00 through init+14 d 21:00 (357 h). So a run
# initialised 15 days before an event ends at 21:00 the DAY BEFORE the event and
# never sees it. 14 is the largest lead that still covers the event day in full.
MAX_LEAD_DAYS = HORIZON_HOURS // 24          # 14

# Init dates to fetch per event, as days before the event's start day.
#
# Measured twice. On 2026-11-28 the five sub-ladders were scored against each
# other from one set of extracts (`assemble --leads`); on 2026-11-29 `full` was
# fetched outright and scored against ladder6 on the same events.
#
# Safe on any ladder: every per-run metric (beta, r, KGE, NSE) is identical to
# four decimals, so nothing about the model's low centre or its timing depends
# on which inits were sampled.
#
# NOT safe on a sparse ladder, and the first sweep could not see the third of
# these because it measured everything against ladder6:
#   * warn rates are FLOORS -- ladder6 reports 42% of RP100 floods ever reached,
#     `full` reports 52%, and the gap widens with rarity;
#   * warning time is a rung position, not a measurement -- the same events read
#     3.0 d or 1.0 d depending only on whether there is a rung at 3;
#   * per-lead CRPS is a comb, 1.44x higher at rung leads, because a lead-L
#     bucket holds the event's start day only when L is a rung. `full` shows the
#     real curve is nearly flat, so the comb was pure artefact;
#   * the ENVELOPE (peak forecast / peak observed) is a maximum over runs and so
#     grows with the ladder -- 1.079x from ladder6 to `full`. Never quote an
#     envelope figure without its run count;
#   * RPSS coverage is 62% of lead slots on ladder6 against 99% on `full`. A
#     lead-L bucket holds one day per run, so six rungs give it ~6 days, often
#     too few to contain any threshold crossing -- and then the climatological
#     reference is right by default and the skill ratio is undefined.
#
# `ladder6` stays the default because it is the cheap development ladder:
# 1,151 GB and 4.2 h, against 2,459 GB and 9.1 h for `full`. Published numbers
# come from `full`. See docs/04-gauge-derived-results.md, "The full ladder".
LADDERS = {
    "ladder6": (1, 3, 5, 7, 10, 14),
    "ladder5": (1, 3, 5, 7, 10),
    "ladder4": (1, 3, 7, 14),
    "ladder3": (1, 5, 10),
    "ladder2": (1, 14),
    # Every init that can see the event, plus two after onset.
    "full": tuple(range(-2, MAX_LEAD_DAYS + 1)),
}
DEFAULT_LADDER = "ladder6"

# Observed days kept around an event, and the completeness test.
OBS_PAD_DAYS = 2

# Multi-day events. Half of all events last one day and 96% fit inside a single
# run's 15-day horizon, but 4% do not: an event that starts on S and ends after
# S+13 is not covered to its end even by the lead-1 run. Those get CONTINUATION
# inits every 14 days through the body, so every event day is seen at short lead.
# Measured cost of that coverage: +1.3% fetches. It is not worth skipping.
CONTINUATION_STRIDE_DAYS = 14

# A gauge sitting above its own RP2 for 765 days is a bad fit or a regulated
# river, not a flood. Coverage stops after this many days and the event carries
# an `overlong` flag -- flagged, not deleted, so it filters at analysis time.
MAX_EVENT_DAYS = 30

# ---------------------------------------------------------------- inventory

RP_LEVELS = (2, 5, 10, 25, 50, 100)   # matches src/lib/types.ts RP_LEVELS
EVENT_RP = 2                          # an event is an excursion above this level
MERGE_GAP_DAYS = 3                    # exceedance days further apart start a new event

TIER_A_MIN_MAXIMA = 20                # decided 2026-11-24
TIER_B_MIN_MAXIMA = 2                 # matches returnPeriodsFromSeries' floor

# ---------------------------------------------------------------- transfer

# 16 saturates the pipe; 32 and 48 measured no faster. More connections only
# costs sockets.
WORKERS = int(os.environ.get("GAUGE_EVAL_WORKERS", "16"))

# What `plan` costs a run at. BOTH figures come from completed runs, not probes.
#
# Chunk size: the costing pass sampled 120 chunks and got 15.27 MB, which ran
# 1.4% high. Two full runs since agree to within 0.02 MB of each other --
# 15.06 MB over 76,464 fetches and 15.04 over 14,280.
#
# Rate: 84 MB/s is a short-probe peak and does not survive an hour. Sustained
# was 67 MB/s over 0.89 h and 76 MB/s over 4.21 h; 74 is the combined figure
# over 1,366 GB. Planning at the probe peak made every printed wall clock about
# 10% optimistic, which is how the full pass predicted 3.9 h and took 4.21.
CHUNK_MB = 15.05
PLAN_RATE_MBPS = 74.0
HTTP_TIMEOUT = 180
HTTP_RETRIES = 4
DUCKDB_THREADS = int(os.environ.get("GAUGE_EVAL_DUCKDB_THREADS", "6"))


def ensure_out() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    EXTRACTS.mkdir(parents=True, exist_ok=True)
