# Gauge-derived forecast evaluation — results

What the batch pass found. **How it works, and why, is in
[03-gauge-derived-evaluation.md](./03-gauge-derived-evaluation.md)** — read that
when a number here needs context.

Every number here was measured, not estimated.

## How to read this document

"What is true now" is the current state and stands on its own. Everything after
it is a chronology — one section per run, in the order things were learned — so
**each section revises the one before it**. Where a headline was later
overturned, it says so in place.

| if you want | read |
|---|---|
| the short answer | "What is true now" |
| how a number was produced | [03-gauge-derived-evaluation.md](./03-gauge-derived-evaluation.md) |
| to run it yourself | [`docs/running.md`](../docs/running.md) |
| the limits of all of it | "What this evaluation cannot answer", at the end |

## What is true now

Updated 2026-11-29. **This section is the current state. Everything after it is
the working record of how we got here, in the order it was learned.**

**What has been run.** The full ladder: every init from two days after onset back
to fourteen days before it, on 21,873 Tier A flood events, **369,308 forecast
runs**, 0 scoring failures. It supersedes the six-rung pass over the same events
(21,880 events, 130,701 runs), which is kept for the ladder comparison. Plus a
narrower RP10+ pass (3,235 events), because it answers a different question.

**What it cost.** 2,458.5 GB in 9.14 h at 75 MB/s for the full ladder, against
1,151 GB in 4.21 h for the six-rung pass; 35 GB in 7 min for the retrospective.
The planner predicted the full ladder to within 0.3%. Raw extracts are kept
(7.2 GB full ladder, 2.6 GB ladder 6), so re-scoring is free and only re-fetching
is expensive.

**The three findings, in the order they matter.**

1. **The model runs low through floods, and most of that is the model, not the
   forecast.** The forecast's ensemble median sits at 0.32 of observed discharge
   on flood days. Scored on the same days, the retrospective — the same model
   with perfect rainfall — sits at 0.43. So **73% of the shortfall survives
   having the weather right** (0.34 against 0.47 and 70% on the full ladder,
   which samples different windows). Using the ensemble mean, the fairer match
   for a single deterministic run, it is 87%.
2. **The ensemble envelope overshoots common floods and undershoots rare ones.**
   Peak forecast over peak observed falls from 1.91 at RP2 to 0.88 at RP100,
   crossing 1.0 between RP50 and RP100. It fails where it matters most. Not a
   Gumbel extrapolation artefact — that was tested and rejected. **Quote this one
   only with its run count:** the envelope is a maximum over runs, so it grows
   with the ladder. The same events on six rungs read 1.57 → 0.78.
3. **The model's floods are mistimed more than they are small.** The
   retrospective's peak reaches only 0.25 of observed inside the event window but
   0.42 if you allow ±3 days. Over the full record its annual maxima are 0.74 of
   the gauge's. So it floods — just not on the right days.

**What forecasting does well.** At short lead the forecast correlates better with
the observed hydrograph than the retrospective does on the same days (r 0.52 vs
0.38 at lead ≤ 3 on the full ladder). Skill then decays cleanly with lead — r
falls 0.563 → 0.171 across fourteen days — while the control's β barely moves,
which is how we know the decay is real rather than an artefact of the window.

**What the lead ladder contributes.** Per-run metrics are identical to four
decimals on every ladder, so findings 1 and 3 do not depend on which inits were
sampled. Four things do. **Warning rates are floors on a sparse ladder** — six
rungs report 42% of 100-year floods ever reached; seventeen report 52%.
**Warning time is a rung position** — drop the rung at 3 and the median reads
1.0 d instead of 3.0 d on identical data. **The envelope grows with the run
count**, 1.079× from six rungs to seventeen. **RPSS coverage goes from 62% of
lead slots to 99%**, because a lead bucket holds one day per run and six days is
often too few to contain a threshold crossing at all.

**What this cannot tell you.** Every event here is a flood the gauge saw, so
**false alarms are not measured at all**. Coverage is Western-heavy (36 countries,
USA ~32%). Peak timing is capped at 24 h by the daily gauge record. Gauge data
ends 2026-10-23. Warning time and per-lead CRPS were both quantised to the rungs;
the full ladder removes that, and confirms the 1.44× per-lead CRPS comb was
entirely an artefact of which days each bucket could sample.

**One rule for quoting any of it.** Numbers change meaning with the event
population — RPSS is +0.061 on the RP10+ set and −0.003 on the full set. Always
say which set a figure came from.

## First real run — Tier A, RP10+, 2026-11-25

The pipeline has now been run for real, not just costed.

**Cost came in as modelled.** 14,280 chunk-fetches, **214.8 GB in 0.89 h at
67 MB/s**, against an estimate of 218 GB / 0.7 h. 19,430 reach-inits, 824 init
dates, 401 MB of extracts, 3,235 events scored, **0 scoring failures**. Plan the
next run at 67 MB/s rather than the 84 MB/s probe peak — a sustained hour does not
hold the short-probe rate.

**Warning time, against the model's own simulated return periods:**

| level | events | median lead | any member ever crossed |
|---|---|---|---|
| RP2 | 3,235 | 3 d | 94% |
| RP5 | 3,235 | 3 d | 87% |
| RP10 | 3,235 | 3 d | 82% |
| RP25 | 3,235 | 3 d | 73% |
| RP50 | 3,235 | 3 d | 67% |
| RP100 | 3,235 | 3 d | 60% |

Read the lead column with care: **the ladder quantises it.** Inits exist only at
1, 3, 5, 7, 10 and 14 days before onset, so a median of "3" means *the second
rung*, and a true warning time of 4 days reads as 3. Identical medians across all
six levels is a property of the ladder, not a coincidence in the data.

> **Since demonstrated, not just suspected.** Re-scoring the same events on a
> ladder without a rung at 3 moves the median warning time from 3.0 d to 1.0 d.
> See "What the ladder costs". A `full` ladder run (2,451 GB, 9.2 h) would
> resolve it.

**Peak magnitude is roughly unbiased.** Forecast peak over observed peak, median
**1.09** (p10 0.33, p25 0.60, p75 1.86, p90 3.44); 46% of events under-forecast
at the peak, 19% below half. The spread is the story, not the centre.

> **Overturned by the full run.** This 1.09 is one pooled median over a set
> selected on extremes. Split by rarity on the full set, the ratio runs 1.57 at
> RP2 down to 0.78 at RP100 — it is not unbiased, it crosses one. See "The
> envelope crosses one".

### The metric harness, fixed the same day

The first pass fed hydrograph-shaped metrics a series that was not a hydrograph.
`reorganizeByLead` puts **one point per run** in each lead bucket, so a 6-init
ladder gave every lead a 6-point series drawn from 6 different calendar dates.
That is the right sample for a pointwise metric and useless for a shaped one.
Measured over 48,525 per-lead records before the fix: `rpss` null **100%**,
`crossingHours` null 96.7%, `peakTimingHours` null 49.5% (48.9% of those
`peak-at-window-edge`, the expected answer when a 6-point series has its maximum
on an end sample — see the A7 reversal, exclusions are only facts about the data).

Two changes, both using the app's own code rather than new method:

- **Hydrograph metrics moved to `perRun`**, one entry per init date over that
  run's own 15 consecutive days. Peak timing now comes from
  `computePeakTimingByRun`, which already handles censoring, runs that never
  reach the observed peak, and the coarsening sample spacing across a horizon.
  Its coverage counters travel with every event, because excluding anything
  silently is survivorship bias.
- **RPSS and CRPSS got a reference.** They were null because `null` was being
  passed where a climatology belongs. A new `climatology` stage exports each
  gauge's own record restricted to the event's season; since
  `seasonalClimatology` applies exactly that ±15-day filter itself, filtering
  early is exact rather than approximate, and it keeps 80.6 M rows out of the
  bundles.

| | before | after |
|---|---|---|
| `kgeN` (window length) | 6 | **15** |
| `peakTimingHours` null | 49.5% | **14.2%** |
| `rpss` null | 100% | **25.9%** |

`perLead` now carries only CRPS, RPS and RPSS. That is all it should ever have
carried.

### What the fix changed, and what it did not

**It did not change the low bias.** Per-run KGE beta stayed at **0.28**. The
windowing was a real defect but not the explanation, so the retraction drafted
before the fix was wrong.

What the bucket window had distorted was correlation: KGE r reads 0.87 on 6
scattered points and **0.62** on a real hydrograph — the bucket version was an
easier test, since points a week apart track the overall rise rather than the
shape.

**The finding, stated properly: a wide ensemble with a low centre.**

| | |
|---|---|
| per-run KGE beta, lead ≤ 3 | median **0.28** (p25 0.13, p75 0.49) |
| peak forecast / peak observed | median **1.09** (p10 0.33, p90 3.44) |
| runs whose median series crosses an *observed* threshold | **5.1%** |
| events with a member crossing the model's *own* RP2 | **94%** |

The centre runs at roughly a quarter to a third of observed through flood
windows; the envelope reaches the peak. Both are true at once, and the
contingency between them is the whole argument for judging `floodCheck` against
simulated thresholds — a median-based product would under-warn badly here.

Confounds tested and rejected, all on the same 3,235 events: flat across
`area_error` quintiles including perfect agreement (n=3,279, beta 0.271), flat
across five orders of magnitude of catchment size, barely moving from RP10
(0.291) to RP100 (0.228), and **inverted** against assignment grade — `high`
worst at 0.263, `no_area` best at 0.562. Model reach area over gauge-reported
area has a median ratio of 0.96, so the reaches are right-sized.

Other figures from the fixed run: peak timing median error **0 h** (p25 0,
p75 +48 h); RPSS median **0.061** at lead 3, decaying through zero by about lead
10 — so skill above climatology is gone by day 10. **Superseded 2026-11-30:
that curve is the horizon axis over the padded window. On the flood itself,
against days before onset, CRPSS is positive out to five days. See "Skill on the
lead axis people actually read".**

> **Population-dependent.** That +0.061 is the RP10+ set. On the full set RPSS is
> negative at every lead. The model beats climatology on extreme events and not on
> ordinary ones; neither figure means anything unquoted from its population.

Still conditioned on observed extremes, Tier A only, 29 countries, USA-heavy
(1,077 of 3,235 events).

## Full Tier A run — 21,880 events, 2026-11-26

**Cost, as modelled again.** 76,464 chunk-fetches, **1,151.4 GB in 4.21 h at
76 MB/s**, against an estimate of 1,168 GB. 130,701 reach-inits, 839 init dates,
2.6 GB of extracts, 21,880 events scored, **0 failures**. Two runs now agree
that the planner is accurate and that ~70-76 MB/s is the sustained rate.

Run in `.gauge-eval-full/` rather than over the RP10+ results, so both
populations stay available — they answer different questions, as the RPSS result
below shows.

### The envelope crosses one

The headline the RP10+ set could not show, because it had no common floods in
it. Max over all members, days and runs, against the observed peak:

| event RP | events | median peak ratio | under-forecast |
|---|---|---|---|
| RP2 | 15,349 | **1.57** | 32% |
| RP5 | 3,296 | 1.29 | 38% |
| RP10 | 1,915 | 1.19 | 42% |
| RP25 | 591 | 1.14 | 42% |
| RP50 | 296 | 0.93 | 54% |
| RP100 | 433 | **0.78** | 63% |

The ensemble's upper envelope **overshoots ordinary floods and undershoots
extreme ones**, crossing 1.0 between RP25 and RP50. The statistic is biased high
by construction — a maximum over roughly 4,600 member-day-run samples — which
makes the RP100 figure stronger, not weaker.

**Not a Gumbel extrapolation artefact.** That was the obvious suspect, since an
RP100 level is extrapolated from 20-50 annual maxima. Tested: at RP50+ the ratio
is flat across record length (20-30 y 0.88, 30-40 y 0.69, 40-60 y 0.84, 60+ y
0.86), and inside the single 40-60 y band the decline is clean and monotone,
RP2 1.57 to RP100 0.77.

### The low centre holds, and now spans ordinary floods

Per-run KGE beta at lead <= 3: **0.329** at RP2 falling to **0.204** at RP100 —
a 1.6x change across a 50x rarity range, nowhere near enough to account for a 3x
offset. Overall median **0.32** over 44,161 runs. KGE r median 0.53, NSE median
-0.66.

> **Right symptom, wrong cause.** Read on its own this looks like a forecasting
> failure. It mostly is not: the retrospective, scored on the same days with
> perfect rainfall, sits at 0.43, so 73% of the shortfall is already in the model.
> See "The retrospective as a control".

### RPSS flips sign between the two populations

| | RP10+ set | full set |
|---|---|---|
| median RPSS, lead 3 | **+0.061** | **-0.003** |
| share beating climatology, short lead | — | 41-47% |
| share beating climatology, lead 14 | — | 27% |

The model beats climatology on extreme events and does not on ordinary ones,
which is what a strong baseline for common floods should do. **Neither number
means anything without naming the population it came from**, and that is the
clearest argument in this document for keeping both runs.

### Everything else

Warning time against the model's own simulated return periods: a member crosses
RP2 in 87% of events (median majority lead 5 d) and RP100 in 42% (3 d). Lower
than the RP10+ set's 94% / 60%, as expected — that set was selected on extremes.
The ladder still quantises the lead column — measurably so: see "What the ladder
costs", where the same events report 3.0 d or 1.0 d depending only on whether the
ladder has a rung at 3.

CSI against *observed* thresholds is near zero: median 0.000 at every category,
mean 0.066 at >=2yr, and only 40% of events score above zero (29% at >=5yr, 25%
at >=10yr). That is the low centre showing up directly — a median series at a
third of observed rarely crosses an observed-fit threshold.

Peak timing median |Δt|: **24 h** at leads 1-7, 48 h at lead 10, **144 h** at
lead 14.

Coverage, reported rather than hidden, as `peakTimingByRun` requires: 13,936
runs never reach the observed peak, 6,929 are initialised after it, 687 are
empty, 52 unusable; 16.5% of runs get no timing, and per-lead `rpss` is null
38% of the time. Lead 2 shows ~10,400 per-lead records and **zero** runs — not a
defect: `perRun` leads are ladder rungs, and 2 is not one of them.

## The retrospective as a control — 2026-11-28

Everything above scores a forecast against a gauge, so a miss could belong to
either of two places and the numbers cannot say which:

| | what it is | what a miss there means |
|---|---|---|
| **the model** | routing, parameters, the river network, the reach the gauge sits on | wrong even with perfect rainfall |
| **the forecast** | the NWP forcing and the initial state | only a forecast can get this wrong |

The retrospective separates them. It is the same RFS model driven by reanalysis
rainfall instead of a weather forecast, so what it *also* gets wrong is the
model's, and what only the forecast gets wrong is forecasting.

Stage 7 (`s7_retro.py`) fetches it — the stage itself is described in
[03-gauge-derived-evaluation.md](./03-gauge-derived-evaluation.md).
`retrospective/daily.zarr` stores `Q` as a daily **mean** — the same aggregation the gauge record and stage 4 already use —
chunked `[31047, 50]`, a whole 85-year series for 50 rivers. The 13,371 Tier A
reaches cost 7,815 chunk pairs: **35.3 GB in 7.0 min at 85 MB/s**, 3% of what
stage 4 spends. The full 1940–2026 record arrives either way, so it is kept
(1.70 GB) rather than clipped. 99.1% of observed rows get a value; the 9,942 that
do not are the 113 unmapped reaches.

The comparison is **paired, not two averages**. Every `perRun` entry carries a
`retro*` twin scored over that run's own days, against the same observations,
through the same `src/lib` `kge`. A difference therefore cannot come from a
different window, a different sample or a different event mix.

### Most of the low centre is the model, not the forecast

44,161 paired runs at lead ≤ 3:

| centre | forecast β | retrospective β | ratio | forecast lower |
|---|---|---|---|---|
| ensemble median (app default) | 0.316 | 0.431 | 0.75 | 66% |
| ensemble mean (like-for-like) | 0.380 | 0.431 | 0.90 | 57% |

With perfect rainfall the model still runs at **0.43 of observed** on flood days.
**73% of the log shortfall is already there without a weather forecast** (87%
against the ensemble mean, which is the fairer centre: the retrospective is one
deterministic run, and an ensemble median sits below its own mean on skewed
flow). The earlier reading — that RFS under-forecasts floods — was right about
the symptom and wrong about the cause.

Two asymmetries, both stated rather than corrected, and neither large enough to
matter: the retrospective day is a daily mean while the forecast day is a median
of 8 sub-daily steps (worth about +8% on β, from the median→mean test above), and
a 51-member median is a smoothed series where the retrospective is a single
realisation.

### What *is* forecast error, cleanly

| lead | forecast β | retro β | ratio | forecast r | retro r |
|---|---|---|---|---|---|
| 1 | 0.335 | 0.435 | 0.78 | 0.55 | 0.33 |
| 3 | 0.296 | 0.423 | 0.72 | 0.50 | 0.34 |
| 5 | 0.238 | 0.413 | 0.61 | 0.44 | 0.37 |
| 7 | 0.197 | 0.409 | 0.51 | 0.36 | 0.41 |
| 10 | 0.166 | 0.406 | 0.45 | 0.26 | 0.47 |
| 14 | 0.200 | 0.362 | 0.58 | 0.17 | 0.54 |

The retrospective has no lead; only the window moves, from the event body at
lead 1 to the rise before it at lead 14. So the control column is a pure window
effect — and it runs the **opposite way** to the forecast's. If windowing drove
the forecast's decay, both would move together. They do not, so the decay is
real: the forecast loses ground against its own control from 0.78 to 0.45, and
its correlation falls 0.55 → 0.17 while the control's rises.

At **short lead the forecast correlates better than the retrospective does on the
same days** (r 0.53 vs 0.33). Part of that is ensemble smoothing, but not all: a
forecast initialised a day out has a better rainfall analysis than ERA5 gave the
retrospective. That is the clearest thing forecasting adds here.

### The model's floods are mistimed more than they are small

Retrospective peak / observed peak, widening the search window:

| window | all | RP2 | RP10 | RP50 | RP100 | below 1× |
|---|---|---|---|---|---|---|
| event body | 0.25 | 0.24 | 0.30 | 0.26 | 0.26 | 86% |
| ±3 d | 0.42 | 0.43 | 0.40 | 0.32 | 0.33 | 79% |
| ±7 d | 0.46 | 0.48 | 0.41 | 0.34 | 0.33 | 77% |
| ±15 d | 0.50 | 0.52 | 0.43 | 0.36 | 0.33 | 75% |
| ±30 d | 0.55 | 0.60 | 0.46 | 0.37 | 0.34 | 71% |

Allowing ±3 days nearly doubles it, 0.25 → 0.42, so a large part of the
event-body shortfall is **phase error, not magnitude**. Magnitude error is real
too — even ±30 days only reaches 0.55 — and the two separate by rarity: RP2
recovers to 0.60 with a wide window while RP100 stalls at 0.34, so the model
times common floods badly and genuinely cannot reach rare ones.

The full record agrees. The model's mean annual maximum is **0.74** of the
gauge's fitted Gumbel μ (p25 0.45, p75 1.34, 64% below 1×), matching the
independently fetched `sim_rp / obs_rp` ratio of 0.74–0.81. So the model is ~26%
low on its own annual maxima but 57–75% low *on the days a given gauge flooded* —
that gap is the timing error.

### Threshold crossing, both ways

The observations crossed their own level in 21,878 events. The retrospective also
crossed in **29.9%** of them; the forecast median series crossed in **10.4%** of
121,874 runs. With the right rainfall the model reaches observed flood levels
about three times as often — which is the same fact as β 0.43 vs 0.32, seen
through the metric that decides whether a warning fires.

### The assignment confound is rejected for the control too

Exactly as it was for the forecast: retrospective β is flat across `|area_error|`
quintiles — 0.443 at perfect agreement, 0.449 / 0.417 / 0.428 above it — and
**inverts** against grade, `no_area` best at 0.713 and `catchment` worst at 0.290.
Whatever makes the model low, it is not the reach the gauge was assigned to.

## What the ladder costs — five ladders, one fetch, 2026-11-28

Every result above came off one lead ladder, so the obvious question is how much
of it belongs to the ladder rather than to the model. Five ladders were scored to
find out — and all five from **the same extracts**, with no second fetch:
`assemble --leads` drops rungs at bundle time, so a sub-ladder of
{1,3,5,7,10,14} is a re-score, not a re-run. Costs come from filtering the real
fetch plan at the retuned constants. The metric comparison is therefore exact;
only the cost column is modelled.

21,880 events are common to all five.

| ladder | rungs | chunk-fetches | volume | wall clock | vs L6 | runs scored | max lead |
|---|---|---|---|---|---|---|---|
| ladder6 | 1,3,5,7,10,14 | 76,464 | 1,151 GB | 4.3 h | 100% | 130,701 | 14 |
| ladder5 | 1,3,5,7,10 | 65,029 | 979 GB | 3.7 h | 85% | 109,238 | 10 |
| ladder4 | 1,3,7,14 | 54,484 | 820 GB | 3.1 h | 71% | 87,383 | 14 |
| ladder3 | 1,5,10 | 42,308 | 637 GB | 2.4 h | 55% | 65,776 | 10 |
| ladder2 | 1,14 | 29,418 | 443 GB | 1.7 h | 38% | 43,921 | 14 |

### No conclusion about the model depends on the ladder

Every per-run metric at lead 1 is **identical to four decimals across all five**:
β 0.3355, retrospective β 0.4345, r 0.5521, n = 21,838. It could not be
otherwise — a lead-1 run is the same run whatever else was fetched — but it is
worth having measured, because it means the low centre, the 73% retrospective
share and the lead decay are all properties of RFS and not of the sampling.

### Warning time is the thing a sparse ladder actually costs

| ladder | RP2 ever crossed | RP10 | RP50 | RP100 | median lead at RP10 |
|---|---|---|---|---|---|
| ladder6 | 87% | 66% | 48% | 42% | 3.0 d |
| ladder5 | 86% | 64% | 46% | 41% | 3.0 d |
| ladder4 | 84% | 60% | 42% | 36% | 3.0 d |
| ladder3 | 83% | 58% | 40% | 34% | **1.0 d** |
| ladder2 | 75% | 45% | 28% | 23% | 1.0 d |

Two things fall out of this table.

**Middle rungs are worth more than the long one.** Dropping lead 14 (L6→L5)
costs one point at RP100. Dropping leads 5 and 10 instead (L5→L4) costs five.
The most expensive rung to fetch is not the most valuable one to keep.

**The median lead is a rung position, and here is the proof.** ladder4 and
ladder3 cost within 30% of each other and cross almost as often, yet ladder4
reports a median warning time of 3.0 days and ladder3 reports 1.0 — purely
because ladder4 has a rung at 3 and ladder3 does not. The rivers did not change.
This settles what the earlier runs could only suspect: **every median-lead figure
in this document is reporting where a rung sits**, not how early the model knew.

### The envelope is robust until it isn't

Peak over runs can only shrink as rungs are removed, and for three ladders it
does not shrink at all:

| ladder | median peak / L6 | strictly lower | identical |
|---|---|---|---|
| ladder5 | 1.000 | 10% | 90% |
| ladder4 | 1.000 | 36% | 64% |
| ladder3 | 1.000 | 49% | 51% |
| ladder2 | **0.743** | 76% | 24% |

Down to three rungs the event peak is the same number in half the events and the
median is untouched. At two rungs it collapses 26%. So "the envelope reaches the
observed peak" survives a much thinner ladder than the warning-time figures do.

### The per-lead sawtooth scales as 1/rungs

A lead-L bucket samples day offsets L − {rungs}, so it contains the event's
**start day** exactly when L is itself a rung. That makes rung leads harder than
their neighbours, and thinning the ladder concentrates the effect:

| ladder | rung CRPS | non-rung | ratio |
|---|---|---|---|
| ladder6 | 13.5 | 9.4 | 1.44× |
| ladder5 | 15.1 | 9.6 | 1.58× |
| ladder4 | 15.5 | 7.7 | 2.02× |
| ladder3 | 17.8 | 8.4 | 2.12× |
| ladder2 | 21.5 | 4.8 | **4.44×** |

Median CRPS by lead, 0→14, with `*` marking a rung:

```
ladder6   6 *11  9 *12 10 *14 11 *14 10  9 *14 10  8  8 *13
ladder5   6 *12 10 *14 11 *15 12 *16 11 10 *16 11  8  6  6
ladder4   6 *13 10 *15 10  8  8 *16 11  8  6  6  6  7 *16
ladder3   7 *15 10  7  9 *18 11  8  7  9 *19 13  8  7  6
ladder2   8 *19 11  8  7  6  5  5  4  4  4  4  5  8 *24
```

The spikes track each ladder's own rungs, which is the mechanism confirmed
directly. Read a per-lead CRPS curve as a rung comb, not as a skill decay.

### This is a second argument for the full ladder

The obvious case for a denser ladder is resolution. The better case is that it
removes the artefact entirely: with a rung at every lead from −2 to 14, *every*
bucket contains offset 0 at the same weight, so there are no non-rung leads left
to contrast against and the comb flattens by construction. A full-ladder run
would give an unquantised warning time and a per-lead curve that means what it
appears to mean.

Priced with the shipped planner on the final inventory: **162,848 chunk-fetches,
2,451 GB, 9.2 h** at 74 MB/s, dedup 2.27×. It also recovers the 35 events that
ladder6 can plan no init for at all, since rungs at −2, −1 and 0 fall inside the
archive where lead 1 does not. It needs a complete re-fetch — the checkpoint
fingerprint changes — so it is 9 hours, not an increment on the 4 already spent.

## The full ladder — every lead from −2 to 14, 2026-11-29

The run the previous section argued for. One init per day from two days after
onset back to fourteen days before it, on the same Tier A event set, so the only
difference from the ladder-6 run is which inits were fetched.

**What it cost.** 842 init dates, 162,848 chunk-fetches, **2,458.5 GB in 9.14 h
at 75 MB/s**, 369,308 reach-inits, 0 scoring failures. The planner predicted
2,451 GB and 9.2 h, so it came in 0.3% over on transfer and 0.7% under on time.
The ETA printed mid-run peaked at 12.4 h and was wrong: it extrapolates completed
*dates*, and the first dates fetched carry about 301 chunks against a plan-wide
mean of 193.

**Scope, against the ladder-6 run.** 21,873 events vs 21,880, 21,838 in common.
The two sets differ in both directions and neither difference is noise:

- **42 events only in ladder 6.** All 42 are `onset_clipped` — their flood was
  already running when the archive opened on 2024-07-01, so the recorded onset is
  the window edge and every lead measured back from it is fiction. Stage 1 gained
  that flag on 2026-11-28; the ladder-6 plan was built on 2026-11-25 and still
  contains them. **The ladder-6 numbers therefore carry 42 events (0.19%) whose
  lead column is meaningless.** Too small to move anything, but it is why the
  event counts do not nest.
- **35 events only in the full ladder.** Zero clipped, 1–11 days long, all
  starting on the archive's first day. Every ladder-6 rung lands before the
  archive opens and they are too short for a continuation init, so ladder 6 can
  plan no init for them at all. Rungs at 0, −1 and −2 reach them. This is the
  recovery the previous section predicted.

### The per-lead sawtooth was entirely an artefact

Predicted and now confirmed. Median CRPS by lead, leads 0→14, on the 21,838
common events:

| | 0 | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | 11 | 12 | 13 | 14 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| ladder 6 | 6 | **11** | 9 | **12** | 10 | **14** | 11 | **14** | 10 | 9 | **14** | 10 | 8 | 8 | **13** |
| full | 9.8 | 9.6 | 9.8 | 9.9 | 10.3 | 10.5 | 10.8 | 11.1 | 11.2 | 11.3 | 11.4 | 11.4 | 11.5 | 11.4 | 10.9 |

Rungs in bold. Ladder 6 swings ±45% between neighbouring leads; the full ladder
rises smoothly from 9.6 to 11.5 and eases back. Rung leads were biased high and
non-rung leads biased low, straddling the truth — exactly the mechanism set out
in "The per-lead sawtooth scales as 1/rungs".

**So the ladder-6 per-lead CRPS curve should not be read as a lead-time curve at
all.** What survives is the full-ladder curve, and it is nearly flat: CRPS grows
19% across fourteen days of lead. That flatness is not itself a skill statement —
each lead's window covers a different part of the flood — but the comb is gone.

### Warning time, unquantised

Ladder 6 does not just coarsen warning time. It **understates how often the
ensemble ever warned at all**, and the gap widens with rarity:

| level | % warned, ladder 6 | % warned, full | median lead, ladder 6 | median lead, full | p25–p75, full |
|---|---|---|---|---|---|
| RP2 | 87% | **91%** | 5.0 d | 4.0 d | 2–8 d |
| RP5 | 75% | **82%** | 3.0 d | 3.0 d | 2–6 d |
| RP10 | 66% | **75%** | 3.0 d | 3.0 d | 1–5 d |
| RP25 | 55% | **65%** | 3.0 d | 3.0 d | 1–4 d |
| RP50 | 48% | **58%** | 2.0 d | 2.0 d | 1–4 d |
| RP100 | 42% | **52%** | 3.0 d | 2.0 d | 1–4 d |

Six inits catch a rare crossing far less often than seventeen do, so every
ladder-6 warn rate is a floor. At RP100 the correction is ten points: **the
ensemble reaches a 100-year flood in 52% of them, not 42%.**

The medians barely move — but the *distribution* they summarise is a different
object. Where the majority-crossing lead falls, at RP10:

| lead, days | 0 | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | 11 | 12 | 13 | 14 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| ladder 6 | — | 31% | — | 34% | — | 16% | — | 10% | — | — | 5% | — | — | — | 5% |
| full | 10% | 14% | 13% | 17% | 11% | 8% | 6% | 4% | 2% | 2% | 1% | 1% | 1% | 1% | 4% |

Both report a median of 3.0 days and they mean different things. The real shape
is a decay with most of its mass in the first five days and **10% of majority
crossings arriving only on the day of onset itself** — a lead ladder 6 cannot
express, because it has no rung there.

### The envelope is a function of how many runs you fetched

This is the one published finding the ladder moves, and it moves it a long way.
Peak forecast over peak observed, by rarity:

| rarity | ladder 6 | full ladder | % too small, ladder 6 | % too small, full |
|---|---|---|---|---|
| RP2 | 1.57 | **1.91** | 32% | 24% |
| RP5 | 1.29 | **1.55** | 38% | 31% |
| RP10 | 1.19 | **1.40** | 42% | 34% |
| RP25 | 1.14 | **1.32** | 42% | 36% |
| RP50 | 0.93 | **1.02** | 54% | 49% |
| RP100 | 0.78 | **0.88** | 63% | 54% |

The shape survives — overshoot ordinary floods, undershoot rare ones — but the
crossover moves from between RP25 and RP50 to between RP50 and RP100, and the
worst case rises from 0.78 to 0.88. Event by event the full ladder's envelope is
**1.079× ladder 6's at the median**, higher in 60.8% of events, identical in
39.2%, lower in none.

The reason is mechanical. The envelope is a maximum over runs, so it can only
grow with more runs, and the growth is not concentrated anywhere — the init that
supplies the peak is spread almost uniformly across leads:

| lead supplying the peak | −2 | −1 | 0 | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | 11 | 12 | 13 | 14 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| full ladder | 0.7% | 1.1% | 2.8% | 5.4% | 7.0% | 7.5% | 8.0% | 8.4% | 8.1% | 7.9% | 8.3% | 7.1% | 5.9% | 6.2% | 6.4% | 5.3% | 3.9% |

No lead contributes more than 8.4%. It is a max-of-N effect, nothing more.

**Two consequences.** First, an envelope figure is only comparable to another
envelope figure from the same number of runs; it must always be quoted with its
run count. Second, the five-ladder experiment reported the envelope stable at
1.000 down to three rungs — and that was true, but it was stability measured
*against ladder 6*, which was itself 7.9% low. A sub-ladder study cannot detect
a bias it shares with its own reference.

### Everything else holds

**Per-run metrics are identical to four decimals** at every shared lead, as they
must be — the same run scored twice:

| lead | n | β, ladder 6 | β, full | r, ladder 6 | r, full |
|---|---|---|---|---|---|
| 1 | 21,785 | 0.3355 | 0.3355 | 0.5521 | 0.5521 |
| 3 | 21,761 | 0.2959 | 0.2959 | 0.5040 | 0.5040 |
| 5 | 21,712 | 0.2376 | 0.2376 | 0.4417 | 0.4417 |
| 7 | 21,674 | 0.1972 | 0.1972 | 0.3557 | 0.3557 |
| 10 | 21,578 | 0.1664 | 0.1664 | 0.2574 | 0.2574 |
| 14 | 21,351 | 0.2000 | 0.2000 | 0.1712 | 0.1712 |

**The blame split holds.** At lead ≤ 3 the full ladder gives forecast β 0.341
against retrospective β 0.469 over 131,234 runs — a **70%** shortfall share,
against ladder 6's 73% over 44,161 runs. Both ratios say the same thing: roughly
seven-tenths of the forecast's shortfall is already there with the rainfall right.

**The full-lead curve, nothing interpolated.** Every value below is a measured
lead, not a rung:

| lead | runs | β | β, retro | r | KGE | median CRPS | median CRPSS |
|---|---|---|---|---|---|---|---|
| 0 | 21,838 | 0.339 | 0.454 | 0.563 | −0.131 | 9.8 | −0.120 |
| 1 | 21,837 | 0.335 | 0.435 | 0.552 | −0.124 | 9.6 | −0.067 |
| 2 | 21,799 | 0.317 | 0.428 | 0.524 | −0.128 | 9.8 | −0.048 |
| 3 | 21,777 | 0.296 | 0.423 | 0.504 | −0.136 | 9.9 | −0.040 |
| 4 | 21,745 | 0.264 | 0.418 | 0.475 | −0.149 | 10.3 | −0.041 |
| 5 | 21,726 | 0.238 | 0.413 | 0.442 | −0.167 | 10.5 | −0.047 |
| 6 | 21,713 | 0.216 | 0.412 | 0.409 | −0.203 | 10.8 | −0.053 |
| 7 | 21,685 | 0.197 | 0.409 | 0.356 | −0.244 | 11.1 | −0.062 |
| 8 | 21,638 | 0.184 | 0.408 | 0.319 | −0.281 | 11.2 | −0.073 |
| 9 | 21,618 | 0.173 | 0.406 | 0.285 | −0.312 | 11.3 | −0.085 |
| 10 | 21,592 | 0.166 | 0.406 | 0.257 | −0.339 | 11.4 | −0.097 |
| 11 | 21,534 | 0.163 | 0.404 | 0.226 | −0.366 | 11.4 | −0.107 |
| 12 | 21,504 | 0.166 | 0.401 | 0.199 | −0.381 | 11.5 | −0.114 |
| 13 | 21,483 | 0.174 | 0.384 | 0.176 | −0.393 | 11.4 | −0.121 |
| 14 | 21,463 | 0.200 | 0.362 | 0.171 | −0.384 | 10.9 | −0.126 |

β decays monotonically from 0.339 to a floor of 0.163 at lead 11 and then turns
back up to 0.200; r decays cleanly throughout, 0.563 to 0.171; the control's β
barely moves, 0.454 to 0.362, because it never had a lead time to lose. **Median
CRPSS is negative at every lead** — worst at lead 0 and lead 14, least bad at
lead 3 — so against a seasonal climatological reference the ensemble is behind
the calendar more often than not, everywhere.

Read the β up-turn and the CRPSS shape with the window in mind, not as skill: a
lead-0 run's window is all flood, a lead-14 run's is almost all the days before
it. The curve mixes lead time with which part of the event the window covers.

### RPSS stops being half-missing

The largest coverage change, and it was not predicted. RPSS had a value in
**62.0%** of lead slots on ladder 6 and has one in **98.9%** on the full ladder:

| | ladder 6 | full ladder |
|---|---|---|
| lead slots | 328,200 | 328,095 |
| RPS has a value | 317,496 (96.7%) | 326,058 (99.4%) |
| RPSS has a value | 203,476 (62.0%) | **324,647 (98.9%)** |
| — blank: no RPS | 10,704 | 2,037 |
| — blank: nothing crossed a threshold | 114,006 | 1,351 |
| — blank: degenerate reference | 14 | 60 |

The cause is the bucket, not the metric. A lead-*L* bucket holds one day from
each run — the day *L* ahead of that run's init — so six rungs give it about six
days and seventeen give it about seventeen. With six days a window often contains
no threshold crossing at all, the climatological reference is right by default,
and the skill ratio is undefined. With seventeen that almost never happens.

So **ladder 6's RPSS was computed on a biased 62% of its slots** — specifically,
the 62% with the most action in them. The full ladder's RPSS is the one to use.

### The other coverage figures fall, and that is also the ladder

| | ladder 6 | full ladder |
|---|---|---|
| runs | 130,701 | 369,308 |
| peak timing has a value | 109,097 (83.5%) | 287,128 (77.7%) |
| threshold crossing has a value | 12,652 (9.7%) | 31,770 (8.6%) |

These move the other way, because the inits the full ladder adds include runs
issued at and after onset — 47,500 of them start after the observed peak, against
6,929 on ladder 6. The counts still rise (crossings 2.51×, against 2.83× more
runs), so neither is a data gap that more fetching closes. The crossing figure is
the low centre in another form: in roughly five runs out of six the forecast never
reaches flood stage, so there is no crossing time to difference.

## Reforecasts every 4 days — what a sparse calendar grid costs, 2026-11-30

This is not the ladder question asked again. A *ladder* picks lead times relative
to each flood, so every event gets the same rungs. A *cadence* is a fixed grid on
the calendar: inits land on whatever dates the grid says, and each flood's lead
times fall out of where its onset happens to sit. `assemble --cadence N [--offset K]`
keeps only every Nth calendar day, continuation inits included, because a real
reforecast programme would not run one off-grid.

Run: `--cadence 4 --offset 0`, scored against the daily full ladder on the *same*
21,873 events. 369,308 runs became 92,285 — 16.88 inits per flood down to 4.22.
No event was lost: with a 17-day span every flood still catches at least three
inits. Each lead is held by 24.1–26.2% of events, so the grid phase is close to
uniform, as it should be.

### What survives untouched

Everything scored on one run against its own days.

| | daily | every 4th day |
|---|---|---|
| forecast β, lead ≤ 3 | 0.341 | 0.341 |
| retrospective β, lead ≤ 3 | 0.469 | 0.472 |
| forecast is the lower of the two | 66% | 66% |
| median absolute peak-timing error | 48 h | 48 h |

Per-lead β agrees to ±0.02 with no systematic sign (8 leads low, 7 high); r to
±0.035, likewise unsigned. A two-sample test on mean β at lead ≤ 3 gives z = 0.34.
**The central finding of this evaluation — the model runs ~3.5× low in flood
windows, and most of that is there with perfect rainfall — is completely
indifferent to a 4-day cadence.** So is the blame split.

### What a 4-day grid costs

**Warning rate, the biggest loss.** Every warn rate is a floor, and the floor
drops with cadence because a crossing has to be *caught* by an init.

| level | daily | every 4th day | points lost | share of warnings lost |
|---|---|---|---|---|
| RP2 | 90.8% | 84.8% | 6.0 | 6.6% |
| RP5 | 81.7% | 70.5% | 11.2 | 13.7% |
| RP10 | 74.4% | 60.9% | 13.6 | 18.3% |
| RP25 | 64.9% | 49.6% | 15.3 | 23.6% |
| RP50 | 57.8% | 42.6% | 15.2 | 26.3% |
| RP100 | 51.5% | 36.9% | 14.6 | 28.3% |

The relative loss rises monotonically with rarity: a 2-year flood is forecast
over and over and some init will catch it, a 100-year crossing appears in few
runs and three days in four now throw those away. Nothing crossed in the sparse
run that did not cross in the daily one — the check is exact, 0 of 131,238.

**Warning time.** For floods still warned in both, the median first-majority lead
drops one day at every level, and the mean loss is 0.98–1.52 days — about the
1.5 days a uniform 0–3 day phase offset predicts. Half to two-thirds of floods
get their warning later; the rest land on the same day by luck. On top of that,
31% of RP100 majority warnings (1,021 → 702) disappear altogether.

**Peak size.** `peakForecast` is a maximum over runs, so a quarter of the runs
means a smaller maximum: the envelope falls to 0.80–0.85× of its daily value,
lower in 74–78% of floods and higher in none. The published 1.91 → 0.88 across
rarity becomes 1.45 → 0.72, and the overshoot/undershoot crossover moves from
between RP50 and RP100 to between RP25 and RP50. This repeats the ladder-6
lesson exactly: **never quote an envelope figure without its init count.**

**RPSS coverage collapses, 98.9% → 11.5% — but NOT for the reason it first
looks like, and this one is a scorer defect, not a property of a sparse archive.**

The obvious story is that a lead bucket holding ~4 days rarely contains a
threshold crossing, so the climatological reference is right by default and the
score is undefined. That story is wrong. Checked on 2026-11-30:

| grid phase | runs/event | buckets WITH an observed exceedance | buckets that scored |
|---|---|---|---|
| 0 | 3.97 | 52.3% | **0.0%** |
| 1 | 3.97 | 51.6% | **0.2%** |
| 2 | 4.97 | 53.1% | 50.3% |
| 3 | 4.00 | 48.2% | **1.9%** |

Half the buckets in phases 0, 1 and 3 *do* contain an observed exceedance and
still produce no RPSS. On the daily run all four phases score 98.7–99.1%, so
nothing about these events is special. Only phase 2 — the one whose kept leads
span −2 to 14 and so gets five runs instead of four — scores at all.

So `rpsByLead` is failing on buckets whose days are an irregular comb rather
than a contiguous run, most likely because the categorical climatological
reference cannot be formed on those days. **The 4-periodic comb in the published
coverage figure is that failure, not the init grid beating against the flood
window.** Until it is traced, no RPSS number from a sparse-cadence run means
anything, and the figure should not be quoted as the cost of a 4-day cadence.
Everything else in this section was checked against a paired daily control and
stands.

TODO: trace it in `src/lib/metrics/rps.ts` — `categoricalReference` and the
`rpsClim` path — and re-measure. Note the app itself never hits this, because
the app always has consecutive daily inits.

**Contained, 2026-11-30.** The defect is confined to the horizon-bucket path.
`floodWindowScores` scores each run over its own *consecutive* days rather than
an irregular comb drawn from many runs, and after the re-score its RPSS coverage
is **100.0% on the daily run and 100.0% on the 4-day run alike** — the pathology
does not reach it. So the cadence question has a usable categorical skill score
again, and the bucket-path bug, while still real, no longer blocks any
conclusion here.

**Per-lead CRPS looks 5–13% better than it is**, at every one of the 15 leads —
too consistent to be noise. An event's per-lead value is a *mean over its own
runs*, and the within-event spread is violently right-skewed: a bucket that
happens to contain the flood peak is enormous, one that misses it is small. The
mean of 4 skewed draws has a lower median than the mean of 17. Within the sparse
run itself, buckets built from 5 runs score 11.0 against 9.3 for buckets built
from 4 — the same effect, one run apart. So a per-lead error number is only
comparable between archives of the same cadence.

### The real risk: phase is shared, not drawn per event

The 21,873 floods sit on only 835 distinct onset days — 26 events per day, and
the largest single day carries 376. A fixed calendar grid gives every gauge in
one weather system the *same* phase. So the effective number of independent
phase draws is a few hundred, not twenty thousand, and anything dominated by a
handful of large events (the mean of a skewed quantity, the rarest floods) is a
coin flip on which side of the grid those days fell. The event-count phase split
is near-even (5288/5377/5501/5707), but that is counting events, not weighting
them.

`--offset` exists for this: running K = 0..3 and comparing is the only way to see
how much of an answer is the grid's landing place rather than the model. That has
not been done yet.

### The statistic that is immune, and why

`peakMedian` was added to `perRun` on 2026-11-30 for exactly this: the highest
flow the *ensemble median* reaches inside one named run. Paired on (flood, lead)
between the daily and the 4-day archive it is **identical to four decimal places
at every lead and every rarity** — diff 0.0000, not "close".

That is the whole rule, stated once. A statistic that is a property of *one run*
gives the same answer on any schedule; a sparser schedule buys you fewer samples
of it, nothing else. A statistic that is a *maximum or an any-of over runs*
— warn rate, envelope, warning time — is a function of how many runs you fetched
and changes when the schedule changes. Pick the first kind and the cadence
question goes away.

### What to do with this

Four days is the right economy for *everything about shape*: bias, correlation,
KGE, NSE, peak timing, the forecast-vs-retrospective split. It is the wrong
economy for *everything about detection*: warn rate, warning time, envelope,
RPSS. If the reforecast programme has to be sparse, the honest move is to say so
in the units — report detection numbers as "floors at a 4-day cadence" and never
compare them with a daily archive's.

## Question 2 re-stated on the ensemble centre, 2026-11-30

The published envelope — highest member in any run, over the gauged peak — is the
most generous reading available, and the ladder work showed it is also the one
that moves with the fetch schedule. `peakMedian` per run now gives the other two
readings. On the same floods:

| rarity | top member, any run | median member, any run | median member at lead 1 | too small at lead 1 |
|---|---|---|---|---|
| RP2 | 1.92× | 0.45× | 0.32× | 86% |
| RP5 | 1.55× | 0.40× | 0.30× | 89% |
| RP10 | 1.40× | 0.38× | 0.29× | 90% |
| RP25 | 1.32× | 0.37× | 0.27× | 93% |
| RP50 | 1.02× | 0.31× | 0.23× | 96% |
| RP100 | 0.88× | 0.28× | 0.19× | 96% |

The top-member reading says the ensemble overshoots ordinary floods and
undershoots extreme ones, crossing 1.0 between RP50 and RP100. **The centre of
the ensemble never crosses 1.0 at all.** One day before an ordinary flood it
reaches 32% of the peak that arrives; one day before a 100-year flood, 19%. By
lead 7 the centre is at 16% and 4%.

So the familiar "overshoots the small ones" shape is entirely an artefact of
reading the top of a wide ensemble. It is the same finding as the low β, said in
peak flow instead of mean flow, and said without a maximum over runs in it.

Both are now on the dashboard side by side, because the top-member reading is the
one other people will quote and it needs its companion next to it.

## Two event return periods, and the metric that silently picks one, 2026-11-30

Stage 1 assigns each event an `rp_class` when it finds it. The scorer calls
`src/lib`'s `determineEventReturnPeriod(observed, obsRp)` and gets its own
`eventRp`. **They disagree, always in one direction:**

| stage 1 rp_class | events | disagree | scorer says rarer | scorer says commoner |
|---|---|---|---|---|
| RP2 | 15,356 | 7.4% | 1,132 | 0 |
| RP5 | 3,288 | 4.2% | 139 | 0 |
| RP10 | 1,910 | 1.6% | 30 | 1 |
| RP25 | 590 | 2.2% | 13 | 0 |
| RP50 | 295 | 0.3% | 1 | 0 |
| RP100 | 434 | 0.0% | 0 | 0 |

`computeThresholdCrossing` is called with `level = eventRp || 2`, so for those
1,315 events the per-run crossing metric is tested against a *different and
rarer* level than the one the event is filed under. Nothing says so downstream:
`crossedObs` and `crossedFcst` look like a fixed-level test and are not.

This was found on 2026-11-30 while answering a reader's entirely correct
objection: if an event is defined by the gauge crossing RP2, why is `crossedObs`
only ~95% at leads where the flood day is certainly inside the run window?
It should be 100%, and once the mixed levels are separated out it is:

| | lead −2 | −1 | 0 | 1–13 | 14 |
|---|---|---|---|---|---|
| gauge crossed, all RP2-class events | 31.6% | 44.7% | 95.3% | ~95% | 95.4% |
| gauge crossed, only those tested at RP2 | 30.5% | 45.0% | 99.8% | **100.0%** | 99.7% |

The negative leads are real and not a defect: those runs are issued *after* onset,
so their 15 days can begin after the water has gone.

The scorer's own reading is probably the better one — it is measured from the
record rather than from the event-detection pass, and it is `src/lib`'s, which is
what this evaluation exists to test. **Do not "fix" it.** But every per-run
crossing figure must either say which level it used or be restricted to
`eventRp == rp_class`, and the corrected median-member curve is 23.1% at lead 1
falling to 4.7% at lead 14.

TODO: find out why stage 1 and `determineEventReturnPeriod` differ at all. Most
likely the observed series handed to the scorer spans the event window plus
tolerance, so a second, larger spike inside that window raises the level.

### And the forecast is not judged against the gauge's level at all

`computeThresholdCrossing(forecast, observed, obsThreshold, simThreshold)` is a
**dual-threshold** test. `crossedObs` uses the gauge's fitted RP flow;
`crossedFcst` uses `simRp[level]` — the same return period fitted from the
*model's own retrospective*. Each series is judged against its own climatology.
That is the GEOGLOWS method and the notebook's, so it stays, but it means
`crossedFcst` has never been a test against the gauge's flood level and no chart
should say it is.

The two thresholds are far apart. Across 29,438 gauge-events, sim RP2 / obs RP2
has a median of **0.781**, p10 0.27 and p90 3.17, and the model's is the lower at
60.5% of gauges. So the dual-threshold test is the more generous one at most
gauges — which is the low-centre finding again, this time as a *moving goalpost*.

Median member clearing the 2-year level, RP2-class events with `eventRp == 2`:

| lead | 0 | 1 | 3 | 5 | 7 | 10 | 14 |
|---|---|---|---|---|---|---|---|
| vs the **model's** RP2 (reported) | 20.4% | 23.1% | 18.5% | 12.1% | 8.2% | 5.4% | 4.7% |
| vs the **gauge's** RP2 | 16.4% | 17.9% | 15.8% | 12.5% | 10.1% | 8.0% | 6.9% |

**They cross at about lead 5.** The reported curve falls by 4.9× across the
window; against the gauge's own level it falls by 2.6×. So the threshold choice
changes the apparent *shape* of skill decay, not merely its level, and any
statement of the form "skill collapses after a week" has to say which threshold
it used.

Verified by proxy: `peakMedian >= simRp2` reproduces the reported `crossedFcst`
on 99.97% of 211,244 runs, which is what licenses re-running the test against the
other threshold without re-scoring.

## Audit, 2026-11-30

A full pass over the pipeline, the numbers and the prose, prompted by two reader
objections that both turned out to be right. What follows is everything checked
and everything found, including what was clean.

### Clean

* **Gumbel.** `_rp_expr` is `-ln(-ln(1-1/rp))*s*0.7797 + mu - 0.45*s`, character
  for character the app's `src/lib/gumbel.ts`, and both use POPULATION stdev
  (`stddev_pop`; the app divides by `maxima.length`). Textbook method of moments:
  beta = s*sqrt(6)/pi = 0.7797s, mu = mean - 0.5772*beta = mean - 0.45s.
* **The 3-hourly slot mask.** The 280-slot axis is hourly 0-240 h then 3-hourly
  to 357 h; the 51 members fill every third hourly slot plus all 39 of the far
  region. `ENS_SLOTS` picks exactly those 120, which land on a uniform 3-hourly
  grid, so `daily()`'s reshape to 15x8 really is 15 calendar days of 8 steps.
* **Structural invariants**, over all 21,873 events: `runsUsed == len(perRun)`
  with zero exceptions; `perLead` is 15 long every time; `levels` is 6 long every
  time; `sum(runsUsed) == 369,308 ==` the planned reach-init count.
* **Headline numbers** recomputed from `scores.ndjson` with no reuse of the
  exporter: 21,873 events / 10,610 gauges / 10,301 rivers / 36 countries /
  369,308 runs, and warn rates 90.8 / 81.7 / 74.4 / 64.9 / 57.8 / 51.5. All match
  what is published.
* **The retrospective is paired correctly.** `onRunDays` restricts it to each
  run's own days before scoring, so `retroBeta` and `kgeBeta` are two numbers
  about the same 15 days against the same gauge readings.
* **The blame-share arithmetic.** log(0.469)/log(0.341) = 0.703, so "70% of the
  shortfall" is what the stated ratio-scale definition gives.

### Found: the observed series handed to the scorer is 16 days too wide

`write_observed` pads each event by `MAX_LEAD_DAYS + OBS_PAD_DAYS` = 16 days on
each side, and it must: a run issued 14 days before onset needs observations
going back that far to pair against. Measured span is 35.7 days on average
against an event-plus-padding expectation of 8.2, and up to 795 days.

That series is then also passed to `determineEventReturnPeriod`, which takes the
**maximum over everything it is given** and calls that the event's return period.
So a separate, larger flood sitting within a fortnight of this one silently
reclassifies it. Measured: for 3,894 of the 20,303 RP2-class events the padded
window holds a bigger flow than the event's own peak, and for 1,633 that flow
reaches RP5 or higher. Among scored events, **1,315 get an `eventRp` rarer than
their `rp_class`, and not one gets a commoner one** — 7.4% of RP2 events, 4.2% of
RP5, under 2.5% of the rest.

Blast radius, in order of severity:
1. `level = eventRp || 2` sets the threshold for `computeThresholdCrossing`, so
   those runs are judged against a rarer level than the event is filed under.
   This is what made the gauge's own crossing rate read 95% instead of 100%.
2. `validCategories(eventRp)` sets the CSI category set, so 1,315 events are
   scored in categories they never reached. Checked: it does **not** move the
   published medians, which are 0.0000 for every category above 2-year with or
   without them, and 0.0122 against 0.0115 for the 2-year row.
3. `orderedThresholds(obsRp, eventRp)` sets the RPS category set. Not quantified.

This is a harness defect, not an app bug: `determineEventReturnPeriod` is given
"the event" by its caller in `MetricsTab`, and the harness hands it the event
plus a month.

**Fixed and re-scored, 2026-11-30.** `onDays(observed, e.startDay, e.endDay)`
clips the series before the call; everything that pairs by date still gets the
padded array. Clipping reproduces stage 1 exactly, because a day inside the
window that dipped below RP2 cannot raise a maximum it sits beneath. After the
re-score **21,872 of 21,873 events have `eventRp == rp_class`**, the one
exception being a boundary tie (stage 1 tests `peak > rp`, `src/lib` tests
`maxFlow >= rp`). The gauge's own crossing rate at leads 0-14 is now 100%.

### Found: two labels that did not match the code

Both were on charts, both said something the code does not do, and both were
corrected on 2026-11-30.

* **`crossedFcst` is not a test against the gauge's flood level.**
  `computeThresholdCrossing` is dual-threshold: the gauge against `obsRp`, the
  forecast against `simRp` — the same return period fitted from the model's own
  retrospective. Median sim/obs ratio is 0.781 and the model's is lower at 60.5%
  of gauges, so it is the more generous test for most. Judged against the gauge's
  own level the median member clears RP2 in 17.9% of one-day runs rather than
  23.1%, and 6.9% at fourteen days rather than 4.7% — the curves cross near lead
  5, so the threshold choice changes the apparent shape of decay, not just its
  level.
* **The exceedance grid's x axis is a forecast horizon, not a lead before
  onset.** `medianByLead` buckets by `ceil((day - init)/1d)`, so every run
  contributes to every column it reaches; and its levels are `simRp`, the model's
  own. The page now says both.

### Found: a docstring that was simply wrong

`s7_retro`'s header claimed the retrospective's daily mean "is how stage 4
aggregates the forecast". Stage 5 uses the daily MEDIAN. Measured on 2.1 M
day-cells: mean/median is 1.0022 overall but **0.99978 in the top 1% of flows**,
p90 1.0044 — at flood flows the two agree to 0.02%, so the blame split is not an
artefact of the mismatch. Docstring corrected, measurement recorded in it.

### Still open

* `rpsByLead` fails on irregular init grids — see the cadence section above.
* The `eventRp` padding fix, above, is identified but not applied.
* Why stage 1 and `determineEventReturnPeriod` disagree is now fully explained,
  so the earlier TODO is closed.
* The two cadence defects the user deferred are untouched.

## Skill on the lead axis people actually read, 2026-11-30

Every probabilistic score in this evaluation lived on the wrong axis, and over
the wrong days, until today.

`reorganizeByLead` keys its buckets by `ceil((day − init)/24h)` — the **horizon
inside a run**, not how far before the flood the run went out. Bucket 1 holds
the day after init for every run alike, whether it was issued one day before
onset or fourteen. And `computeCrpsByLead` pairs against the whole stored
series, which is the flood **plus the 16 quiet days either side** that the
lead-14 runs need to have something to pair with. So the published per-lead CRPS
and CRPSS answered "how good is the ensemble this far into a run, in the
neighbourhood of a flood" — a fair question, and not the one anyone reads off an
axis labelled "days ahead".

`floodWindowScores` in `score.ts` now answers the other one. One value per RUN,
over `[startDay − tolerance, endDay + tolerance]` only, built from the same
`src/lib` kernels the bucket versions call internally — `crpsTimestep`,
`climatologyCrpsAt`, `categoryOf`, `rpsOne` — with `rpsByLead`'s own guards on
the reference. Keyed to `leadDays`, so the x axis means days before onset.

### The conclusion it reverses

| days ahead | 0 | 1 | 2 | 3 | 4 | 5 | 6 | 8 | 10 | 14 |
|---|---|---|---|---|---|---|---|---|---|---|
| CRPS (m³/s) | 22.8 | 20.2 | 17.7 | 17.8 | 18.2 | 18.4 | 18.8 | 19.7 | 20.5 | 21.2 |
| **CRPSS** | +0.023 | **+0.037** | +0.028 | +0.027 | +0.022 | +0.008 | −0.008 | −0.036 | −0.066 | −0.091 |
| RPSS | −0.011 | −0.006 | −0.004 | −0.003 | −0.002 | −0.002 | −0.003 | −0.004 | −0.006 | −0.008 |

**The forecast beats the seasonal baseline on the flood itself, out to five
days.** It crosses zero between lead 5 and lead 6 and falls away from there.
The horizon-axis version was negative at every lead (−0.120 at h = 0, −0.067 at
h = 1), and docs/04 said so in several places. That was the padded window and
the mixed axis, not the model.

RPSS stays marginally negative throughout, so the *categorical* forecast still
adds nothing against climatology even on the flood. CRPSS and RPSS disagreeing
is not a contradiction: CRPS rewards getting the distribution of flow right,
RPS only rewards getting the flood-category right, and the low centre means the
ensemble rarely puts enough probability above a threshold to win that one.

Coverage is 100% at every lead from 0 to 14. The 7.0% of runs with no RPSS are
the negative-lead and continuation inits, whose windows can miss the flood
entirely — exactly as they should.

### What a 4-day cadence costs, stated properly

The earlier cadence section framed the cost as lost samples. That was the wrong
frame. The real cost is **staleness**: if inits land every 4 days, then on the
day you must decide — L days before the flood — the newest run you hold was
issued up to 3 days earlier, so your "L-day forecast" is really an (L + age)-day
forecast. For onset ordinal O, `age = (O − L) mod 4` and `effective lead =
L + age`, computed exactly per event. Measured age split: 24.9 / 25.0 / 25.0 /
25.1 — uniform, despite the onset clustering.

This needs no second fetch. The daily ladder already holds every effective lead,
so the operational 4-day curve is a re-index of it.

| nominal lead | 0 | 1 | 2 | 3 | 4 | 5 | 7 | 10 |
|---|---|---|---|---|---|---|---|---|
| CRPSS, daily | +0.023 | +0.037 | +0.028 | +0.027 | +0.022 | +0.008 | −0.023 | −0.066 |
| CRPSS, every 4th day | +0.026 | +0.026 | +0.019 | +0.007 | −0.004 | −0.017 | −0.042 | −0.074 |
| centre ÷ real peak, daily | 0.286 | 0.308 | 0.288 | 0.261 | 0.220 | 0.187 | 0.137 | 0.102 |
| centre ÷ real peak, 4-day | 0.286 | 0.269 | 0.238 | 0.207 | 0.175 | 0.151 | 0.116 | 0.093 |
| median member crosses, daily | 19.0% | 21.0% | 18.5% | 16.2% | 12.9% | 10.2% | 7.1% | 4.9% |
| median member crosses, 4-day | 19.1% | 17.7% | 14.7% | 12.2% | 9.7% | 8.1% | 5.8% | 4.6% |

**Two days of usable lead, and about a fifth of the ensemble centre's reach.**
The zero crossing moves from between 5 and 6 days to between 3 and 4. The reach
loss peaks at lead 3 (−20.7%) and shrinks at both ends — at lead 0 there is
nothing to lose, and by lead 10 the centre is so low that ageing it changes
little.

That is the number to quote when deciding a reforecast schedule, not the warn
rate. It is also a far smaller headline loss than the 28% of RP100 warnings the
sample-size framing produced, because that figure was measuring a max-over-runs
artefact as much as anything operational.

### Ladder length

The user does not need leads past 10. Capping there costs 132,611 of 162,848
chunk-dates — **2,002 GB and ~7.4 h against 2,458 GB and 9.14 h**, an 18.6%
saving. Sublinear in rungs because a date is paid for once however many reaches
want it: dropping leads 11–14 removes 23.5% of the reach-inits but only 18.6% of
the fetch.

## What this evaluation cannot answer

Worth stating so the results are not over-read:

- **It is conditioned on observed exceedances.** Every event here is a flood the
  gauge saw. False alarms — the model forecasting a flood that did not happen — are
  outside the event set entirely, so nothing here measures them.
- **Coverage is Western-heavy.** 36 countries at the ≥20 floor, USA ~32%. 61
  countries have assigned gauges but zero in-window discharge, including IND, CHN,
  JPN, BGD, IDN, PHL. No filter change reaches them; the providers need re-fetching.
- **Peak timing is capped at 24 h** by the daily gauge record, whatever the forecast
  cadence.
- **Warning time is quantised on a sparse ladder** — a median lead reports which
  rung the crossing fell on, and the same events read 3.0 d or 1.0 d depending only
  on whether the ladder has a rung at 3. The full ladder removes this, and its
  numbers are the ones to quote. Anything still sourced from the six-rung run
  carries the quantisation and a warn rate that is a floor.
- **An envelope figure is not portable.** Peak forecast over peak observed is a
  maximum over runs, so it rises with the number of inits fetched and means nothing
  without one. Six rungs give 0.78 at RP100, seventeen give 0.88, on the same events.
- **The last month has no observations.** Gauge data ends 2026-10-23, forecasts run
  to the present.

## Evaluating on reforecasts, 2026-11-30

The cadence question was asked the wrong way round for two days. The
reforecasts will be produced every 4 days; the *operational* system still runs
daily. So nobody ever reads a stale run, and the staleness model above
(`scripts/.../operational_staleness.py`) answers a question nobody has. It is
kept because it is the right answer to a different question — what a forecaster
with a sparse feed would experience — but it is not the cost of this programme.

The real question is estimator bias: **measured on a quarter of the runs, do
the numbers come out the same?** Three samples of the same 21,873 events:
daily (369,308 runs), the 4-day calendar grid (92,285), and a random quarter of
the daily runs as a control (91,973). The control is there to separate "you
kept fewer runs" from "you kept runs on a regular grid".

### Per-run statistics survive; you lose precision, not accuracy

Does the daily median fall inside the sparse archive's own 95% bootstrap
interval, at each of leads 0–10?

| metric | agrees at | misses are |
|---|---|---|
| centre reach (peakMedian / real peak) | 11/11 | — |
| peak timing error | 11/11 | medians identical |
| KGE beta | 9/11 | < 0.02 |
| flood-window CRPSS | 9/11 | < 0.01 |
| KGE r | 7/11 | < 0.03 |
| NSE | 6/11 | up to 0.13 |
| flood-window RPSS | 5/11 | intervals ~0.001 wide — detectable, not meaningful |

Interval widths come out **1.7–2.6× the daily ones**, i.e. the expected √4 = 2.
That is the whole cost for this class: halve your precision, keep your answer.

Note the means are useless here. Mean flood CRPSS on the daily run is −0.60
where the median is +0.02 — CRPSS is unbounded below and the mean tracks a few
catastrophic runs. Every per-run comparison must be on medians.

### Max-over-runs statistics do not survive

| | daily | 4-day grid | random ¼ |
|---|---|---|---|
| warn rate, any member, RP2 | 87.7% | 80.3% | 77.7% |
| warn rate, any member, RP100 | 48.4% | 35.9% | 34.2% |
| envelope (max member / real peak) | 2.031 | 1.546 | 1.467 |

The grid lands where the random draw lands. **It is sample size, not calendar
structure.** These are maxima over however many runs exist, so they shrink with
the archive and cannot be compared across cadences.

*Consequence for the mixed archive.* The evaluation will pool a daily era
(~July 2024 on) with a 4-day reforecast era. Any max-over-runs statistic will
be higher in the daily era for no model reason at all. Before computing one,
thin the daily era onto the same 4-day grid, or report the two eras separately.

### The per-lead curve is four interleaved samples

On a fixed 4-day grid an event with onset day `O` has a run at lead `L` only
when `O ≡ L (mod 4)`. Verified on the sparse run:

- lead 0 holds 5,501 events, every one with `O ≡ 1 (mod 4)`
- leads 1, 2, 3 hold `O ≡ 2, 3, 0` — **zero overlap with lead 0**
- leads 0, 4 and 8 are the same 5,465 events

So a sparse archive does not give one sample measured at 11 leads. It gives
four disjoint event samples interleaved along the lead axis. Lead-to-lead
wiggles are sampling noise between different subsets of rivers, not model
behaviour, and this is the likely source of the alternating agreement misses in
NSE and RPSS above. Read such a curve in blocks of four, or compare only leads
sharing a phase (0/4/8, 1/5/9, …). This is a separate thing from the `rpsByLead`
comb defect, which is about irregular day-combs *within* a run's window — both
are phase effects, but they are not the same bug.

## Question 1 re-stated: how demanding is "the forecast warned"?

"Did any member ever reach the level" is the most generous test available — 52
members × ~17 runs per event is ~880 chances to touch a threshold once. The
ensemble median crossing is what a desk would act on. Against the gauge's own
Gumbel levels:

| level | any member ever | ens. median ever | median at lead ≤ 3 |
|---|---|---|---|
| 2 | 87.7% | **30.5%** | 25.9% |
| 5 | 76.8% | 17.1% | 14.0% |
| 10 | 69.0% | 12.7% | 10.3% |
| 25 | 60.2% | 9.2% | 7.4% |
| 50 | 53.9% | 7.5% | 5.9% |
| 100 | 48.5% | **6.3%** | 4.9% |

Against the model's own return periods (what geoglows compares against):
93.9 / 41.2 / 36.3 at RP2, and 60.7 / 4.8 / 4.0 at RP100.

Two things to carry forward. First, the headline "91% of events warned of a
2-year flood" was carrying an enormous amount of weight on the word *any*; on
the median it is 30.5%. Second, the two threshold conventions **cross over**:
the model's levels give a higher median-crossing rate at RP2 (41.2 vs 30.5,
expected, since the model's RP2 is 0.781× the gauge's) but a *lower* one at
RP100 (4.8 vs 6.3). That inversion is not yet traced — do not explain it until
it is.

## Dashboard audit, 2026-11-30

Audited the published page three ways: every chart hook and data source resolved
mechanically, every number checked against the run it came from, and the section
order read for sense. Six defects, all fixed (page now at version 17).

1. **A stale caveat that was also false.** Question 1 claimed stage 1 and the
   scorer disagreed on the event level for "1,132 of the 15,356 ordinary floods"
   and that *"those runs are excluded here"*. Both wrong since the eventRp fix:
   agreement is 21,872 of 21,873, and `export_all.py` builds `exceed_grid` over
   every event with no exclusion at all.
2. **Two numbers for one question.** The warn chart reads 90.8% at RP2 and the
   new table 87.7%. Different conventions: the chart uses the scorer's `levels[]`
   test against the MODEL's return periods, the table uses each GAUGE's fitted
   levels over every stored run. On model levels the table reads 93.9%, so the
   residual 90.8 vs 93.9 is the `levels[]` run filter — **untraced**, and the
   page now says so rather than implying the two reconcile.
3. **Three datasets registered with no `dash.loader`** (`warn_definitions`,
   `reforecast_impact`, `reforecast_agreement`) while the tables were hardcoded
   HTML duplicating the same numbers. Wired up; the lead-day table too. Zero
   static `<tbody>` left on the page.
4. Duplicate `<h2>` "Where the floods are" on two sections; the country one
   renamed.
5. The lead-day section sat after KGE and CSI although Question 4 anchors to it.
   Moved directly after Q4.
6. A redundant "Skill by forecast horizon" heading nested under "By forecast
   horizon".

Two things that looked broken and were not: the `mkey-*` map swatches are
registered in a `forEach` loop, and `blame`/`skill`/`coverage` are loader
aliases onto `blame_by_lead`/`skill_by_lead`/`country`.

### Four exported tables that nothing displayed

`rarity`, `duration`, `peak_timing` and `grade` were in the bundle and on no
chart. All four are now drawn, so **every exported table is displayed**:

* **`rarity` and `duration`** → new `#eventset` section after the map. 2-year
  floods are 70% of the set and only 434 reach RP100, so extreme-flood figures
  rest on a few hundred events. Half the set is a single day above the level.
* **`peak_timing`** → new `#timing` section after CSI. Steps rather than slopes
  because the observed record is daily. 24 h from lead 1 to 7, 48 h by lead 10,
  144 h by lead 14. **Lead 0 is 72 h, worse than leads 1-7** — probably the
  window-edge effect, not traced, not to be quoted as a model property.
* **`grade`** → into Question 3. **Beta does not climb with match grade.**
  `high` (80,082 runs, 61% of the total) is 0.311, below `medium` 0.374 and
  `flow` 0.448. Gauge-to-reach matching does not explain the volume shortfall.

## Does it do better on long floods? 2026-11-30

Yes for size, no for shape, and the split is clean. On ordinary 2-year floods
(rarity held fixed), runs issued within 3 days of onset:

| duration | runs | KGE beta | centre reach | KGE r | flood CRPSS | peak timing |
|---|---|---|---|---|---|---|
| 1 day | 36,868 | 0.323 | 0.254 | 0.542 | +0.0049 | 24 h |
| 2-3 d | 14,719 | 0.336 | 0.344 | 0.525 | -0.0008 | 24 h |
| 4-7 d | 6,192 | 0.364 | 0.424 | 0.385 | -0.0487 | 48 h |
| 8-30 d | 3,480 | 0.408 | 0.557 | 0.195 | -0.2175 | 72 h |

The ensemble centre **more than doubles** its reach on long floods while its
correlation with the observed shape **collapses** and it goes from level with
climatology to clearly beaten by it. The low-centre finding is predominantly a
short-flood finding.

### Two traps, both handled

1. **Duration tracks rarity.** 83.5% of one-day floods are 2-year events against
   46.1% of the 8-30 day ones, and median peak runs 41.6 -> 107.7 m3/s. Every
   per-run column above is restricted to the 2-year class.
2. **"Any member ever crossed" has more days to get lucky** on a long flood, so
   it rises mechanically (81.6% -> 85.9%). The per-run columns avoid it.

### It is duration, not river size

Holding rarity at 2-year and splitting into peak-magnitude quartiles, the
duration gradient survives inside every quartile:

* centre reach: q1 0.293 -> 0.632, q2 0.222 -> 0.392, q3 0.232 -> 0.457,
  q4 0.286 -> 0.620
* KGE r: 0.555 -> 0.151, 0.620 -> 0.158, 0.571 -> 0.179, 0.404 -> 0.264
* peak timing: 24 h -> 72 h in all four

And size does almost nothing at fixed duration: one-day floods reach 0.293 in
the smallest quarter of peaks and 0.286 in the largest.

**CRPSS is the exception that depends on both.** It falls with duration in every
quartile, but at fixed duration small rivers score far worse than big ones
(-0.0423 against +0.0341 on one-day floods). Do not quote a CRPSS level without
naming the river population it covers.

**Untraced.** Part of the peak-timing degradation is mechanical: a long flood has
a flatter peak, so the argmax day is poorly defined and a small error moves it a
long way. That does not explain the collapse in KGE r or CRPSS, which is not yet
traced. Scripts: `by_duration.py`, `dur_vs_size.py` in the session scratchpad.

## Stream order and Köppen climate, 2026-11-30

Asked: does performance depend on river size or on climate? Attributes built by
`build_attrs.py`: Strahler order from the cached GEOGLOWS v2 model table
(`.geoglows-cache/v2-model-table.parquet`, `LINKNO -> strmOrder`, joined on the
matched `river_id`; 131 of 14,089 gauges unmatched), and Köppen-Geiger sampled
at the gauge point from a local copy of the Beck et al. (2023) 1-km 1991–2020
Köppen-Geiger raster.

All per-run columns are ordinary 2-year floods at lead 0–3, the same basis as
the duration cut, so the three cuts read against one another.

### Stream order — the strongest divider measured so far

| order | events | runs | centre reach | KGE beta | KGE r | flood CRPSS | peak timing |
|---|---|---|---|---|---|---|---|
| 2 | 4,904 | 13,478 | 0.242 | 0.279 | 0.560 | −0.0266 | 24 h |
| 3 | 6,709 | 18,411 | 0.260 | 0.298 | 0.555 | +0.0110 | 24 h |
| 4 | 5,083 | 14,282 | 0.292 | 0.319 | 0.530 | +0.0217 | 24 h |
| 5 | 3,043 | 8,776 | 0.340 | 0.364 | 0.396 | −0.0257 | 48 h |
| 6 | 1,532 | 4,499 | 0.521 | 0.565 | 0.263 | −0.1217 | 72 h |
| 7+ | 602 | 1,813 | **0.667** | 0.653 | **0.268** | −0.1199 | 96 h |

Every step in centre reach has a non-overlapping 95% bootstrap interval
(B=2000, seeded 20261130). Same shape as the duration finding: volume up, shape
down.

**The warning split.** "Any member ever crossed" is flat at 81–85% across every
order; the ensemble median more than doubles, 22.1% → 46.8%. On headwaters the
warning lives entirely in the tail of the ensemble.

**Control — order against duration.** The order gradient survives inside every
duration bucket (one-day floods alone: 0.217 → 0.613) and the duration gradient
survives inside every order bucket (order-2 alone: 0.217 → 0.384). The two axes
are independent; neither is the other in disguise.

### Köppen — an interaction, not a main effect

The raw ranking (A 0.413 > B 0.398 > C 0.302 > D 0.250) is **largely stream
order relabelled**: median order is 5 for tropical and arid gauges against 3 for
temperate. Holding order fixed, centre reach fans out:

| order | A tropical | B arid | C temperate | D cold |
|---|---|---|---|---|
| 2 | 0.052 | 0.052 | 0.254 | 0.229 |
| 4 | 0.288 | 0.210 | 0.320 | 0.230 |
| 6 | 0.679 | 0.622 | 0.450 | 0.456 |
| 7+ | **0.987** | 0.906 | 0.583 | 0.433 |

Tropical multiplies 19× across the order range, temperate 2.3×, cold 1.9×.
**Climate sets the slope, not the level.** The thinnest cell, tropical order 2,
rests on 224 runs with a 95% interval of [0.044, 0.059] — real, not noise.

Cold (D) is weak nearly everywhere: lowest centre reach at five of six orders,
lowest "any member" warn rate at 75.6% against 91–92% for tropical and arid,
flood CRPSS −0.0712. Worst sub-class is **Dfa**, 0.120 centre reach and 0.098
beta across 843 gauges. Best are the Mediterranean classes, Csb 0.573 and Csa
0.548, both with positive flood CRPSS.

**Two limits.** Köppen is sampled at the gauge point, not averaged over the
contributing basin, and the point is least representative exactly where the
fan-out is widest. And the network is temperate-heavy: 14,244 C floods against
1,734 A, 1,126 B and 4,739 D; polar (26) is excluded throughout.

Scripts: `build_attrs.py`, `by_order_koppen.py`, `ok_counts.py`,
`export_ok.py`. Dashboard section `#terrain`.

## Would window-matched model return periods change anything? 2026-11-30

Asked: what if the model's return periods were fitted only on the dates the
gauge had data? **Measured. No.**

`rp_stageB.py` refetched `retrospective/daily.zarr` for all 13,371 scored
reaches — 35.3 GB in 7.6 min at 77 MB/s on 16 streams, zero block failures —
reduced each to one annual maximum per calendar year and kept only those
(1,163,277 rows). `rp_stageA.py` pulled the gauge's own year set from the gauge
DuckDB (629,777 gauge-years; 89.4% hold 350+ days). Gumbel-I was refitted on
exactly the calendar years each gauge has data in, on stage 1's convention.

**Control first:** refitting on all 87 model years reproduces the published
`gumbel_daily` store to 0.2% at RP2 and 0.5% at RP100, with 92.5% of reaches
inside 2%. The convention matches, so everything below is a window effect.

| level | threshold ratio | any member | ens median | median lead ≤3 | % flipped |
|---|---|---|---|---|---|
| RP2 | 1.0252 | 93.6 → 93.9 | 40.0 → **38.2** | 36.3 → 34.4 | 4.43 |
| RP10 | 1.0184 | 81.2 → 81.4 | 12.9 → 12.9 | 11.5 → 11.4 | 2.30 |
| RP100 | 1.0150 | 59.6 → 59.8 | 4.5 → 4.6 | 4.0 → 4.1 | 1.31 |

Largest move anywhere is 1.8 points. Flips nearly cancel: 680 lost against 287
gained at RP2, 251 against 252 at RP10.

The shift is largest where the record is long enough to differ from 1940–2026
but too short to cover it — 40–59-year records +4.3% at RP2, 60+ year records
+0.1%. By start date the peak is 1960–79 at +5.5%, pre-1960 at −0.2%.

**3,353 of 14,089 gauges (24%) cannot be refitted at all** — fewer than 20
overlapping calendar years — but they carry few scored floods: only 32 of
21,873 events.

Scripts: `rp_stageA.py` … `rp_stageD.py`, `export_rpwindow.py`. Dashboard
section `#rpwindow`.

## Metric coverage corrected, 2026-11-30

The user pointed out that tables headed "every metric" showed six columns and
omitted CSI, POD and rank correlation. Both parts answered:

- **Rank correlation is not computed anywhere in the pipeline.** KGE's r is
  Pearson throughout; there is no Spearman or Kendall in `score.ts` or
  `src/lib/`. A real gap, recorded rather than papered over.
- **CSI/POD/FAR exist** but on the lead-bucket axis (forecast horizon), not the
  days-before-onset axis the per-run block uses. They are now in all three cuts,
  labelled by axis, and reported as **means plus the share of events with any
  hit** — their median is 0 in several buckets because they are zero-inflated.
- **KGE gamma, NSE and flood RPSS** added to all three cuts. NSE degrades
  sharply with both axes: −0.44 (1-day) to −25.6 (8–30 d), −0.56 (order 2) to
  −5.92 (order 7+). Gamma crosses 1.0 — under-dispersed on short floods,
  over-dispersed on long ones (0.744 → 2.229).
- **Peak timing now carries three numbers.** The gauge record is daily so the
  median is always a multiple of 24 h; the mean (63–98 h) and the within-24-hour
  share (50.1% → 18.6% across stream order) carry the real signal.
- **Threshold crossing stays out** of the cuts: 9.5% coverage, because in
  302,073 of 369,308 runs the forecast never crossed at all.

A striking pattern falls out: POD drops 0.222 → 0.107 with stream order and the
share of floods with any hit at all drops 75.3% → 35.5%. On big rivers, where
centre reach is best, the day-by-day hit rate is worst.

Script: `export_full_cuts.py`.

## The exceedance grid, rebuilt — and what the flood window costs, 2026-11-30

The user said the grid was confusing and unhelpful "because it doesn't show
what the floods should have been". Correct: every cell was a share of **all**
21,873 floods regardless of what each flood actually was. Only 434 floods were
ever 100-year events, so "4% reached RP100" could have been a near-perfect hit
rate or a mass of false alarms and the chart could not distinguish them.

### The grid, with the right denominator

Now a hit rate: of the floods that really were at or above level L, the share
whose ensemble median also reached L at that horizon.

| level | n | h0 | h1 | h2 | h4 | h5 | h10 | h14 |
|---|---|---|---|---|---|---|---|---|
| RP2 | 21,873 | 25.9 | 29.1 | 27.3 | 21.4 | 17.2 | 5.9 | 4.1 |
| RP10 | 3,229 | 17.5 | 20.5 | 18.1 | 12.9 | 8.3 | 3.2 | 2.3 |
| RP50 | 729 | 16.7 | 18.1 | 15.2 | 9.3 | 4.1 | 2.2 | 1.6 |
| RP100 | 434 | 13.8 | 14.5 | 11.1 | 7.1 | 2.3 | 1.4 | 1.2 |

Two things the old grid could not say. **The hit rate falls as the flood gets
rarer** — 29.1% at RP2 against 14.5% at RP100, one day in. And there is a
**cliff between horizons 4 and 5 at the rare levels** (RP50 9.3 → 4.1, RP100
7.1 → 2.3) far sharper than the gentle decay at RP2. Untraced.

### The matrix the grid was missing

Observed class (gauge's Gumbel fit) against the highest level the ensemble
median reached inside the flood window, on the model's own levels. Row %:

| was | never | RP2 | RP5 | RP10 | RP25 | RP50 | RP100 | n |
|---|---|---|---|---|---|---|---|---|
| RP2 | 70.0 | **17.0** | 5.0 | 3.2 | 1.4 | 0.9 | 2.4 | 15,356 |
| RP10 | 42.2 | 24.1 | 11.0 | **8.2** | 3.4 | 2.7 | 8.4 | 1,910 |
| RP100 | 29.3 | 20.7 | 7.8 | 7.8 | 6.7 | 5.1 | **22.6** | 434 |

Overall: **62.9% never flagged, 9.1% under-called, 14.5% right, 13.5%
over-called.** The forecast over-calls almost as often as it gets the rarity
right, and 2.4% of ordinary 2-year floods (364) are called as 100-year events.
A 100-year flood goes entirely unflagged 29.3% of the time.

### Does a mistimed peak get scored as a miss?

The user's follow-up: the flood window is `[start − 2 d, end + 2 d]`, so a
one-day flood has a five-day window. If the model puts the crest four days
late it falls outside and the flood is scored as uncalled. The median's peak is
within 24 h only 46% of the time, so this is not rare.

Measurable without re-scoring: `medianMaxLevel` is clipped to the flood window
(timing-sensitive), `peakMedian` is the max over the run's whole horizon
(timing-free). Both are maxima over runs, so the gap is exactly the credit the
window withholds.

| peak timing error | floods | in window | anywhere | cost |
|---|---|---|---|---|
| ≤24 h | 10,288 | 36.5% | 38.1% | +1.6 |
| 25–48 h | 2,689 | 24.1% | 26.4% | +2.3 |
| 49–96 h | 3,067 | 19.1% | 22.2% | +3.1 |
| >96 h | 3,696 | 17.5% | 23.6% | **+6.1** |
| not measurable | 2,133 | 22.6% | 35.0% | **+12.4** |

The cost behaves exactly as the concern predicts, and is larger for short
floods whose window is narrowest: +4.4 points on one-day floods against +2.1 on
8–30 day ones.

**But it is not the main story.** Across all floods the window rule costs
**3.7 points** (28.0% called in window, 31.7% anywhere); only **810 floods**
reach their level solely outside the window. Drop the window entirely and
**58.8%** are still never flagged against 62.9% with it. *Timing explains about
four points of a sixty-three point failure; the rest is amplitude* — the same
conclusion centre reach and KGE beta reach from the other direction.

**A defect this found and fixed in the same pass:** the first version of the
matrix built scope "any" from `medianMaxLevel` (window-clipped) and scope
"lead3" from `peakMedian` (unclipped), comparing two different quantities. All
three scopes are now built consistently and labelled.

Scripts: `export_grid_fix.py`, `timing_cost.py`. Dashboard datasets
`rarity_matrix`, `rarity_summary`, `timing_cost`; grid `exceed_grid` redefined.

## Ensemble collapse audit, 2026-11-30

The user asked how the pointwise-median construction affects the wider metric
set, and for visuals. Published as a standalone methods page:
https://claude.ai/artifact/SEHgh1CAMVwgoy433YGNTZ

All figures measured against the **raw extracts**, not `scores.ndjson`, because
the per-member quantities are not recoverable from stored scores — only the
collapsed line's peak and the single highest member are kept.

### Four constructions, 17,919 runs, lead 0–3

| metric | line-median | line-mean | member-median | member-mean |
|---|---|---|---|---|
| peak | 10.11 | 12.31 | **12.74** | 15.59 |
| KGE beta | 0.3069 | 0.3647 | **0.3379** | 0.3647 |
| KGE gamma | 0.8598 | 0.7915 | **0.9896** | 1.0296 |
| KGE r | **0.5287** | 0.5132 | 0.4152 | 0.3868 |
| NSE | **−0.7609** | −0.6653 | −0.8338 | −0.9552 |

**Implementation control:** beta on the pointwise mean equals the mean of
per-member betas to 1.14e−13 over all 17,919 runs. The mean commutes with
itself; a rewrite that breaks this identity is wrong.

**It is not a uniform repair.** Averaging cancels noise (helps r and NSE) and
flattens peaks (hurts amplitude). Per-member raises peak +26.0%, beta +10.1%
and gamma +15.1%, and lowers r −21.5% and NSE −9.6%.

**Gamma is the one to retract.** 0.860 → 0.990. The forecast only looks
under-dispersed because of pointwise smoothing; a typical member has very nearly
the right variability. Any earlier statement that the ensemble is
under-dispersed was reading the collapsed line.

### The gap is a WINDOW effect, not a lead effect

Truncating each run to its first N days (25,869 runs):

| window | median ratio | share >10% below | share >30% below |
|---|---|---|---|
| 1 day | 1.0000 | 0.0% | 0.0% |
| 4 d | 1.0000 | 14.4% | 3.0% |
| 8 d | 0.9408 | 40.3% | 16.1% |
| 15 d | 0.8093 | 64.7% | 36.9% |

Exactly zero at one day, because with a single timestep "most members are above
the line" and "the median is above the line" are the same statement. Driver is
member spread at one horizon (p90/p10): 1.14 at horizon 0, **1.65 at horizon
1**, 3.27 at horizon 10.

So anything read at a single horizon is safe; the per-run hydrograph metrics,
which use the full 15-day window, sit in the worst row.

### Peak timing and crossing

Peak timing moves little: line argmax mean error 3.71 d against 3.13 d per
member, median 2.00 d either way, within-one-day 40.3% against 42.0%.

Crossing coverage (17,952 runs): the collapsed line crosses **11.8%**, a
majority of members cross **15.1%**, at least one member crosses **65.9%**. The
collapse costs 3.3 points; the jump to 65.9% is the any-versus-majority
definition, not an artefact. When both are defined they agree on the day 85% of
the time.

### Immune

CRPS, CRPSS, RPS and RPSS never see a collapsed line — they consume the whole
ensemble at each step. The repair is confined to the hydrograph metrics.

Scripts: `per_member_metrics.py`, `flatten_by_horizon.py`,
`timing_crossing_audit.py`, `series_construction.py`, `series_beta.py`.

## Peak box, 2026-12-01

Zappa, Fundel & Jaun's peak-box method run on the archive. Published at
<https://claude.ai/artifact/QdohA5n5RJ7HdtB4Kh91Au>. Scripts in the session
scratchpad: `peakbox.py` (flood-window boxes, 318,767 runs), `peakbox_horizon.py`
(whole-forecast-period boxes, 364,033 runs), `pb_analyse.py`, `pbh_analyse.py`.

### The construction

Definitions taken from Giordani, Zappa & Rotach, *Atmosphere* 11(1):2 (2020),
§2.5.1, which restates the 2013 original. Each member's single highest value in
the span becomes a point (t, p). Outer box = (t0, p0) to (t100, p100), the min
and max over all 51. IQR box = (t25, p25) to (t75, p75). Median point = (t50,
p50), the crossing of the median-peak-discharge and median-peak-time lines.
D_PEAK = |p50 − p_obs|, D_TIME = |t50 − t_obs|. Verdict is a single joint
membership test: miss, hit, or IQR-hit. Sharpness P_B = (p_hi − p_lo)(t_hi −
t_lo) · 3.6 / A in mm of catchment depth, A from `DSContArea`.

Member peaks are taken on the native three-hourly grid, not the daily series the
scorer collapses. That tilts every magnitude comparison the forecast's way: a
member's three-hourly peak is a median of 1.1745 over its own daily value
(p90 2.21, p99 5.82).

### Results

Flood-window boxes, 318,767 runs:

| | |
|---|---|
| IQR-hit | 5.6% |
| hit (outer box) | 44.7% |
| miss | 55.3% |
| observed day inside outer box | 84.8% |
| observed height inside outer box | 50.1% |
| time right, size missed | 40.2% |
| size right, time missed | 5.4% |
| **observed peak above all 51 members** | **45.8%** |
| observed peak below all 51 members | 4.2% |
| D_TIME median | 0.88 d; 56.5% within 1 day |

The rank histogram is the clearest statement. A reliable 51-member ensemble puts
the observation above every member 1/52 = 1.92% of the time. This archive does it
45.8% of the time — a 24-fold over-population of the top tail. Below all
members: 4.2% against the same 1.92% expectation. Interior buckets 4.2 / 4.2 /
7.5 / 34.2% against 24% each.

**The outer box's timing number is nearly worthless on its own.** Its median span
is 4.75 d inside a median flood window of 5.0 d — 94% coverage, so containment is
close to automatic. The honest timing measures are the IQR box (51.6% containment
over 35% of the window) and D_TIME. Quote those, not the 84.8%.

What the box recovers from the collapse, leads 0–5, median across runs:

| construction | ÷ observed peak |
|---|---|
| pointwise median line (the scorer's number) | 0.241 |
| box median p50 | 0.389 |
| upper box edge p75 | 0.58 |
| highest member p100 | 1.207 |

So the box median is 61% above the collapsed line, and the highest member roughly
reaches the observed peak at leads 2–8. Both numbers are the amplitude story told
in peak-box form.

By return-period class — timing flat, size collapsing:

| class | runs | hit | day inside | height inside | p50/obs | p100/obs |
|---|---|---|---|---|---|---|
| RP2 | 224,734 | 47.2% | 84.9% | 52.8% | 0.258 | 1.231 |
| RP5 | 47,484 | 42.2% | 85.1% | 47.7% | 0.217 | 1.016 |
| RP10 | 27,368 | 38.4% | 84.2% | 43.7% | 0.187 | 0.908 |
| RP25 | 8,509 | 34.8% | 84.1% | 39.6% | 0.166 | 0.818 |
| RP50 | 4,344 | 27.0% | 84.1% | 31.2% | 0.101 | 0.653 |
| RP100 | 6,328 | 23.3% | 85.3% | 26.8% | 0.052 | 0.518 |

At RP100 the single highest of 51 members reaches 52% of the observed peak.

### Robustness and limits

Running the box over the whole 15-day forecast period as Zappa defines it, rather
than the flood window, moves the hit rate 44.7% → 47.3%, day-inside 84.8% →
82.0%, height-inside 50.1% → 55.3%, p100/obs 1.207 → 1.386. The window choice is
not load-bearing.

Sharpness on the full horizon: median P_B full 102 mm at lead 0 rising to 170 mm
at lead 7; P_B IQR 1.85 mm to 8.96 mm. IQR/full area ratio 0.028 to 0.059. The
outer box spans 12–13 of the 15 days at every lead — Giordani et al.'s
multiple-peak objection, measured: 30% of 15-day horizons hold two or more
separate observed peaks (56.8% hold exactly one, 13.3% none by a half-max local
maximum rule). Their clustering extension is not implemented.

Dropped runs: 24,337 where the observed peak sat outside the 15-day horizon,
26,204 for a window under 3 days.

### Does the peak box fix the crossing problem?

The scorer asks `max over time of ( median over members )`; the peak box's median
point asks `median over members of ( max over time )`, which is exactly "at least
half the members cross". The second is never smaller than the first — a member's
own peak is at least its value on the day the median line peaks — and the data
confirms it: across all 318,767 runs the box median is at or above the line's
peak, and there is no run where the line crosses a threshold half the members
miss. Switching to the box median can only add warnings.

Warn rates against the model's own return period for the flood's class (the
project's dual-threshold convention):

| decision rule | runs that warn |
|---|---|
| collapsed line crosses (current scorer) | 8.60% |
| box median p50 crosses — half the members | 10.50% |
| upper box edge p75 crosses — a quarter | 18.68% |
| highest member p100 crosses — any | 59.22% |
| lowest member p0 crosses — every one | 2.47% |

Against the gauge's own Gumbel fit instead: 8.35 / 9.91 / 15.57 / 46.28 / 3.69%.
The ordering and the size of the repair are the same under either threshold.

**The repair is 1.9 points, 6,083 runs.** Of the 291,368 runs where the line
fails to warn, 2.1% are recovered by the majority rule, 53.3% are runs where only
the upper tail crosses (a probability-threshold choice, not a construction
defect) and 44.6% are runs where not one of the 51 members reaches the threshold.

Of the runs where a majority of members do cross, the line catches 81.8% — and
that falls with lead as the members spread: 94.9% at lead 0, 88.5% at lead 2,
78.6% at lead 4, 62.6% at lead 8. Absolute repair peaks at lead 5 (3.26 points).

**The hand-drawn pathology does not occur.** Every member crossing while the
median line never does happens **zero** times in 318,767 runs. Where all 51 cross,
the line clears the threshold by 86% at the median and by 0.1% in the worst
single run (7,885 runs). The real pathology is the weaker one: a bare majority
crossing while the line misses.

The p50/line ratio is 1.146 at the median (p90 2.243); 67.9% of runs have p50 more
than 5% above the line and only 19.6% agree within 1%. So the box recovers real
magnitude even where it does not change a crossing verdict.

## Ensemble initialisation, 2026-12-01

Checked because a hydrograph drawn earlier in this evaluation appeared to show
the 51 members already spread apart on day 0.

**They are not.** At forecast step 0 all 51 members are bit-identical in 100% of
11,576 reach-runs sampled from 24 extract files; median relative spread is exactly
0. Spread grows from zero on the native three-hourly grid:

| step | hours | median max/min across members |
|---|---|---|
| 0 | 0 | 1.000 |
| 1 | 3 | 1.029 |
| 2 | 6 | 1.141 |
| 4 | 12 | 1.482 |
| 8 | 24 | 2.228 |
| 16 | 48 | 3.089 |
| 40 | 120 | 5.208 |
| 80 | 240 | 14.39 |

The apparent day-0 spread is the daily aggregation. `s5_assemble.daily()` takes
the median of the 8 sub-daily steps covering hours 0-21, by which time the members
have diverged. On one gauge's reach, init 2026-02-02, every member starts at exactly
1.901338458 m3/s; by hour 9 they span 23.7x, and the daily median reports day 0 as
0.225 to 1.809 — an 8x spread that is an artefact of the summary, not of the
ensemble.

**Consequence for reading this evaluation:** "lead day 0" on the daily grid is not
the initial condition. It is a median over the first 21 hours, during which the
median reach already reaches a 2.2x member spread. Any plot meant to show the
ensemble fanning out must be drawn three-hourly.

## Forecast gallery, 2026-12-01

<https://claude.ai/artifact/5A3UMrsHf7goCvDJUnpe1j> — twenty real forecasts drawn
as `src/plots/forecasts.ts` draws them (RP bands, min/max envelope, 25-75 band,
mean line, dashed median), three-hourly, with the peak box over the top. Built by
`gallery_build.py`. Sample rule: every lead-3 run with 51 finite members, a window
of 5+ days and a named river, ordered by `hash(gid)`, one per gauge, first twenty.
10 of 20 are box hits against 47.2% for all lead-3 runs.

Two deviations from the app's rendering, both noted on the page: RP band alpha
0.26 instead of 0.40 (the app's value is sized for one full-width plot), and the
band above RP100 is drawn to the top of the forecast envelope rather than the top
of the axis, because the gauge trace — which the Forecast tab does not draw —
otherwise inflates it into a wall of colour.

## Non-event sample and the contingency table, 2026-12-01

<https://claude.ai/artifact/CbPRLUtApTXiDZwvg28wRq>. Built by `quiet_box.py` and
`quiet_analyse.py`; panels by `quiet_panels.py`.

The archive has never had a non-event sample — every run was fetched because a
flood was coming. But a run issued ten days ahead spends its first week on an
ordinary river. A **quiet window** is days 0 to onset−3 of the horizon, at least
3 days long, with at least 3 days of gauge data, during which the gauge stayed
below its own 2-year level throughout. That yields **171,965 verified
non-events** (20,124 candidate windows were rejected as wet, 2,078 for too little
gauge data).

Windows of exactly 5 days on both sides, against the flood's own simulated
return-period level:

| decision rule | hit rate on floods | false alarms on quiet weeks | ratio |
|---|---|---|---|
| collapsed line | 7.38% | 2.69% | 2.7× |
| box median p50 | 9.43% | 2.91% | 3.2× |
| upper box edge p75 | 18.27% | 4.61% | 4.0× |
| highest member p100 | 62.08% | 17.43% | 3.6× |

Against the 2-year level instead: 9.17/3.40, 11.52/3.65, 21.51/5.72,
66.70/20.99. Unmatched windows (quiet median 7 days, flood median 5) give
8.59/2.68, 10.50/3.07, 18.68/5.32, 59.21/24.57 — the length control matters most
for the any-member rule, which is why it is applied.

**The peak-box upgrade is close to free:** +2.05 points of hit rate for +0.22
points of false alarm, about nine to one. p75 buys 10.9 more for 1.9 (≈6:1);
any-member buys 43.8 more for 12.8 (≈3.4:1) but fires on 17.4% of ordinary weeks.

The ensemble does discriminate. On quiet windows the box median sits at 0.143 of
the 2-year level and the highest member at 0.539; on flood windows those are
0.328 and 1.508. The box is also relatively wider during floods (p100/p50 4.15
against 3.02).

FAR and CSI are deliberately not reported: the flood-to-quiet ratio in this
sample is an artefact of how the archive was fetched, and both depend on it.
Hit rate and false-alarm rate do not. This also supplies the non-event half that
the reliability work was missing.

### Daily aggregation suppresses crossings more than the pointwise median does

Found while selecting panels: several runs whose daily median line stays under
the threshold have a three-hourly median line that clears it. Measured on 37,646
runs (`daily_suppression.py`):

| the median line, summarised how | crosses the flood's RP level |
|---|---|
| three-hourly, native grid | 12.94% |
| daily **mean** of the 8 sub-daily steps | 9.03% |
| daily **median** of the 8 — the scorer | 8.95% |

The daily line sits at 0.916 of the three-hourly line at the median; 45.4% of
runs lose more than 10%, 20.4% more than 25%; the gap is one-directional.

Two readings. The scale difference is **definitional, not a bug** — the simulated
return periods are fitted on the daily retrospective, so a three-hourly
instantaneous peak is not the same quantity as the threshold. But the
**aggregator question is now settled**: median-of-8 against mean-of-8 is 1.0012
at the median, 6.0% of runs differ by more than 10%, crossing rates 8.95% against
9.03%. The forecast-median-of-8 versus retrospective-daily-mean asymmetry flagged
at docs/04 as a possible 8% effect is worth **0.08 points** on crossing. The
`s7_retro.py` docstring was right and the earlier +8% claim is not supported here.
