# Gauge-derived forecast evaluation — method

How the batch pass works, and why each choice was made. It scores RFS forecasts
against observed discharge, for flood events found in the gauge record rather
than in a reported-event list. Scripts, not app features. The curated flood list
(`flood-events-2021-2026.csv`) is a separate, later pass against the same
machinery.

**What it found is in [04-gauge-derived-results.md](./04-gauge-derived-results.md).**
This half is the durable one: it changes when the pipeline changes, not when a
run finishes.

Every number here was measured, not estimated.

## How to read this document

| if you want | read |
|---|---|
| to run it | [`docs/running.md`](../docs/running.md), not this |
| the shape of the pipeline | "The workflow, end to end", just below |
| why a choice was made | the Stage sections — the durable part |
| what a run produces | the README's "What a run produces" |
| what we found | [04-gauge-derived-results.md](./04-gauge-derived-results.md) |
| what is still undecided | "Decisions — settled and still open", at the end |

The Stage sections are the reasoning, in pipeline order. Where a stage carries a
decision that is still open, it is a **column in the output** rather than a
filter applied here, so it can be settled at analysis time without a re-run.

## The scripts

Written and runnable: the scripts at the repository root, driven by
`run.py <stage>`. See that directory's README for the commands and costs.

Python owns every I/O-bound stage; **the scoring runs in Node against `src/lib`
so the app's metric code is reused rather than reimplemented.** `score.ts`
imports exactly these, and nothing else from the app:

`floodCheck` + `medianByLead`, `reorganizeByLead`, `computeCrpsByLead`,
`rpsByLead` + `orderedThresholds`, `kge`, `csiByLead`,
`determineEventReturnPeriod`, `categoricalReference` + `continuousReference`,
`computePeakTimingByRun`, `computeThresholdCrossing`.

It is bundled by `rolldown` (already a dependency via vite 8, ~50 ms) because
Node's own type stripping cannot resolve src/lib's extensionless imports. That
settled decision 5 — see the decisions section — without the cross-check burden a
port would have carried.

**No bias correction anywhere.** `src/lib/bias/*` is never imported. It is
reachable only from `MetricsTab.tsx`, so leaving it out costs nothing except
`metrics/variantComparison.ts`, whose whole purpose is raw-vs-corrected.

Stage 1 reproduces the prototype exactly: 29,742 events on 14,089 gauges,
22,652 of them Tier A. Stage 3 on Tier A / ladder-6 plans 76,464 chunk-fetches
and 1,168 GB; the run came in at 1,151.4 GB in 4.21 h.

## The workflow, end to end

Ten stages. Each writes files the next reads, so any one can be re-run on its own.
`retro` is the exception: it depends only on stages 1–2 and `observed.parquet`,
and can run any time before `assemble`.

| stage | command | what it decides or produces | cost |
|---|---|---|---|
| — | `discover` | the archive window, **measured from the bucket** rather than assumed | seconds |
| 1 | `inventory` | Gumbel fits per gauge; flood events as gap-tolerant islands; tier A/B tag | ~6 min |
| 2 | `index` | `river_id` → forecast column, cached once from `rivid` | ~1 min |
| 2b | `sim-rp` | the **model's own** return periods, from the retrospective store | ~30 s |
| 3 | `plan` | deduplicated `(chunk, date)` fetch set; prints the cost before spending it | seconds |
| 4 | `extract` | streams chunks, keeps 51 × 120 per reach-init; **the whole cost of the run** | hours |
| 4b | `climatology` | each gauge's own record, season-filtered — the reference RPSS/CRPSS need | minutes |
| 5a | `assemble` | per-event bundles: runs aggregated to daily, observations, climatology, retrospective | minutes |
| 5b | `score` | runs `score.ts` on the bundles via Node → `scores.ndjson` | minutes |
| 6 | `rollup` | the aggregate tables you read | seconds |
| 7 | `retro` | the retrospective daily record, as the model-vs-forecast control | ~7 min |

Five choices are made inside those stages rather than at analysis time, and they
are the ones worth knowing about:

1. **Thresholds are fitted twice.** Observed return periods from the gauge record
   (stage 1) and simulated ones from the retrospective (stage 2b). They are not
   interchangeable — `floodCheck` judges against the model's own, so a low-running
   reach is asked whether it raised *its* alarm; CSI, contingency and crossing
   judge against the gauge's, because they ask what happened.
2. **Forecasts are aggregated down to daily**, never observations up. Upsampling a
   daily gauge record to 3-hourly would invent 7 points per real measurement.
   The summary is the app's default, median, and `--summary` can change it.
3. **Which inits to fetch** is the lead ladder — 1, 3, 5, 7, 10 and 14 days before
   onset. It quantises every lead figure in the results.
4. **Pointwise metrics stay on lead buckets; shaped metrics go per run.** CRPS, RPS
   and CSI score one forecast-observation pair at a lead; KGE, peak timing and
   crossing need consecutive days. Getting this wrong is what the 2026-11-25 fix
   was about.
5. **Nothing is bias-corrected, and nothing is silently excluded.** Coverage
   counters travel with every event.

## Why gauge-derived first

The curated list cannot supply what the metrics need. It has no discharge data, and
135 of its 246 forecast-era events are located only to a country centroid, so most
of them cannot even be tied to a river reach. The gauge database supplies both
missing pieces at once:

- `locations.final_river_id` — the gauge→RFS reach assignment, already done, with
  `grade`, `distance_m` and `area_error` to filter on.
- `measurements.discharge` — a daily observed series, which is both the event
  detector and the `observed: TimeSeries` that 11 of 14 metric entry points want.

## Inputs

**Forecast archive** — `geoglows-v2-forecasts`, `{YYYYMMDD}00.zarr`.
878 consecutive daily runs, 2024-07-01 → 2026-11-25, no gaps (and still growing —
`discover` re-measures it). Each run:
`Qout[52 ensemble, 280 time, 6,838,900 rivers]`.

The 280-slot time axis is the **union of two cadences**, and only one of them belongs
to the ensemble. Decoded from the raw store on 2024-07-01, 2025-03-03, 2025-06-15 and
2026-11-24 — identical on all four:

| | slots | cadence | span |
|---|---|---|---|
| the 280-slot axis itself | 280 | hourly 0→240 h, then 3-hourly | 0 → 357 h |
| member 52 (hi-res, **excluded**) | 0–239 | hourly | 0 → 239 h |
| members 1–51 (the ensemble) | every 3rd slot of 0–240, then 241–279 | **3-hourly throughout** | 0 → 357 h |

So the ensemble carries **120 values, uniformly 3-hourly, 0 → 357 h (14.875 days)**,
all 51 members at every one.

> **Extraction trap.** Those 120 values are *not* the first 120 slots. In the hourly
> region the ensemble lands only on every third slot and the rest is NaN, so
> `Qout[:51, :120, col]` returns a NaN comb, not a series — a mistake that costs a
> whole run. The mask is `np.r_[np.arange(0,241,3), np.arange(241,280)]` (81 + 39 =
> 120), and it is identical for every member, every river and every date measured, so
> build it once. Verified byte-for-byte against the npm client on reach 120389129 /
> 2025-03-03. The client applies this mask for you; a script reading chunks directly
> must do it itself.

**Output cadence and forcing cadence are not the same thing.** The ECMWF forcing
steps out to 6-hourly beyond lead ~144 h, so information past day six is coarser than
the 3-hourly timestamps suggest. It shows up as *smoothness*, not as coarser steps:
the midpoint residual halves across the boundary (0.39% before 144 h, 0.18% after),
with no duplicated values and no sign of interpolation. Every step is a real routed
value; later ones just carry less independent information.

Changes nothing here — observations are daily, so forecasts are aggregated to daily
regardless. It would matter only for sub-daily peak timing, which the daily gauge
record rules out anyway.

**Gauges** — the rebuilt gauge DuckDB, named by `$GAUGE_EVAL_DB`
(5.9 GB, 863 M measurements; the build used here was rebuilt through
2026-10-23). Open it `read_only=True` with duckdb >= 2.0 — storage version 69
is too new for older clients.

Recency is the real filter. Of 59,152 assigned gauges with discharge, **35,431 have
no data at all inside the forecast window**. What survives:

| in-window coverage (845 days available) | gauges |
|---|---|
| near-complete (800+ days) | 14,179 |
| 600–799 | 2,645 |
| 400–599 | 3,897 |
| 100–399 | 2,510 |
| 1–99 | 490 |

Discharge is **daily** (modal gap 24.0 h). This caps peak-timing resolution at 24
hours for every event, which is a property of the dataset, not of one upload.

## Stage 1 — Event inventory

Thresholds come from the same Gumbel-I fit the app uses — annual maxima, population
stdev, `Q(rp) = -ln(-ln(1-1/rp))·σ·0.7797 + μ - 0.45σ` — so a "5-year event" means
here exactly what it means in the app, except fitted to **observations** rather than
to the model's own retrospective.

Two requirements, kept separate — this is the correction that drove the rebuild:

1. **Fit**: enough annual maxima to build return periods. The data behind the fit
   may come from any era; most of these records start decades before the forecast
   archive and that is fine.
2. **Scoring**: observations present *during the event being scored*. This is a
   per-event test, not a property of the gauge.

Conflating the two (the prototype's "≥600 of the last 845 days") deleted gauges with
excellent century-long records that merely report sparsely today, and deleted whole
countries with them.

Under the separated rule — `river_status='assigned'`, ≥2 annual maxima from the full
record, no recency requirement on the fit data:

| | gauges |
|---|---|
| fittable record (any era) | **58,122** |
| of which 30+ annual maxima | 26,156 |
| 20–29 | 7,383 |
| 10–19 | 10,724 |
| fittable **and** reporting at all in the forecast window | **23,584** |

Events are gap-tolerant islands — exceedance days more than 3 days apart start a new
event, which absorbs both a real mid-event dip and a missing reading:

| highest level crossed | events | with a complete observed window |
|---|---|---|
| RP2–RP5 | 20,303 | 19,442 |
| RP5–RP10 | 4,897 | 4,567 |
| RP10–RP25 | 2,853 | 2,650 |
| RP25+ | 1,689 | 1,589 |
| **total** | **29,742** on 14,089 gauges | **28,248 (95%)** |

Against the prototype that is +25% events, +38% gauges, and RP10+ rises from 3,184 to
4,542. "Complete observed window" means a reading on every day of the event window
plus two days either side — the per-event test, carried as a column so it filters at
analysis time rather than deleting gauges up front.

The minimum-maxima floor is currently ≥2, matching the app's
`returnPeriodsFromSeries`, and carried as a column (`nyears`, `first_yr`, `last_yr`)
so a stricter floor can be applied per analysis and stated with the results.

### How many years a Gumbel fit actually needs

> **Takeaway: RP2 is reliable at any record length; everything above it needs
> ~20 years.** Short records under-estimate σ, which manufactures spurious
> high-RP events. The tables below are the evidence.

Measured on the 14,841 gauges with ≥50 annual maxima: take contiguous N-year windows
(up to 10 per gauge, evenly spaced), fit Gumbel-I on each, and compare with that
gauge's own full-record fit. Median ratio to the full-record estimate, with the
10th–90th percentile band:

| N years | RP2 | RP10 | RP100 |
|---|---|---|---|
| 5 | 0.99 [0.64, 1.43] | 0.86 [0.47, 1.29] | 0.80 [0.40, 1.28] |
| 10 | 1.00 [0.73, 1.32] | 0.93 [0.60, 1.26] | 0.90 [0.54, 1.26] |
| 20 | 1.01 [0.81, 1.23] | 0.97 [0.71, 1.20] | 0.96 [0.67, 1.21] |
| 40 | 1.01 [0.90, 1.13] | 1.00 [0.84, 1.11] | 1.00 [0.81, 1.11] |

Median absolute deviation from the full-record fit — the scatter, where the table
above is the bias:

| N years | RP2 | RP10 | RP100 |
|---|---|---|---|
| 5 | 18% | 23% | 28% |
| 10 | 13% | 16% | 19% |
| 20 | 9% | 11% | 13% |
| 40 | 5% | 6% | 6% |

(15- and 30-year rows omitted; they interpolate cleanly.)

Two things follow.

**RP2 is cheap; the high quantiles are not.** The 2-year level is essentially
unbiased at any record length — it sits near the mean of the maxima, which converges
fast. Everything above it depends on σ, which a short record systematically
under-estimates because it rarely contains a big flood.

**That bias has a direction that matters here.** A thresholds-too-low gauge reports a
given peak as a *higher* return period than it really is, so short records
manufacture spurious RP25s. At 5 years the RP100 level comes out at 0.80 of its
full-record value. Any concentration of high-RP events in short-record gauges should
be treated as an artefact until checked — `nyears` is on every event row, so it is
checkable.

The floor is cheap to raise, because most of these gauges are long: of the 23,584
that are fittable and reporting, 13,931 have 40+ maxima and only 769 have fewer
than 5.

| floor | gauges kept | events kept |
|---|---|---|
| ≥2 (current) | 23,584 | 29,742 |
| ≥5 | 22,815 | 28,207 |
| ≥10 | 21,585 | 26,148 |
| ≥15 | 20,390 | 24,487 |
| ≥20 | 19,004 | 22,652 |
| ≥30 | 16,454 | 19,144 |

A 20-year floor costs 24% of the events and removes most of the fitting noise.

These are convergence errors against each gauge's own long-record fit, not accuracy
against reality: a 40-year fit scoring 1.00 means it agrees with the 50+-year fit,
not that it is right. Non-stationarity is inside the contiguous-window design rather
than controlled for, which is deliberate — a 10-year record in hand really is a
particular decade, not a random sample.

### What the 20-year floor costs

> **Takeaway: a 20-year floor is affordable but wipes out Thailand and Pakistan
> entirely**, so the inventory tags two tiers instead of deleting anyone.

**Decided: ≥20 annual maxima.** 29,742 events → 22,652; 40 countries → 36. Most of
the loss is spread thinly, but two countries are wiped out completely:

| country | ≥2 | ≥10 | ≥20 | ≥20 and RP10+ |
|---|---|---|---|---|
| USA | 9,530 | 8,423 | 7,183 | 1,117 |
| FRA | 4,974 | 4,215 | 3,355 | 512 |
| GBR | 3,267 | 3,255 | 3,171 | 425 |
| AUS | 2,925 | 2,769 | 2,390 | 351 |
| BRA | 1,233 | 1,184 | 1,050 | 118 |
| CZE | 422 | 403 | 372 | 186 |
| **THA** | **582** | **0** | **0** | **0** |
| NLD | 191 | 12 | 9 | 0 |
| ITA | 198 | 131 | 33 | 1 |
| **PAK** | **41** | **0** | **0** | **0** |

Thailand and Pakistan have no gauge with even 10 annual maxima, so both vanish at any
defensible floor. They are also two of the few non-Western countries in the set,
which is the coverage this study is already weakest on.

The floor is therefore **not** what deletes them. A gauge with 8 years can still
**detect** a high-flow event; what it cannot do is **label the severity**. Decided:
the inventory keeps every fittable gauge and tags it into two tiers.

- **Tier A — ≥20 annual maxima.** 19,004 gauges, 22,652 events, 36 countries.
  Gumbel-I thresholds, RP classes, every RP-labelled result. This is the headline.
- **Tier B — 2–19 annual maxima.** 4,580 gauges, 7,090 events, including all of
  Thailand and Pakistan. Events detected on a **percentile of the gauge's own daily
  record**, never called a return period.

Tier B's percentile is chosen to match Tier A's *event rate*, not a round number. An
RP2 annual-maximum threshold is crossed about once every two years, so for daily data
the comparable quantile is `1 - 0.5/365.25` ≈ **p99.86**. A plain p99 would be crossed
~3.7 days a year — roughly seven times as often — and pooling that with Tier A would
quietly load the sample with smaller events. Report the two tiers separately
regardless; the matched rate is what makes a comparison between them meaningful, not
a licence to merge them.

Rules for Tier B, so the tag means something:

- **It is opt-in, and off by default.** Tier B is 7,090 events on 4,580 gauges — a
  quarter of the inventory — and most runs will not want to pay for it. Every script
  takes the tier as a parameter; nothing downstream may assume Tier B was fetched, and
  no headline result may depend on it. Inventory generation always tags both tiers,
  because tagging is free; fetching and scoring are what cost.
- Its marginal cost is a **chunk-overlap question, not an event-count one.** Tier B
  gauges sitting in chunks Tier A already pays for are nearly free; ones in fresh
  chunks cost a full 16.5 MB per date each. **Now measured** in the Stage 3 table:
  A+B ladder-6 is 96,678 fetches against Tier A's 76,152, so Tier B adds **27%** —
  a cheap add-on, not a second run. It stays off by default anyway, because nothing
  headline may rest on it.
- It never appears in an RP-stratified table, and never contributes to a result
  labelled by return period.
- Its own results always carry `nyears`, so a reader can see what the threshold rests
  on.
- A Tier B gauge whose record later grows past 20 maxima moves to Tier A on the next
  inventory rebuild. Nothing else about it changes.

`nyears` is already on every event row, so this is a reporting split, not a second
inventory build.

Note that gauge data ends **2026-10-23** while forecasts run to the present, so the
last month of the archive has no observations to score against.

Output shape: one row per event with reach, gauge, station, lat/lon, grade, provider,
licence, record length (`nyears`, `first_yr`, `last_yr`), start/end date, exceedance
days, observed days in window, peak and RP class.

*Superseded:* this section once ended "nothing of this is durable yet", which was
true while stage 1 was a scratchpad query. It is now a script. `s1_inventory.py`
writes `inventory.parquet` (one row per event) and `gauges.parquet` (one row per
fitted gauge) into the output directory, and every figure above is reproducible by
re-running the stage.

## Stage 2 — Reach→index map

`rivid` is byte-identical across every forecast date (same ETag on 2024-07-01,
2025-06-01 and 2026-11-24), so the river_id→index map is fixed. Build it once,
cache it, and pass `idx` thereafter. The app currently re-downloads this 18 MB array
on **every** fetch to find one integer, which is over half of its traffic.

**Verified end-to-end**, not assumed. Fetching reach 620812056 for 2026-11-24 by
`idx: 5197452` and by `riverId` returned byte-for-byte identical discharge for all
51 members × 120 steps, and the `idx` call was **1.63× faster** (805 ms vs 1,310 ms).
Reading the package source confirms why: its index helper returns `idx` untouched
when supplied and only falls through to the `indexOf` scan when it is absent.

**One trap.** The `rivid` array has 32 chunks of 213,716 = 6,838,912 elements, but the
declared shape is 6,838,900 — the final chunk is **padded with 12 zeros**. Truncate to
the declared shape before building the map. After truncation the ids are exactly
unique (6,838,900 of 6,838,900), so the mapping is one-to-one; without it the array
carries twelve spurious zeros. Round-trip every lookup as a self-check:
`rivid[idx] === river_id`.

The rebuilt inventory's event gauges resolve to 13,484 distinct reaches, of which
**13,371 map into the forecast grid**; 113 (0.84%) do not. The prototype's residue was
99 of 9,885, the same rate. These are now identified — see below.

The whole map is verified end to end by the feasibility probe: reach 120389129 at
`idx` 193866 extracted from raw chunk 282, column 414, matched the npm client
**byte-for-byte** on all 51 members × 120 steps.

## Stage 3 — Chunk-first fetch planning

`Qout` chunks are `[52, 280, 686]`, so one river costs one whole chunk — and brings
685 neighbours with it. Because `rivid` is ordered by VPU and topological order, and
gauge networks are spatially clustered, the event reaches are far more concentrated
than their count suggests.

**Measured against the rebuilt inventory** (2026-11-25, not prototype figures):

- 29,742 events, all with a reach assignment; **28,942** have the full 15-day lead-up
  inside the archive window
- 13,255 distinct reaches, of which **13,145 map into the forecast grid** (110 do not
  — see below)
- those reaches fall in only **1,893 distinct chunks**: mean 6.94 per chunk, median 3,
  max 69, and 516 chunks holding a single reach

> *Superseded by the shipped stage 2.* These three figures came from the costing
> pass. Running `index` against the final inventory gives **13,484 distinct reaches,
> 13,371 of which map** and **113 unmapped** — the numbers used everywhere below and
> in the run sections. The difference is the costing pass counting reaches over a
> slightly narrower event set. The conclusion is unchanged: ~0.8% unmapped, and the
> chunk concentration that makes the whole plan affordable is real.

**Chunk size is not the catalogue average.** Sampling 120 of the 1,893 chunks we
actually need: mean **15.27 MB** compressed, median 15.50, range 9.8–16.9 (40.0 MB
uncompressed, blosc/zstd level 3). Chunks elsewhere in the grid average ~10.7 MB.
Gauged reaches sit on larger, more variable rivers, which compress worse — so costing
a run off a global mean chunk size understates it by about 40%.

Fetch work is planned as a deduplicated set of `(chunk, date)` pairs, not as per-event
downloads. Measured cost, at 15.27 MB/chunk and the 84 MB/s measured below. Both
constants were **retuned on 2026-11-28** from the two completed runs, so the table
below is the costing-era version and its wall clocks are ~10% optimistic:

| constant | costing pass | retuned | why |
|---|---|---|---|
| MB per chunk | 15.27 | **15.05** | a 120-chunk sample ran 1.4% high; two full runs agree to 0.02 MB |
| sustained rate | 84 MB/s | **74 MB/s** | 84 is a short probe peak; runs sustained 67 and 76 |

With those, `plan` predicts 1,151 GB and 4.3 h for the full Tier A pass against an
actual 1,151.4 GB and 4.21 h.

| set | inits per event | events | chunk-fetches | volume | wall clock |
|---|---|---|---|---|---|
| Tier A | full, 20 | 21,817 | 183,841 | 2,807 GB | 9.7 h |
| Tier A | ladder 6 (1,3,5,7,10,14 d) | 21,817 | 76,152 | 1,163 GB | **4.0 h** |
| Tier A | ladder 4 (1,3,7,14) | 21,817 | 54,092 | 826 GB | 2.9 h |
| Tier A | ladder 3 (1,5,10) | 21,817 | 41,840 | 639 GB | 2.2 h |
| A+B | full, 20 | 28,651 | 230,301 | 3,517 GB | 12.2 h |
| A+B | ladder 6 | 28,651 | 96,678 | 1,476 GB | 5.1 h |
| A+B | ladder 4 | 28,651 | 68,895 | 1,052 GB | 3.7 h |
| A+B | ladder 3 | 28,651 | 53,381 | 815 GB | 2.8 h |

The event counts here (21,817 / 28,651) are the costing pass's; the shipped planner
on the final inventory gives 76,464 fetches for Tier A ladder-6, within 0.4% of the
76,152 modelled. The rung at **14 days, not 15** — a 00Z run spans 357 h, so a
lead-15 init ends the day before the event starts and never sees it.

Chunk dedup is worth **2.4×** (573,020 naive fetches → 230,301) and the 6-init ladder
a further 2.4×. Raising the return-period floor is the strongest lever of all, because
it removes whole chunks rather than dates:

| Tier A, ladder 6 | events | chunk-fetches | volume | wall clock |
|---|---|---|---|---|
| RP2+ (everything) | 21,817 | 76,152 | 1,163 GB | 4.0 h |
| RP5+ | 6,650 | 26,596 | 406 GB | 1.4 h |
| RP10+ | 3,305 | 14,533 | 222 GB | 0.8 h |
| RP25+ | 1,356 | 6,419 | 98 GB | 0.3 h |

**Sampling is no longer required.** The earlier plan called for chunk-first sampling
because the whole inventory looked like an overnight job; at the measured rate the
full Tier A ladder-6 pass is a single afternoon (it took 4.21 h), so the selection-bias problem that
motivated round-robin picking goes away. Sample only to shorten the feedback loop
while developing, and when sampling, still use round-robin rather than occupancy rank
— occupancy rank skews European (see the next section).

**The 113 unmapped reaches — identified, 2026-11-25.** Not a v2/v3 mismatch, which was
the standing guess. The evidence rules it out: all 113 are well-formed 9-digit v2 ids
whose VPU prefixes all exist in `rivid`, and **87 of them sit exactly ±1 from an id
that does exist**, with a maximum distance of 27. They are scattered singletons — 96
separate clusters, not one contiguous block — and 103 of the 113 fall in VPUs 540 and
541 alone.

A version mismatch shifts whole ranges; this is individual reaches missing from an
otherwise intact neighbourhood. The gauge assignments were built against a slightly
different vintage of the v2 stream network than the one the forecast Zarr carries, and
these reaches were dropped or renumbered between the two.

**They stay excluded.** Snapping each to its ±1 neighbour would look tempting, since
v2 ids run in topological order within a VPU, but an adjacent id is a different river
segment with a different drainage area, and substituting one silently would corrupt
the very assignment quality the tiering exists to protect. At 0.84% they cannot move a
conclusion. The concentration in VPUs 540/541 is worth passing to whoever maintains the
assignment table.

## Can this machine run it?

> **Bottom line: yes.** The network is the only constraint, disk is the only thing
> to watch, and both real runs confirmed it. Skip this section unless you are
> re-costing a run.

Yes, with one caveat, and the binding constraint is the network — nothing else comes
close. All figures measured on this machine, 2026-11-25.

**The pipeline has been run end to end**, not just costed. A 60-event probe planned
348 `(chunk, date)` fetches, streamed them 16-way, decoded each in memory, extracted
its reaches and aggregated to daily means: 5,277 MB in 62.9 s, **0 extracts with any
NaN**, mean chunk 15.16 MB. A 120-event run before it moved 10,680 MB in 126.5 s at
the same rate. So the design works and the rate is reproducible, not a one-off.

| resource | available | what the run needs | headroom |
|---|---|---|---|
| network | **84 MB/s** probe peak, **67–85 MB/s** sustained | the whole budget | **this is the bottleneck** |
| CPU | i9-10850K, 20 threads | decode ≈ 6 ms per 40 MB chunk | ~1 thread's worth |
| RAM | 19 GB (16 free) | 16 workers × 55 MB ≈ 0.9 GB | 17× |
| disk | **48 GB free (96% full)**; 42 GB as of 2026-11-28 | 3.2–14 GB of extracts, plus 1.7 GB if stage 7 runs | tight but sufficient |

**Network.** Measured three ways and they agree: 0.43 s/chunk single-stream
(~33 MB/s), 80–81 MB/s across 80 chunks at 16, 32 and 48 concurrent streams, and
**84.4 MB/s sustained over a 10.7 GB / 126 s end-to-end probe**. The pipe saturates at
16 workers — 32 and 48 are no faster, so there is no point opening more connections.
That makes the run time pure arithmetic: volume ÷ rate, which is what the Stage 3
table reports.

> *Revised by the real runs.* 84 MB/s is a short-probe peak and does not hold over
> an hour. Measured since: **67 MB/s** over the 0.89 h RP10+ run, **76 MB/s** over
> the 4.21 h full Tier A run, **85 MB/s** over the 7-minute retrospective fetch. Plan
> a long run at ~70–76 MB/s; the Stage 3 table above is therefore optimistic by about
> 10%, which is why the full pass took 4.21 h against the 3.9 h it predicts.

**CPU is free.** blosc/zstd decodes a 40 MB chunk in ~6 ms (3.3–7.1 GB/s), so a full
Tier A ladder-6 pass spends about 8 minutes of CPU against 4 hours of waiting on the
network. The scoring is cheaper still. There is no reason to reach for multiprocessing
— threads are the right tool, because the work is I/O-bound and the decode releases
the GIL.

**RAM is free.** One uncompressed chunk is 40 MB and is discarded as soon as its
handful of reaches are extracted. Nothing accumulates except the extracts themselves,
which are small.

**Disk is the caveat.** The root filesystem is 96% full with 48 GB left. The run
itself never writes a chunk to disk — chunks are streamed, decoded in memory and
dropped, so the 1.1 TB of traffic lands nowhere. Only the extracts persist:

| retained | per (reach, init) | Tier A ladder 6 (130,902) | A+B full 20-init (573,020) |
|---|---|---|---|
| raw 3-hourly, 51 × 120 | 24.5 KB | 3.2 GB | 14.0 GB |
| daily means, 51 × 15 | 3.1 KB | 0.4 GB | 1.8 GB |

**Keep the raw 3-hourly extracts.** At 3.2 GB for the headline run they fit
comfortably, and they make every later decision — the aggregation rule, the threshold,
the lead buckets, the event-window definition — a re-score of local data instead of
another 1.1 TB download. That is the single most valuable thing the run produces.
Re-deriving them costs 4 hours; storing them costs 3 GB.

Two things follow for how the script is built:

- **Checkpoint and resume.** A 3–4 hour run will meet a transient S3 error. Record
  completed `(chunk, date)` pairs and make re-running skip them, so a failure costs
  minutes rather than the whole pass.
- **Order the work by date, not by event.** All the chunks for one init date share a
  Zarr store and its metadata; iterating date-major also makes a partial run a
  complete answer for a date range rather than a ragged subset of every event.

## Geographic coverage

> **Scope: the whole inventory (≥2 annual maxima, 29,742 events), not the Tier A
> set that was run.** At the ≥20 floor it is 36 countries and 22,652 events, with
> USA 7,183. The table below is the pool, not the sample.

**Country must be read from `locations.metadata`, not from `providers.country`.**
GRDC files its stations under provider country `MULTI`, so a provider-level
breakdown hides every country GRDC supplies — South Africa among them. The per-gauge
field is `json_extract_string(metadata, 'country')`, falling back to the provider.
Note it carries 2-letter codes for some providers (`ZA`) and 3-letter for others
(`ZAF`), which need normalising.

With that fixed and the density floor removed, the rebuilt inventory spans
**40 countries**, USA share **32%**:

| | events | RP10+ | gauges |
|---|---|---|---|
| USA | 9,530 | 1,525 | 5,074 |
| FRA | 4,974 | 775 | 2,134 |
| GBR | 3,267 | 432 | 1,002 |
| AUS | 2,925 | 427 | 1,291 |
| BRA | 1,233 | 134 | 683 |
| NZL | 747 | 135 | 326 |
| COL | 684 | 96 | 186 |
| THA | 582 | 120 | 222 |
| ZA | 429 | 74 | 168 |
| CZE | 422 | **210** | 383 |
| MEX | 206 | 33 | 80 |
| POL | 186 | 87 | 160 |

with a long tail including PAK 41, Guinea 15, Nigeria 13, Niger 11, Senegal 8,
Kazakhstan 1. Thailand and Czechia contributed **nothing** under the prototype's
filters and are now substantial; Czechia's 210 RP10+ events are Storm Boris.

Two things remain true regardless:

- **Raising the return-period threshold concentrates the sample in the US** (34% →
  49% at RP25 in the prototype), so the event threshold should stay low.
- **61 countries have assigned gauges but zero in-window discharge** — IND, CHN, JPN,
  BGD, IDN, PHL, KEN, ETH, TZA, NPL, IRN, TUR, ESP. No filter change reaches these;
  the providers need re-fetching. South and Southeast Asia stay thin.

Selection rule matters as much as the filters. Ranking chunks by occupancy does not
oversample the US — it oversamples **dense European networks**, because UK and French
gauges pack tightly into few chunks while US gauges spread across many:

| selection | events | countries | mix |
|---|---|---|---|
| top 50 chunks | 6,308 | 11 | GBR 48%, FRA 31%, IRL 8% |
| top 100 chunks | 9,036 | 15 | GBR 35%, FRA 33%, AUS 8%, USA 7% |
| top 200 chunks | 12,547 | 16 | FRA 30%, GBR 25%, USA 19% |
| **round-robin 200** | **8,030** | **21** | GBR 27%, FRA 19%, AUS 10%, USA 8% |
| all 1,497 chunks | 23,603 | 22 | USA 34%, FRA 20%, GBR 13%, AUS 11% |

Round-robin — take each country's densest unused chunk in turn — reaches 21 of the
22 countries with no country above 27%, for fewer events than top-200 but a far
more defensible sample. That is the recommended pilot.

None of this reaches South or Southeast Asia or Africa, which is exactly where the
curated humanitarian list concentrates. The two passes are complementary in the
dimension that matters most, which is the argument for running both.

## Stage 4 — Extract

Per `(reach, init date)`, keep the 51 members over their 120 real steps: 6,120
float32 values, **24 KB**. (An earlier figure of 57 KB assumed 280 steps per member,
which only member 52 has.) Extracts for a whole pilot are therefore well under a
gigabyte against hundreds of GB of transfer, so they are written once and every later
re-analysis is free.

**Resume is per init date, and the checkpoint belongs to one plan.** A date is
recorded complete only after its file is written, so re-running skips finished dates
and redoes nothing by halves. But a date's extract holds only the reaches *that* plan
wanted on that date, so resuming a wider plan — a lower `--min-rp`, tier B, a longer
ladder — on an older checkpoint would mark those dates done and silently lose the
extra reaches. The stage fingerprints the plan and **refuses** to resume across a
change; `--reset` clears the checkpoint and the extracts. The guard exists because
the failure is invisible in the output rather than loud.

## Stage 5 — Assemble and score

Scoring reuses the app's logic, with no bias correction anywhere (`src/lib/bias/*`
is imported only by `MetricsTab.tsx`; nothing under `metrics/` or `ingest/` touches
it, so excluding it costs only `metrics/variantComparison.ts`, whose entire purpose
is raw-vs-corrected).

This section was written as a menu of what the app offers. What `score.ts` actually
calls is the shorter list in "The scripts" above; the entries below that are not in
it — `buildContingencyMatrix` → `computeMcc`/`computeHss`, `computePeakTiming`,
`skillByLead`/`skillByRun`, `scoreMembersByLead` — were considered and not used.
MCC and HSS are excluded on purpose, for the reason given just below; the per-run
peak timing replaced `computePeakTiming`; the skill helpers duplicate what the
per-lead and per-run tables already carry.

- Observation-free, per event: `floodCheck`, `medianByLead` — warning time and
  member agreement against the model's own return periods.
- Observation-based: `kge`, `computeCrpsByLead`, `rpsByLead`, `csiByLead`,
  `determineEventReturnPeriod`, `computePeakTimingByRun`,
  `computeThresholdCrossing`, and `categoricalReference`/`continuousReference`
  for the skill-score baselines.
- Forecasts are aggregated **down** to the daily observation cadence, per
  `ingest/grid.ts`; the observed record is never resampled up.

On an event list, prefer CSI and `thresholdScores` over MCC and HSS. Correct
negatives never enter CSI, so it is invariant to how many quiet days the sample
includes; MCC and HSS move with that choice, and `csi.ts` documents a measured case
where a forecast that was systematically one category low went from −0.50 to +0.35
purely by padding with quiet days.

## Stage 6 — Roll-up

`floodCheck` already returns per level: `majorityInit`, `majorityLeadDays`,
`majorityShare`, `peakShare`, `majorityForecasts`, `anyForecasts`. Aggregating those
across thousands of events by region, stream order, catchment area, RP class and
assignment grade is the result; no new per-event arithmetic is needed.

Two tables come out: `rollup.parquet` (per event × level) and
`rollup_by_lead.parquet` (per lead). The by-lead table carries
`median_retro_beta` beside `median_kge_beta`, and the stage prints the paired
forecast-vs-retrospective comparison, so a roll-up cannot show a forecast number
without its control next to it.

## Does any of this corroborate the curated list?

> **The curated list is still being collected**, so every count here will move.
> The match *rate* is the durable part; the absolute numbers are not.

Cross-matched the rebuilt inventory against `flood-events-2021-2026.csv` — gauge
event within N km of the reported coordinate, with date windows overlapping ±3 days:

| radius | curated events matched |
|---|---|
| ≤50 km | 37 |
| ≤100 km | 49 |
| ≤250 km | 67 |

49 of 255 looks thin until you notice the ceiling: **only 66 of the 255 forecast-era
curated events are in a country that has any in-window gauge data at all.** Against
the reachable subset the match rate is 49 of 66 — **74%**. The gauge record
corroborates the reported floods wherever it can see them.

Matches are specific, not coincidental:

| reported event | nearest gauge | gauge events within 100 km | max level |
|---|---|---|---|
| 2024 Central European floods (Storm Boris) | 9 km | 207 | RP25 |
| Hurricane Helene | 3 km | 86 | RP25 |
| 2025 Pacific Northwest floods | 6 km | 59 | RP25 |
| 2025 New South Wales floods | 12 km | 38 | RP25 |
| Texas floods, 13 July 2026 | 5 km | 35 | RP25 |
| Winter 2025 New Zealand floods | 16 km | 28 | RP25 |

Non-Western matches exist too: the 2026 Zona da Mata floods matched Brazilian gauges
at 3–71 km with RP5–RP25 crossings; the 2026 Bangkok floods matched THA-THAIWATER
gauges including an RP25; both South Africa events matched GRDC gauges at 10–64 km
with RP10 and RP25 crossings. The 2024 Bosnia floods matched only Croatian gauges
93–98 km away, which is the kind of cross-border match that needs an eye on it.

Matching by coordinate works best for `coord_source = 'area'` (30 of ~47) and is
meaningless for `'country'`, as expected from a national centroid.

This is the bridge between the two passes: where both lists see the same flood, the
curated event gains an observed hydrograph and the gauge event gains an impact
record. Worth carrying as a join table from the start.

## Built for more reforecast years

More reforecasts are coming, so nothing may hard-code the current archive:

- The archive window is a **parameter**, not the constant `2024-07-01`. It should be
  discovered (list the bucket's date prefixes) or configured, never assumed. The
  current app hard-codes `ARCHIVE_START` in `FloodCheckTab.tsx`; the scripts must not
  copy that.
- The forecast **source** is swappable — base URL and path pattern. Reforecasts will
  not live at `geoglows-v2-forecasts/{YYYYMMDD}00.zarr`, and may have a different
  member count, horizon or cadence. Read all of those from the store's metadata, and
  derive the real per-member cadence from the data as here — the declared time axis
  described member 52's hourly steps, not the ensemble's 3-hourly ones, and assuming
  the axis would have been wrong by a factor of two and a bit.
- The event inventory is **rebuilt, not extended**, when the window grows: return
  periods are fitted to the whole gauge record and do not change, but the set of
  in-window events does. Keep inventory generation a single deterministic script.
- Extracts are keyed by `(source, reach, init date)` so a new reforecast set lands
  beside the existing one instead of colliding with it.
- Per-event completeness is evaluated against whatever window the source offers, so
  events currently dropped for want of forecasts become usable automatically.

For now the scripts target only what exists: forecasts from 2024-07-01, and gauge
observations ending 2026-10-23. The forecast end date is discovered, not fixed.

## Decisions — settled and still open

Updated 2026-11-28. Settled ones are kept rather than deleted, because the reason
matters more than the answer. Where a decision cites evidence from a run, the
measurement itself lives in [04-gauge-derived-results.md](./04-gauge-derived-results.md).

### Settled

2. **Minimum record for a fit — ≥20 annual maxima.** 19,004 gauges, 22,652 events,
   36 countries. See "How many years a Gumbel fit actually needs" and "What the
   20-year floor costs". Shorter records under-estimate σ and so manufacture
   spurious high-RP events. There is deliberately **no** per-gauge density floor:
   fit data may come from any era, and completeness is tested per event instead.
5. **Language — Node, reusing `src/lib` directly.** `score.ts` imports the app's
   metric code and `rolldown` bundles it in ~50 ms. A Python port would have needed
   a permanent cross-check against the TypeScript; this way a result produced here
   and one produced in the browser cannot silently diverge. The Python stages still
   own everything I/O-bound.
6. **Lead ladder — the full ladder, every init from −2 to 14 days.** Settled
   2026-11-29, after running it. Note the top rung is **14, not 15**: a 00Z run
   spans 357 h, so a lead-15 init ends at 21:00 the day before the event starts
   and never sees it, and the bottom is −2 because a run issued three days after
   onset adds nothing a continuation init does not already carry.

   The six-rung ladder (1, 3, 5, 7, 10, 14) was used for both earlier runs and is
   a sound *cheap* choice — 1,151 GB and 4.2 h against 2,459 GB and 9.1 h — but it
   is not neutral, and the full ladder is what the published numbers now come from.
   Measured, not assumed ("What the ladder costs" and "The full ladder" in
   [04-gauge-derived-results.md](./04-gauge-derived-results.md)):

   - Per-run metrics (β, r, KGE, NSE) are identical to four decimals on every
     ladder. Findings about the model's low centre and its timing are safe on any
     of them.
   - Warn rates on a sparse ladder are **floors**: six rungs report 42% of RP100
     floods ever reached, seventeen report 52%, and the gap widens with rarity.
   - Warning time is a rung position. The same events read 3.0 d or 1.0 d
     depending only on whether the ladder has a rung at 3.
   - Per-lead CRPS on six rungs is a comb, 1.44× higher at rung leads. The full
     ladder shows the real curve is nearly flat, so the comb was pure artefact.
   - The envelope — peak forecast over peak observed — is a **maximum over runs**
     and grows 1.079× from six rungs to seventeen. A sub-ladder study could not
     see this, because it measured everything against ladder 6.
7. **Chunk-first sampling — not needed.** It existed because the full pass looked
   like an overnight job; at the measured rate it is an afternoon. Sample only to
   shorten the development loop, and use round-robin when you do — occupancy rank
   skews European.

### Still open

1. **Event definition.** RP2+ (29,742, noisy) vs RP5+ (9,439) vs RP10+ (4,542) vs
   RP25+ (1,689), against the fact that every step up raises the US share.
   **New evidence, and it changes the shape of this decision** ([04-gauge-derived-results.md](./04-gauge-derived-results.md)): RPSS flips sign
   between the RP10+ and full sets (+0.061 vs −0.003 at lead 3), and the envelope's
   peak ratio crosses 1.0 with rarity. The two populations answer different
   questions, so the answer is probably "report both, always naming which" rather
   than picking one. The **3-day merge gap is still a guess** and wants a second
   look — it decides whether a dip mid-flood starts a new event.
3. **Assignment quality floor.** Which `grade` values to accept; 15,161 of the
   active assigned gauges are `high`. **New evidence argues against a floor** ([04-gauge-derived-results.md](./04-gauge-derived-results.md)): β
   *inverts* against grade for both the forecast (`high` worst at 0.263, `no_area`
   best at 0.562) and the retrospective (`catchment` worst 0.290, `no_area` best
   0.713), and it is flat across `|area_error|` including perfect agreement. A floor
   would select the *worse* subset while looking like quality control. `grade`,
   `distance_m` and `area_error` stay as columns.
4. **Licensing — unresolved and now slightly larger.** Of assigned, active gauges:
   17,545 shareable "Yes", 4,938 "Conditions", **1,573 "No"**, 250
   derived-products-only, 406 unknown. Separately, the retrospective store is
   **CC-BY-NC-SA 4.0** — non-commercial — and stage 7 now pulls its *daily series*
   as well as its return periods, so the dependency is wider than it was. The app
   already depends on it, so this is not new exposure, but nothing here can be
   published commercially without a decision.
8. **Two cadence defects, deferred by decision.** The bin maximum is not comparable
   across the lead-8 cadence break, which affects any `--summary max` figure (median,
   the default, is safe); and the CSI hollow-marker count. Both are measured and
   recorded; neither is fixed.
9. **The curated-list pass.** `flood-events-2021-2026.csv` against the same
   machinery, joined on the coordinate matching in "Does any of this corroborate the
   curated list?". Still to run, and the list is still being collected.
