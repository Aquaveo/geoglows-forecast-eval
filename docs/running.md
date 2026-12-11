# Gauge-derived forecast evaluation

Scores RFS forecasts against observed discharge, for flood events found in the
gauge record rather than in a reported-event list. Scripts, not app features —
the app stays a single-event tool.

**This file is how to run it.** The other two halves:
[`docs/03-gauge-derived-evaluation.md`](03-gauge-derived-evaluation.md)
is why it is built this way, and
[`docs/04-gauge-derived-results.md`](04-gauge-derived-results.md)
is what it found.

**No bias correction, global or local.** `src/lib/bias/*` is never imported.

## Running it

Needs a Python with **duckdb >= 2.0** — the gauge database is DuckDB storage
version 69 and an older client refuses to open it. Point `GAUGE_EVAL_DB` at
that database; there is no default, and the run says so if it is unset.

```bash
PY=${PY:-python}                        # must have duckdb >= 2.0
export GAUGE_EVAL_DB=/path/to/river-gauges.duckdb

$PY run.py discover         # what runs the archive actually holds
$PY run.py inventory        # stage 1   ~6 min   Gumbel fits + flood events
$PY run.py index            # stage 2   ~1 min   river_id -> forecast index
$PY run.py sim-rp           # stage 2b  ~30 s    the model's own return periods
$PY run.py plan --tiers A   # stage 3   seconds  which (chunk, date) to fetch
$PY run.py extract          # stage 4   HOURS    the only expensive step
$PY run.py climatology      # stage 4b  minutes  seasonal reference for RPSS/CRPSS
$PY run.py retro            # stage 7   ~7 min   the retrospective, as a control
$PY run.py assemble         # stage 5a  minutes  bundles for the scorer
$PY run.py score            # stage 5b  minutes  runs src/lib via Node
$PY run.py rollup           # stage 6   seconds  the tables you read
```

Stage 7 is numbered last but runs before `assemble`, because that is where its
output gets folded in. It depends only on stages 1–2 and `observed.parquet`, so
it can go anywhere before then. Skip it and the scorer simply reports no
retrospective — everything else still works.

`plan` prints the cost before `extract` spends it. Narrow with `--min-rp 10`,
`--ladder ladder4`, `--complete-only`, or `--max-events N` for a smoke test.
(Its printed wall clock assumes 84 MB/s, which is a probe peak — read it as
about 10% optimistic.)

`assemble --summary` picks how 8 sub-daily steps collapse to one day. Default
`median`, matching the app. **Use `max` with care** — the bin maximum is not
comparable across the lead-8 cadence break.

`assemble --leads 1,3,5,7,10` re-scores a **sub-ladder from extracts already on
disk** — no refetch. That is how five ladders were compared from one run; see
"What the ladder costs" in the plan doc. Continuation inits are always kept, as a
real plan would have them. Point `GAUGE_EVAL_OUT` at a fresh directory with the
stage 1–4 outputs hardlinked in, so the real run's bundles are left alone.

`extract` is resumable: a date is recorded only after its file is written, so
re-running skips finished dates. Interrupt it freely.

The checkpoint is tied to the plan it was built for. A date's extract holds only
the reaches *that* plan wanted on that date, so a wider plan — lower `--min-rp`,
tier B, a longer ladder — needs the same dates again for different reaches.
`extract` fingerprints the plan and refuses to resume across a change rather
than silently skipping those dates; `--reset` clears the checkpoint and the
extracts and starts clean.

Outputs land in `.gauge-eval/` at the repo root (gitignored). Override with
`GAUGE_EVAL_OUT` — which is how the RP10+ and full Tier A runs were kept side
by side rather than one overwriting the other.

## What it costs

**Measured, not estimated** — two full runs plus the retrospective:

| run | chunk-fetches | transfer | wall clock | rate |
|---|---|---|---|---|
| Tier A, everything (RP2+) | 76,464 | 1,151 GB | 4.21 h | 76 MB/s |
| Tier A, RP10+ | 14,280 | 215 GB | 0.89 h | 67 MB/s |
| retrospective (stage 7) | 7,815 pairs | 35.3 GB | 0.12 h | 85 MB/s |

The planner over-predicted transfer by 1.4% on both forecast runs, and its
constants have since been retuned to the measured 15.05 MB/chunk and 74 MB/s.
**Plan a long run at ~70–76 MB/s**; 84 MB/s is a short-probe peak that does not
hold over an hour. Not yet run, so still estimates: RP5+ is ~26,600 fetches and
~406 GB.

**Network is the only bottleneck**, saturating at 16 streams — 32 and 48 measured
no faster. CPU decode is ~6 ms per 40 MB chunk and RAM peaks under 1 GB.

Stage 7 is cheap because of how the store is chunked: `daily.zarr` holds `Q` in
chunks of `[31047, 50]`, a whole 85-year series for 50 rivers, so a reach costs
two chunks and brings 1940–2026 with it whether you want that much or not. The
full record is kept rather than clipped, since at that chunking it arrives
either way.

**The transfer never touches disk** — chunks are streamed, decoded in memory and
dropped. What persists, for the full Tier A run:

| | size |
|---|---|
| `extracts/*.npz` (raw 3-hourly, 51 × 120 per reach-init) | 2.6G |
| `retro_daily.npy` (the whole retrospective record) | 1.6G |
| `bundles/` | 969M |
| `climatology.parquet` | 429M |
| `scores.ndjson` | 195M |

About 5.8G per run directory, so two runs side by side cost ~12G. Watch the disk
— the root filesystem on this machine runs at 96% full.

**Keep the extracts.** Re-scoring is then free, where re-fetching is another four
hours. They are the most valuable thing a run produces.

## What a run produces

Sizes and row counts below are the **full Tier A run** (`.gauge-eval-full`,
21,880 events). The RP10+ run in `.gauge-eval` has the same shape, smaller.

### The three layers

| layer | answers | files |
|---|---|---|
| **inventory** | which floods are we looking at, and what counts as flooded | `inventory.parquet`, `gauges.parquet`, `reach_index.parquet`, `sim_return_periods.parquet` |
| **raw record** | what did the model actually say, and what did the river actually do | `extracts/`, `observed.parquet`, `climatology.parquet`, `retro_daily.npy`, `retrospective.parquet` |
| **scores** | how good was it | `scores.ndjson`, `rollup.parquet`, `rollup_by_lead.parquet` |

Only the middle layer is expensive. The top is minutes, the bottom is free once
the middle exists.

### Inventory — what we decided to look at

| file | rows | size | holds |
|---|---|---|---|
| `gauges.parquet` | 58,122 | 4.2 MB | every fittable gauge: `nyears`, `mu`, `sd`, `rp2…rp100`, `tier`. The Gumbel fit itself |
| `inventory.parquet` | 29,742 | 3.9 MB | **one row per flood event** — the spine of everything downstream |
| `reach_index.parquet` | 13,484 | 0.2 MB | `river_id → idx, chunk, column` in the forecast Zarr |
| `sim_return_periods.parquet` | 13,371 | 0.9 MB | the *model's own* RP2…RP100 per reach, from the retrospective |

`inventory.parquet` carries 40 columns and is worth knowing by heart, because
every open decision is a column here rather than a filter applied upstream:

- **the event** — `gid`, `eid`, `start_day`, `end_day`, `peak`, `peak_day`,
  `exceed_days`, `duration_days`, `rp_class`
- **flags, not filters** — `overlong` (>30 d), `onset_clipped` (began before the
  archive; `true_start_day` holds the real onset), `end_clipped` (truncated by
  the end of the gauge record)
- **the fit** — `tier`, `nyears`, `first_yr`, `last_yr`, `mu`, `sd`, `rp2…rp100`
- **the assignment** — `river_id`, `grade`, `distance_m`, `area_error`
- **provenance** — `latitude`, `longitude`, `river_name`, `station_name`,
  `country`, `provider`, `licence`, `shareable`

`eid` is a running index per gauge. **Changing the event set renumbers it**, and
every extract on disk is keyed by `(gid, eid)` — which is why stage 1 flags
clipped events instead of redefining them.

### Raw record — what the model said and what happened

| file | rows / count | size | holds |
|---|---|---|---|
| `fetch_plan.parquet` | 130,701 | 1.1 MB | one row per (reach, init): `chunk`, `date`, `kind`, `lead`. The run's manifest |
| `extracts/*.npz` | 839 files | 2.6 GB | **51 members × 120 steps per reach-init, 3-hourly, raw** |
| `observed.parquet` | 1,053,257 | 5.4 MB | `(gid, eid, day, discharge)` — the gauge, on the event grid |
| `climatology.parquet` | 80,607,468 | 449 MB | the same shape, but every reading in the event's ±15-day season across all years. The reference RPSS and CRPSS need |
| `retro_daily.npy` | 13,371 × 31,738 | 1.6 GB | the whole 1940–2026 retrospective for every reach |
| `retrospective.parquet` | 1,053,257 | 4.4 MB | the retrospective cut to exactly the rows of `observed.parquet` |
| `bundles/batch_*.{bin,json}` | 22 pairs | 969 MB | what Node is handed. Regenerable from the extracts in minutes |

`extracts/` is the valuable thing. It is one 4-hour fetch, and everything after
it is cheap — a re-score is minutes, a different `--summary`, a different
sub-ladder or a new metric costs nothing. **Delete the bundles, keep the
extracts.**

`retrospective.parquet` is row-for-row aligned with `observed.parquet`, which is
what makes the forecast-vs-control comparison paired rather than two averages.

### Scores — `scores.ndjson`, one JSON object per event

21,880 lines, 195 MB. Each record is the whole story of one flood. Shape:

| block | shape | what it is |
|---|---|---|
| *identity* | scalars | `gid`, `eid`, `riverId`, `tier`, `rpClass`, `eventRp`, `startDay`, `endDay`, `durationDays`, `peakOffsetDays`, `overlong`, `completeWindow`, `nyears`, `grade`, `country`, `runsUsed`, `dailySummary` |
| `levels` | 6 (one per RP) | `floodCheck` warning time: `everCrossed`, `peakShare`, `majorityLeadDays`, `majorityShare`, `majorityInit`, `anyForecasts`. **Scored against the model's own simulated RPs** |
| `medianMaxLevel` | 15 (one per lead) | highest RP level the median series reached, and its value |
| `perLead` | 15 | `crps`/`crpsMae`/`crpsSpread`, `rps`, and **both** skill scores with their references — `crpss`+`crpsRef`, `rpss`+`rpsClim` — plus `exceedances` and `rpssSkipped` (why an rpss is null). **Pointwise metrics only** |
| `perRun` | one per init | `kge`, `kgeR`, `kgeBeta`, `kgeGamma`, `nse`, `meanBeta`/`meanR`/`meanKge`/`meanNse`, `peakTimingHours`, `crossingHours`, `crossedObs`/`crossedFcst`, and a `retro*` twin of each KGE term. **Shaped metrics only** |
| `csi` | per category | `csi`, `pod`, `far`, each a 15-element array by lead. **Scored against the gauge's observed fit** |
| `retro` | object | event-level control: `kge`, `r`, `beta`, `gamma`, `nse`, `n`, `peak`, `obsPeak`, `crossingHours` |
| `peakTimingCoverage` | object | what was excluded and why: `censoredMembers`, `noPeakMembers`, `runsAfterPeak`, `runsNotCoveringPeak`, `emptyRuns`, `unusableRuns` |
| *reference sizes* | scalars | `climN`, `crpssRefN`, `rpssRefN` — null skill scores are usually a thin reference, and this says so |

Three rules for reading it:

1. **`perLead` and `perRun` are not interchangeable.** A lead bucket holds one
   point per run, from different calendar dates. CRPS/RPS/CSI belong there;
   KGE, peak timing and crossing do not and live in `perRun`.
2. **`levels` uses simulated thresholds, `csi` uses observed ones.** The first
   asks whether the model raised its own alarm; the second asks what happened.
   Mixing them inverts the question.
3. **Every forecast number in `perRun` has a `retro*` twin** on the same days
   against the same observations. Quote them together or not at all.

### Roll-ups — the tables you actually read

| file | rows | grouped by | carries |
|---|---|---|---|
| `rollup.parquet` | 11,238 | tier × rp_class × event_rp × duration × country × grade × level | `events`, `mean_peak_share`, `median_majority_lead_days`, `events_crossed`, `majority_forecasts` |
| `rollup_by_lead.parquet` | 450 | tier × rp_class × duration × lead | `median_crps`, `median_rpss`, `median_kge`, `median_kge_beta`, **`median_retro_beta`**, **`median_retro_kge`**, `median_nse`, `median_peak_timing_h`, `median_crossing_h`, `pod_proxy` |

The roll-ups are cut by the open decisions on purpose — grade, country, duration
and rarity are all group keys — so a question like "does assignment quality
matter?" is a `group by`, not a re-run. `rollup_by_lead` cannot show a forecast
number without its control beside it.

**Two things in these outputs are ladder artefacts, not model behaviour.** A
median warning time is the rung the crossing landed on — re-scoring without a
rung at 3 moves it from 3.0 d to 1.0 d on identical data. And a per-lead CRPS
curve is a comb: a lead-L bucket holds the event's start day only when L is a
rung, so rung leads score ~1.44× worse than their neighbours at six rungs, 4.44×
at two. Both vanish only at `--ladder full`. Everything in `perRun` is
unaffected.

### What is precious and what is not

| | regenerate it by | costs |
|---|---|---|
| `extracts/` | re-fetching | **4 hours** — keep it |
| `retro_daily.npy` | `run.py retro` | 7 min |
| `climatology.parquet` | `run.py climatology` | minutes, needs the gauge DB |
| `bundles/` | `run.py assemble` | minutes — delete freely |
| `scores.ndjson` | `run.py score` | minutes |
| roll-ups | `run.py rollup` | seconds |

Everything except `extracts/` and the gauge database is reproducible in under
ten minutes. Scoring runs are also cheap to keep: a sub-ladder re-score is
~190 MB of `scores.ndjson` and nothing else.

## The map

One row per **gauge**, drawn on a world map, with the forecast as one family of
layers among several. Same shape as the retrospective evaluation in
`geoglows-historical-eval` -- a stage that computes, a parquet that is the
auditable artifact, a stdlib server, one HTML page -- but scored on forecasts
and spined on the whole gauge network rather than on the reaches that flooded.

```bash
PY=${PY:-python}                                              # duckdb >= 2.0
GAUGE_EVAL_OUT=.gauge-eval-full $PY run.py gauge-map    # stage 9, ~1 min
GAUGE_EVAL_OUT=.gauge-eval-full $PY run.py serve-map    # then :8766
```

`gauge-map` does not need a scored run. With no `scores.ndjson` it writes the
gauge layers alone, so the map is useful before the first forecast is fetched.

### Why every gauge is on it, not just the scored ones

94,409 gauges have coordinates. 10,611 of them carry a forecast number. Drawing
only those would answer "how good is the forecast" while hiding the question a
reader asks first -- *what is here, and what could ever be measured* -- and
would leave no room for a later metric that does not depend on flood events.

So the spine is every gauge, and the forecast is one layer group:

| group | layers | covers |
|---|---|---|
| **Gauge** | what it measures · rights · completeness · record length · recency · reaches the archive · assignment · match grade · annual maxima · floods on record | all 94,409 |
| **Forecast** | KGE′ against its own control · volume bias · correlation · raw forecast and raw control · CRPSS and RPSS by lead day · warning rate and warning time by return period · POD/FAR/CSI · coverage | 10,611 |

A gauge with no value under the current layer draws as a hollow ring, never as
a colour and never hidden -- "nothing to say here" and "the model did badly
here" are different answers.

### What the layers found

Measured while building them, and three are worth knowing before you look:

**Temporal resolution is not a layer, because there is nothing to colour.**
Over all 863M readings, 90,152 of 90,165 gauges hold one reading a day or
coarser; ten are twice-daily and three are 4-6x daily. What varies instead is
**completeness** -- the share of days in a gauge's own span that carry a
reading -- and a readings-per-day proxy mislabels a gappy daily record as
sub-daily. The layer is completeness for that reason.

**Most gauges cannot verify a forecast, and recency is why.** 33,514 gauges
last reported more than twenty years ago. Only 38,105 reach into the archive
window at all, which is the ceiling on what could ever be scored -- so the
10,611 that carry a number are a quarter of the reachable network, not a
fourteenth of it.

**Rights are not uniform and not incidental.** 5,396 gauges come from providers
that forbid redistribution and another 5,245 allow derived products only. The
layer folds the provider's licence text to three states; the rail shows the text
verbatim, because the fold is ours and the text is the authority.

### The one thing to keep in mind about every forecast layer

**The median scored gauge has two floods.** 54% have two or more, 26% three or
more, and only 6.9% reach five. A per-gauge forecast score is an anecdote almost
everywhere, which is why:

* the default layer is **KGE′ minus the gauge's own retrospective control**,
  differenced per run before the median. Whatever is wrong with the reach, the
  routing or the rating curve sits in both terms and cancels -- measured, its
  spread across gauges is **1.93 against 6.13** for the raw forecast KGE′, so it
  is 3.2x better determined;
* every raw layer is labelled as mostly a map of the gauge rather than of the
  forecast;
* the rail states the event count before it states a score;
* the summary tab reports the median per group with the sample it rests on
  beside it.

Two artefacts of the run, not of the model, are marked where they appear: the
per-lead curve is a comb on a ladder run (points on rungs rest on more runs than
points between them, and the rail's sparkline draws rungs larger), and the
warning-time layer lands on whichever rung the crossing fell on.

### The files

| file | role |
|---|---|
| `s9_gauge_map.py` | stage 9 -- collapses `scores.ndjson` to one row per gauge and left-joins it onto the whole gauge network |
| `serve_map.py` | the server: `/api/gauges` (columnar, gzipped, ~4.3 MB) and `/api/gauge?gid=` |
| `webapp/gauge_map.html` | the page -- map, layer picker, per-gauge rail, summary tab |
| `<out>/gauge_map.parquet` | **the auditable artifact** -- 86 columns, one row per gauge |
| `<out>/gauge_map.json` | the run's ladder, RP levels, archive window and gauge count |
| `<out>/basemap_world.json` | Natural Earth 110m outlines, built once from cartopy's cache |

Station names, licence text and the rest of the prose are deliberately **not**
in the opening payload -- 94,409 of them is most of its weight. The page fetches
them per gauge when one is clicked.


## How the stages fit together

Python does everything I/O-bound; Node does the scoring so the app's metric
code is **reused rather than reimplemented**. `score.ts` imports `src/lib`
directly and is bundled by `rolldown` (already a dependency via vite) because
Node's own type stripping cannot resolve src/lib's extensionless imports.

**The event chain** — what `run.py` walks, in order.

| file | stage | writes |
|---|---|---|
| `config.py` | — | nothing; all paths, constants and tunables |
| `forecast.py` | — | archive discovery, chunk fetch/decode, slot mask |
| `s1_inventory.py` | 1 | `inventory.parquet`, `gauges.parquet` |
| `s2_index.py` | 2 | `reach_index.parquet`, `rivid.npy` |
| `s2b_sim_rp.py` | 2b | `sim_return_periods.parquet` |
| `s3_plan.py` | 3 | `fetch_plan.parquet` |
| `s4_extract.py` | 4 | `extracts/*.npz`, `observed.parquet`, `fetched.txt`, `climatology.parquet` |
| `s5_assemble.py` | 5a | `bundles/batch_*.{bin,json}` |
| `score.ts` + `s5_score.py` | 5b | `scores.ndjson` |
| `s6_rollup.py` | 6 | `rollup.parquet`, `rollup_by_lead.parquet` |
| `s7_retro.py` | 7 | `retro_daily.npy`, `retro_reaches.parquet`, `retro_time.npy`, `retrospective.parquet` |
| `s8_report.py` | 8 | nothing; reads `scores.ndjson` back in plain language |
| `s9_gauge_map.py` | 9 | `gauge_map.parquet`, the one row per gauge the map reads |

**The grid run** — every eligible gauge, every init date, rather than flood
windows. It branches after stage 2 and has its own fetch plan.

| file | stage | writes |
|---|---|---|
| `s3b_plan_all.py` | 3b | `fetch_plan.parquet` — **the same path stage 3 writes**, so planning a grid run overwrites the event plan |
| `s4b_grid_inputs.py` | 4b | `gauges_grid.parquet`, `observed_grid.parquet`, `climatology_q.parquet` |
| `s4c_model_rp.py` | 4c | `gauges_grid_model.parquet` — the MODEL's own return levels, the second reference distribution |
| `s4d_fdc.py` | 4d | `fdc.parquet`, so panels can be drawn in percentiles not m³/s |
| `s4e_model_climatology_q.py` | 4e | `model_climatology_q.parquet` — day-of-year percentile bands for the MODEL, the counterpart to stage 5c's gauge-side `climatology_q.parquet` |
| `s5c_score_grid.py` | 5c | `scores_grid.parquet`, `reliability_grid.parquet`, `boxes_grid.parquet` |

**The analysis stages.** Each answers one question the chain above cannot, and
each writes a parquet a map layer or an overview card reads.

| file | stage | writes |
|---|---|---|
| `s5d_peakbox.py` | 5d | `peakbox.parquet` — Zappa peak-box, each member's crest as a point in (time, magnitude) |
| `s5d_rel_by_gauge.py` | 5d | `reliability_gauge.parquet` — reliability kept per gauge, not summed over them |
| `s5e_crpss_retro.py` | 5e | `crpss_retro.parquet` — CRPS against the model's own retrospective, every day |
| `s5f_series_distance.py` | 5f | `series_distance.parquet` — Ehret & Zehe, per member, the duration axis |
| `s5g_crpss_retro_events.py` | 5g | `crpss_retro_events.parquet` — the same reference, flood windows |
| `s5h_rps_timing_tolerance.py` | 5h | `rps_timing_tolerance.parquet` — what RPS's strict date pairing costs |
| `s5i_hydrosos_rps.py` | 5i | `hydrosos_rps.parquet`, `hydrosos_joint.parquet`, `hydrosos_discrimination.parquet` |
| `s5j_resolution_split.py` | 5j | `resolution_split.parquet`, `resolution_split_gauge.parquet` — how much of the Brier resolution is the site rather than the forecast. Nothing reads these yet |
| `s7b_retro_extend.py` | 7b | `retro_extra_reaches.parquet` — the retrospective for reaches stage 7 never fetched |

**Twelve of the stages above are not in `run.py`:** every analysis stage, plus
`s4c_model_rp.py`, `s4d_fdc.py` and `s4e_model_climatology_q.py` from the grid
run. They are run directly —
`python s5f_series_distance.py` — and each one's module docstring is the real
documentation for it: why it exists, what it is measuring and what it refuses
to measure. Read that before reading the parquet.

## Eight things that are easy to get wrong

**The ensemble is not in the first 120 slots.** `Qout` has 280 time slots: the
union of an hourly axis (0→240 h, which only the hi-res run fills) and a
3-hourly one. The 51 ensemble members occupy every third slot of the hourly
region plus the whole 3-hourly tail, and NaN elsewhere. `Qout[:51, :120, col]`
returns a NaN comb, not a series. Use `config.ENS_SLOTS`. Verified byte-for-byte
against the npm client.

**Zarr chunks are padded; truncate to `shape`.** `rivid` is 32 chunks of 213,716
= 6,838,912 values against a declared shape of 6,838,900, so the last chunk ends
in 12 zeros. Concatenate without truncating and the map gains twelve ids that
collide on zero — silent until something looks up river 0. Worse in the
retrospective, where the second time chunk is 30,356 padding slots against 691
real days. `fetch_rivid` asserts uniqueness afterwards so the failure is loud.

**Lead 15 never reaches the event.** A 00Z run spans 357 h = 14 d 21 h, so a run
initialised 15 days before an event ends at 21:00 the day *before* it.
`MAX_LEAD_DAYS` is 14 for that reason, and the ladder tops out at 14.

**A lead bucket is not a hydrograph.** `reorganizeByLead` puts one point per
run in each bucket, so a 6-init ladder gives every lead a 6-point series from 6
different calendar dates. CRPS, RPS and CSI are pointwise and that is exactly
the right sample for them; KGE, peak timing and threshold crossing are not, and
live in `perRun` instead — one entry per init over that run's own consecutive
days. Feeding buckets to the shaped metrics left `rpss` null 100% of the time
and `peakTimingHours` null 49.5%, which reads as missing data rather than a
wrong input. Read hydrograph metrics from `perRun`, never `perLead`.

**A skill score needs a reference.** RPSS and CRPSS are null unless a
climatology is passed. `run.py climatology` builds one per event from the
gauge's own record, restricted to the event's season — every reading whose
day-of-year falls within ±15 days of any day the event covers, pooled across all
years. Typically ~64 calendar slots × the record length, about 2,600 values. It
is the same filter `seasonalClimatology` applies, so filtering early is exact
rather than approximate, and it keeps 80.6 M rows out of the bundles.

**A checkpoint belongs to one plan.** Resuming a wider plan on an older
checkpoint skips dates that are marked done but whose extracts cover only the
narrower selection — a silent hole, not an error. The fingerprint guard exists
because the failure is invisible in the output.

**A gauge miss is not automatically a forecast miss.** The model can be wrong
about a river with perfect rainfall — wrong routing, wrong parameters, the wrong
reach assigned to the gauge. Stage 7 fetches the retrospective, the same model
driven by reanalysis instead of a weather forecast, and the scorer puts a
`retro*` twin beside every per-run metric, computed on that run's own days
against the same observations. Subtracting the two is the only way to say which
half of a miss belongs to forecasting. Measured: 73% of the low centre is
already there without a weather forecast.

**Two threshold sets, not interchangeable.** `floodCheck` scores against the
model's *simulated* return periods, so a reach that runs low is judged on
whether it raised its own alarm. The contingency, CSI and crossing metrics score
against the *observed* fit, because they ask what happened. Both travel with
every event; mixing them silently inverts the question.

## Open decisions

Carried as columns rather than baked in, so they filter at analysis time. The
plan doc has the full list and the reasoning:

- **Event definition.** RP2+ is 29,742 events and noisy; every step up raises
  the US share. The 3-day merge gap is a guess. Results differ by population —
  always say which set a number came from.
- **Assignment grade.** `grade`, `distance_m` and `area_error` travel with every
  event; no floor is applied, and the evidence argues against one — KGE beta
  *inverts* against grade for both the forecast and the retrospective.
- **Licensing.** 1,573 assigned active gauges are shareable "No", and the
  retrospective store is **CC-BY-NC-SA 4.0** — non-commercial. Stage 7 widened
  that dependency from its return periods to its daily series.
- **Tier B** (2–19 annual maxima) is built but off by default: `--tiers A,B`.
  Measured marginal cost is +27% of fetches, so it is a cheap add-on.
