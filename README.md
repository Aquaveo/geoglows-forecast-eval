# geoglows-forecast-eval

Scores **RFS ensemble forecasts** against observed discharge, for floods found
in the gauge record, and draws the result as a per-gauge world map.

RFS is the hydrological model delivered through GEOGLOWS. This repository is
the batch half of its evaluation: it reads the forecast archive, finds every
flood each gauge recorded inside it, and scores what the forecast said about
each one — then collapses that to one row per gauge for the map.

## Where this sits

| repository | scores | against |
|---|---|---|
| **geoglows-forecast-eval** (here) | the **forecast** archive, 2024-07-01 onward | floods in the gauge record |
| [geoglows-historical-eval](https://github.com/Aquaveo/geoglows-historical-eval) | the **retrospective**, 1940 onward | the whole paired daily record |
| [geoglows-evax](https://github.com/Aquaveo/geoglows-evax) | one reach, one event, in the browser | an uploaded gauge CSV |

The third is the app this grew out of, and still depends on. **The app is the
source of truth for metric code** — but which stages honour that differs, and
the distinction matters when a number is quoted:

| | scores | metric code |
|---|---|---|
| **event run** — `s5_assemble`, `s5_score`, `s5h_rps_timing_tolerance`, `s6_rollup` | flood windows | `score.ts`, over the app's own `src/lib` vendored under [`vendor/evax-lib`](vendor/README.md). A batch number and an app number are the same number. |
| **grid run** — `s5c_score_grid` and the stages built on it | every gauge, every day | its own vectorised numpy. `crps_batch` reimplements CRPS deliberately, for speed: 350,000 sorts per init date across 229 dates is not something `score.ts` can carry. |

The grid run is what every "All days" layer on the map rests on, so that second
row covers more of the page than it looks. The reimplementation is faithful —
checked against the app's brute-force form, agreeing to 4.3e-14 at 11 members
and 8.5e-14 at 51 — but `vendor/sync.sh` does not watch it, so the agreement is
not currently guarded by anything. Treat a change to either side as a change to
both until that guard exists.

## What you need

- **A Python with `duckdb >= 2.0`.** The gauge database is storage version 69
  and older clients refuse to open it.
- **The gauge database**, pointed at by `GAUGE_EVAL_DB`. There is no default:
  it is several gigabytes and lives wherever it was built.
- **Node**, for the scoring stage. `npm install` pulls one package, rolldown.

```bash
export GAUGE_EVAL_DB=/path/to/river-gauges.duckdb
npm install
```

### Every environment variable

`GAUGE_EVAL_DB` is the only one you must set. Everything else defaults to the
run directory, so a fresh clone works — but the defaults are listed because
several stages read a file an earlier stage wrote, and when one is missing the
failure looks like a missing file rather than a missing setting.

| variable | default | what it is |
|---|---|---|
| `GAUGE_EVAL_DB` | `river-gauges.duckdb` (relative) | **Required.** The gauge database, several GB; `require_gauge_db()` says so if it is not found |
| `GAUGE_EVAL_OUT` | `.gauge-eval` beside `run.py` | The run directory. Almost everything below is derived from it, so pointing this at another run moves them all together |
| `GAUGE_EVAL_RETRO` | `$GAUGE_EVAL_OUT` | Retrospective store, to borrow another run's instead of re-fetching |
| `GAUGE_EVAL_SIM_RP` | `$OUT/sim_return_periods.parquet` | Stage 2b's output, read by stage 4c |
| `GAUGE_EVAL_MODEL_RP` | `gauges_grid_model.parquet` | Stage 4c's output, read by 5c, 5e and 7b |
| `GAUGE_EVAL_MODEL_TABLE` | `$OUT/v2-model-table.parquet` | Optional: stream order and drainage area for the map. Absent, the map simply reports no stream order |
| `GAUGE_EVAL_GRID_SCORES` | unset | Grid scores for the map; no default, the map omits those layers without it |
| `GAUGE_EVAL_GRID_DIR` | the boxes file's directory | Where `serve_map.py` looks for the grid parquets |
| `GAUGE_EVAL_PEAKBOX` | `$OUT/peakbox.parquet` | Stage 5d's output |
| `GAUGE_EVAL_SD` | `$OUT/series_distance.parquet` | Stage 5f's output |
| `GAUGE_EVAL_FDC` | `$OUT/fdc.parquet` | Stage 4d's output |
| `GAUGE_EVAL_BOXES` | `$OUT/boxes_grid.parquet` | Stage 5c's output |
| `GAUGE_EVAL_RIVID` | `$OUT/rivid.npy` | Stage 2's cached river-id array |
| `GAUGE_EVAL_WORKERS` | `16` | Fetch concurrency. 16 saturates a measured 84 MB/s; more does not help |
| `GAUGE_EVAL_DUCKDB_THREADS` | `6` | DuckDB thread count |
| `GAUGE_EVAL_FORECAST_BASE` | the public S3 bucket | Forecast archive root, for pointing at reforecasts |
| `GAUGE_EVAL_FORECAST_LIST` | that bucket's list endpoint | How the archive window is discovered |
| `GAUGE_MAP_PORT` | `8766` | Port `serve-map` listens on |
| `GAUGE_EVAL_EVENT_RUN` | `.gauge-eval-full` beside `run.py` | `start_map.sh` only: the event run it points `GAUGE_EVAL_OUT` at |
| `GAUGE_EVAL_GRID_RUN` | `.gauge-eval-all` beside `run.py` | `start_map.sh` only: the every-day run the grid parquets are read from |
| `GAUGE_EVAL_PEAKBOX_RUN` | `$GAUGE_EVAL_GRID_RUN/peakbox` | `start_map.sh` only: the directory holding `peakbox.parquet` |
| `GAUGE_EVAL_PY` | `python` from `PATH` | The interpreter the three `run_*.sh` / `start_map.sh` wrappers exec |

A real run is often spread across more than one directory — the grid run's
outputs are large enough to want their own disk, and the event run's are not.
That is what the per-file variables are for, and the defaults above are a
single-directory convenience rather than the expected arrangement:

```bash
export GAUGE_EVAL_OUT=/path/to/event-run          # inventory, bundles, scores
export GAUGE_EVAL_GRID_DIR=/other/disk/grid-run   # where serve_map looks
export GAUGE_EVAL_BOXES=/other/disk/grid-run/boxes_grid.parquet
export GAUGE_EVAL_SD=/other/disk/grid-run/series_distance.parquet
export GAUGE_EVAL_FDC=/other/disk/grid-run/fdc.parquet
export GAUGE_EVAL_PEAKBOX=/other/disk/peakbox/peakbox.parquet
```

Rather than exporting those by hand every session, put them in a file called
`local.env` beside `run.py`. The three shell wrappers — `start_map.sh`,
`run_pass2.sh` and `run_after_download.sh` — source it if it exists and fall
back to repo-relative defaults if it does not. It is gitignored, which is the
point: this repository is public, so one machine's filesystem layout, and the
username in it, should not be in it.

```bash
# local.env -- the := form means an explicit export still wins
: "${GAUGE_EVAL_EVENT_RUN:=/path/to/event-run}"
: "${GAUGE_EVAL_GRID_RUN:=/other/disk/grid-run}"
: "${GAUGE_EVAL_PEAKBOX_RUN:=/other/disk/peakbox}"
: "${GAUGE_EVAL_DB:=/path/to/river-gauges.duckdb}"
: "${GAUGE_EVAL_PY:=/path/to/env/bin/python}"
```

Nothing warns you when one of these is left at its default and the file is
simply absent: the map drops the layer and says the data is missing, which
reads like a stage that was never run rather than a variable that was never
set. If a layer you expect is empty, check these before re-running anything.

## Running it

```bash
python run.py --help          # every stage, in order
python run.py inventory       # stage 1   ~6 min    find the floods
python run.py extract         # stage 4   HOURS     the only expensive step
python run.py score           # stage 5b  minutes   runs vendor/evax-lib via Node
python run.py gauge-map       # stage 9   ~1 min    one row per gauge
python run.py serve-map       # then open http://localhost:8766
```

[`docs/running.md`](docs/running.md) is the full guide — what each stage costs,
what it writes, and the eight things that are easy to get wrong.

**`run.py` is not the whole pipeline.** Eleven stages sit outside it and
are run directly — `python s5f_series_distance.py` — because each answers one
question rather than feeding the next stage. Eight of them are the analysis
stages the peak-box, Series Distance, retrospective-CRPSS, HydroSOS and
per-gauge reliability layers rest on, so a map built from `run.py` alone will
have those layers empty; the other three, `s4c_model_rp.py`, `s4d_fdc.py` and
`s4e_model_climatology_q.py`, belong to the grid run. The stage
tables in `docs/running.md` list all of them, and each script's module docstring
is the real documentation for what it measures.

The map needs no scored run: with no `scores.ndjson` it draws the gauge layers
alone, so `gauge-map` and `serve-map` are useful before the first fetch.

## Four things to know before quoting a number

**Nothing here scores a forecast outside a flood window.** The fetch plan is
built from the event inventory, so no forecast data exists for any other day —
76,464 chunk-fetches against the 1,679,614 a whole-archive run would need.
Every forecast metric is a flood-event-window metric.

**The median scored gauge has two floods.** 54% have two or more and only 6.9%
reach five, so a single gauge's forecast score is an anecdote. The map's default
layer is therefore a *paired* one — the volume ratio of the forecast minus the
same ratio for that gauge's own retrospective control, differenced per run
before the median — so that whatever is wrong with the reach, the routing or
the rating curve sits in both terms and cancels.

**KGE′ is computed and stored but not mapped.** Every run here covers at most
15 days, which is the forecast horizon and not a record: the median `kgeN` is
exactly 15 and no run reaches 20. A ratio of means over 15 days is well
defined, but a correlation over the same 15 points inside a single flood is
not — 20% of run correlations come out negative — and nor is a ratio of
standard deviations, 4.5% of which exceed 3. Rolling all three into one number
produces a figure that moves for reasons that are not the model. The columns
stay in the parquet so nothing is lost to a display decision.

**No bias correction, global or local.** The app's `src/lib/bias/*` is
deliberately not vendored, so it cannot be imported by accident.

## The documentation

| | |
|---|---|
| [`docs/running.md`](docs/running.md) | how to run it, what it costs, what it writes |
| [`docs/03-gauge-derived-evaluation.md`](docs/03-gauge-derived-evaluation.md) | why it is built this way — the method and every open decision |
| [`docs/04-gauge-derived-results.md`](docs/04-gauge-derived-results.md) | what it found, run by run |
| [`vendor/README.md`](vendor/README.md) | why the metric code is a copy, and how to check it has not drifted |

## A note on the data

**Observed data of any kind stays out of this repository**, in raw or derived
form — the observations are licensed by the agencies that collect them and are
not ours to redistribute. `.gitignore` enforces the file side of that twice:
once by output directory and once by extension.

What that rules out: station ids, coordinates, and any figure attached to a
named station. What it does not rule out: statistics pooled across a run —
medians, counts, percentile tables, the share of gauges past a threshold. Those
are the substance of an evaluation and identify no station.
