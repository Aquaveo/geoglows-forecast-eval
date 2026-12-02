/**
 * Stage 5b -- score the bundles, reusing the app's metric code.
 *
 * Nothing here reimplements a metric. Every number comes from the app's own
 * src/lib, vendored verbatim under vendor/evax-lib (see vendor/README.md), which is
 * the code under evaluation and the code the app ships, so a result produced
 * here and a result produced in the browser cannot silently diverge.
 *
 * NO BIAS CORRECTION, global or local: src/lib/bias/* is never imported. It is
 * reachable only from MetricsTab.tsx, so leaving it out costs nothing except
 * metrics/variantComparison.ts, whose whole purpose is raw-vs-corrected.
 *
 * THE RETROSPECTIVE travels with each event too, on the same day grid as the
 * observations, and is scored by the same src/lib functions. Its purpose is to
 * split the error: it is the same model with reanalysis rainfall instead of a
 * weather forecast, so what it also gets wrong is the MODEL's, and what only the
 * forecast gets wrong is FORECASTING. Every per-run block therefore carries a
 * `retro*` twin computed over that run's own days -- the same window, the same
 * observations, the same aligned pairs -- so the two are paired, not merely
 * averaged over comparable populations.
 *
 * Two threshold sets travel with each event and they are not interchangeable:
 *   simRp  the model's own return periods -- what floodCheck judges against,
 *          so a reach that runs low is judged on whether it raised its OWN
 *          alarm rather than punished for a bias.
 *   obsRp  fitted to the gauge record -- what the contingency, CSI and
 *          crossing metrics judge against, because they ask what happened.
 *
 * Build and run (s5_score.py does this for you):
 *   node_modules/.bin/rolldown score.ts --format esm \
 *     --file .gauge-eval/score.mjs && node .gauge-eval/score.mjs
 */

import { readFileSync, writeFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';

import { floodCheck, medianByLead } from './vendor/evax-lib/floodCheck';
import { reorganizeByLead } from './vendor/evax-lib/leadBuckets';
import { computeCrpsByLead, crpsTimestep, climatologyCrpsAt } from './vendor/evax-lib/metrics/crps';
import type { ClimatologySample } from './vendor/evax-lib/metrics/crps';
import { rpsByLead, orderedThresholds, rpsOne, categoryOf } from './vendor/evax-lib/metrics/rps';
import { kge } from './vendor/evax-lib/metrics/kge';
import { csiByLead } from './vendor/evax-lib/metrics/csiByLead';
import { determineEventReturnPeriod } from './vendor/evax-lib/metrics/contingency';
import { categoricalReference, continuousReference } from './vendor/evax-lib/metrics/references';
import { computePeakTimingByRun } from './vendor/evax-lib/metrics/peakTimingByRun';
import { computeThresholdCrossing } from './vendor/evax-lib/metrics/thresholdCrossing';
import type { ForecastRun, RpThresholds, TimeSeries } from './vendor/evax-lib/types';

const DAY_MS = 86400 * 1000;
const MAX_LEAD = Number(process.env.GAUGE_EVAL_MAX_LEAD ?? 14);
const TOLERANCE_DAYS = Number(process.env.GAUGE_EVAL_TOLERANCE_DAYS ?? 2);
const BUNDLES = process.argv[2] ?? '.gauge-eval/bundles';
const OUT = process.argv[3] ?? '.gauge-eval/scores.ndjson';

interface RunMeta { date: string; off: number; members: number; days: number }
interface EventMeta {
  gid: number; eid: number; riverId: number; tier: string; rpClass: number;
  startDay: number; endDay: number; peakDay: number; peak: number;
  durationDays: number; overlong: boolean; obsDays: number; windowDays: number;
  nyears: number; grade: string | null; country: string | null;
  obsRp: Record<string, number>; simRp: Record<string, number> | null;
  runs: RunMeta[]; obs: { off: number; startDay: number; n: number };
  clim: { off: number; n: number } | null;
  retro: { off: number; startDay: number; n: number } | null;
}

function dayToDate(day: number): Date {
  return new Date(day * DAY_MS);
}

function parseInit(yyyymmdd: string): Date {
  return new Date(Date.UTC(
    Number(yyyymmdd.slice(0, 4)),
    Number(yyyymmdd.slice(4, 6)) - 1,
    Number(yyyymmdd.slice(6, 8)),
  ));
}

function toRp(src: Record<string, number> | null): RpThresholds {
  const out: RpThresholds = {};
  if (!src) return out;
  for (const [k, v] of Object.entries(src)) {
    if (Number.isFinite(v)) out[Number(k)] = v;
  }
  return out;
}

/** Daily member values for one run: buf[off ..] laid out [member][day]. */
function buildRun(buf: Float32Array, m: RunMeta): ForecastRun {
  const t0 = parseInit(m.date).getTime();
  const time: Date[] = [];
  for (let d = 0; d < m.days; d++) time.push(new Date(t0 + d * DAY_MS));
  const discharge: number[][] = [];
  for (let mem = 0; mem < m.members; mem++) {
    const row = new Array<number>(m.days);
    for (let d = 0; d < m.days; d++) row[d] = buf[m.off + mem * m.days + d];
    discharge.push(row);
  }
  return { time, discharge };
}

/* Share of MEMBERS that ever crossed a level, each on its own timing.
 *
 * This is a new metric with no src/lib counterpart, so unlike everything else
 * here it is computed in this file. It should move into src/lib when the
 * single-event app wants it too; until then the rule it breaks is noted rather
 * than hidden.
 *
 * The two numbers already carried answer different questions and neither is
 * this one. `everCrossed` asks whether ANY of 51 members crossed -- true for
 * 76% of runs at RP2, which barely discriminates. `peakShare` asks what
 * fraction stood above at the ENSEMBLE's peak moment, which collapses the
 * members onto one timeline first. A member whose own peak crosses at its own
 * time counts in neither.
 *
 * Measured over 20,434 runs: 6.1% of runs where the pointwise median never
 * crossed RP2 had MORE THAN HALF their members cross. That gap is timing
 * spread, and it is exactly what this measures.
 *
 * Both a max and a mean over runs are returned. The max is the best warning
 * any single run gave, and it grows with the ladder -- more rungs, more
 * chances -- so it is not comparable across ladders. The mean is.
 */
function memberCrossShare(
  forecasts: Map<string, ForecastRun>, threshold: number,
): { best: number | null; mean: number | null; runs: number } {
  if (!Number.isFinite(threshold) || threshold <= 0) {
    return { best: null, mean: null, runs: 0 };
  }
  const shares: number[] = [];
  for (const run of forecasts.values()) {
    const members = run.discharge;
    if (!members.length) continue;
    let crossed = 0, usable = 0;
    for (const row of members) {
      let max = -Infinity;
      for (const v of row) if (Number.isFinite(v) && v > max) max = v;
      if (max === -Infinity) continue;
      usable += 1;
      if (max > threshold) crossed += 1;
    }
    if (usable) shares.push(crossed / usable);
  }
  if (!shares.length) return { best: null, mean: null, runs: 0 };
  return {
    best: Math.max(...shares),
    mean: shares.reduce((a, b) => a + b, 0) / shares.length,
    runs: shares.length,
  };
}

function median(a: number[]): number {
  const v = [...a].sort((x, y) => x - y);
  const h = v.length >> 1;
  return v.length % 2 ? v[h] : (v[h - 1] + v[h]) / 2;
}

function maxFinite(a: number[]): number | null {
  let m = -Infinity;
  for (const v of a) if (Number.isFinite(v) && v > m) m = v;
  return m === -Infinity ? null : m;
}

/**
 * One run's own median hydrograph: 15 CONSECUTIVE days from its init.
 *
 * This is the series the hydrograph metrics need, and it is not what a lead
 * bucket holds. `reorganizeByLead` puts one point per run in each bucket, so a
 * 6-init ladder gives every lead a 6-point series drawn from 6 different
 * calendar dates -- correct for "how does skill vary with lead", meaningless as
 * a hydrograph. Measured on 3,235 events, feeding buckets to the hydrograph
 * metrics left rpss null 100% of the time, crossingHours null 96.7% and
 * peakTimingHours null 49.5% (of which 48.9% "peak-at-window-edge", the
 * expected answer when a 6-point series has its maximum on an end sample).
 */
function runCentreSeries(run: ForecastRun, how: 'median' | 'mean'): TimeSeries {
  const values: number[] = [];
  for (let d = 0; d < run.time.length; d++) {
    const col: number[] = [];
    for (const row of run.discharge) {
      const v = row[d];
      if (Number.isFinite(v)) col.push(v);
    }
    if (!col.length) { values.push(Number.NaN); continue; }
    values.push(how === 'mean' ? col.reduce((a, b) => a + b, 0) / col.length : median(col));
  }
  return { time: run.time, values };
}

/** The seasonal reference record, stored as n days then n values. */
function buildClimSeries(buf: Float32Array, c: EventMeta['clim']): TimeSeries | null {
  if (!c || c.n === 0) return null;
  const time: Date[] = [];
  const values: number[] = [];
  for (let i = 0; i < c.n; i++) {
    time.push(dayToDate(buf[c.off + i]));
    values.push(buf[c.off + c.n + i]);
  }
  return { time, values };
}

function buildDense(buf: Float32Array, o: { off: number; startDay: number; n: number }): TimeSeries {
  const time: Date[] = [];
  const values: number[] = [];
  for (let i = 0; i < o.n; i++) {
    time.push(dayToDate(o.startDay + i));
    values.push(buf[o.off + i]);
  }
  return { time, values };
}

/**
 * The same series restricted to days [lo, hi] inclusive.
 *
 * The observed array travels padded by MAX_LEAD_DAYS + OBS_PAD_DAYS on each
 * side, because a run issued 14 days before onset needs gauge readings going
 * back that far to pair against. Anything that pairs BY DATE wants the padded
 * array. Anything that asks a question ABOUT THE EVENT wants this.
 */
function onDays(ts: TimeSeries, lo: number, hi: number): TimeSeries {
  const time: Date[] = [];
  const values: number[] = [];
  for (let i = 0; i < ts.time.length; i++) {
    const day = Math.round(ts.time[i].getTime() / DAY_MS);
    if (day < lo || day > hi) continue;
    time.push(ts.time[i]);
    values.push(ts.values[i]);
  }
  return { time, values };
}

/** Largest finite value on days [lo, hi] inclusive, or null. */
function maxOnDays(ts: TimeSeries | null, lo: number, hi: number): number | null {
  if (!ts) return null;
  let best = -Infinity;
  for (let i = 0; i < ts.time.length; i++) {
    const day = Math.round(ts.time[i].getTime() / DAY_MS);
    if (day < lo || day > hi) continue;
    const v = ts.values[i];
    if (Number.isFinite(v) && v > best) best = v;
  }
  return best === -Infinity ? null : best;
}

/**
 * The retrospective restricted to one run's days.
 *
 * The retrospective has no lead and no init, so this is the same series every
 * time; what changes is the window. That is the point. Scoring it on the run's
 * own days makes `retroBeta` and `kgeBeta` two numbers about the same 15 days of
 * the same river measured against the same gauge readings, so their difference
 * is forecast error and nothing else.
 */
function onRunDays(retro: Map<number, number> | null, run: ForecastRun): TimeSeries | null {
  if (!retro) return null;
  const values = run.time.map((t) => {
    const v = retro.get(t.getTime());
    return v === undefined ? Number.NaN : v;
  });
  return { time: run.time, values };
}

const NO_KGE = { kge: null, r: null, beta: null, gamma: null, nse: null, n: 0 };

function kgeOrNull(series: TimeSeries | null, observed: TimeSeries) {
  if (!series) return NO_KGE;
  const k = kge(series, observed);
  return { kge: k.kge, r: k.r, beta: k.beta, gamma: k.gamma, nse: k.nse, n: k.n };
}


/**
 * Probabilistic scores for ONE run, on the days of the flood itself.
 *
 * `perLead` answers a different question from the one people ask of it. Its
 * buckets are keyed by horizon -- `ceil((day - init)/24h)` -- so bucket 1 holds
 * the day after init for EVERY run, whether that run went out one day before
 * the flood or fourteen. It also scores the whole stored window, flood days and
 * the 16 quiet days either side alike. Neither is wrong, but neither is "how
 * good was the forecast issued L days before this flood", which is the question
 * the lead axis is read as answering.
 *
 * This is that question. One value per RUN, over the flood window only, built
 * from the same src/lib kernels `computeCrpsByLead` and `rpsByLead` call:
 * `crpsTimestep`, `climatologyCrpsAt`, `categoryOf` and `rpsOne`. Pair it with
 * `leadDays` and the x axis means days before onset.
 */
function floodWindowScores(
  run: ForecastRun,
  obsAt: Map<number, number>,
  contRef: ClimatologySample | null,
  obsThresholds: number[],
  simThresholds: number[],
  climProbs: number[] | null,
  loDay: number,
  hiDay: number,
) {
  const mismatched = obsThresholds.length !== simThresholds.length;
  let crpsSum = 0, refSum = 0, nRef = 0;
  let rpsSum = 0, climSum = 0, nRps = 0, exceedances = 0;
  let n = 0;
  for (let i = 0; i < run.time.length; i++) {
    const ms = run.time[i].getTime();
    const day = Math.round(ms / DAY_MS);
    if (day < loDay || day > hiDay) continue;
    const o = obsAt.get(ms);
    if (o === undefined) continue;
    const members: number[] = [];
    for (const row of run.discharge) members.push(row[i]);
    const ct = crpsTimestep(members, o);
    if (!Number.isFinite(ct.crps)) continue;
    crpsSum += ct.crps;
    n += 1;
    if (contRef) { refSum += climatologyCrpsAt(contRef, o); nRef += 1; }
    if (mismatched || simThresholds.length === 0) continue;
    const counts = new Array<number>(simThresholds.length + 1).fill(0);
    let m = 0;
    for (const v of members) {
      if (!Number.isFinite(v)) continue;
      counts[categoryOf(v, simThresholds)] += 1;
      m += 1;
    }
    if (m === 0) continue;
    const probs = counts.map((c) => c / m);
    const cat = categoryOf(o, obsThresholds);
    if (cat > 0) exceedances += 1;
    rpsSum += rpsOne(probs, cat);
    if (climProbs) climSum += rpsOne(climProbs, cat);
    nRps += 1;
  }
  if (n === 0) {
    return { n: 0, crps: null, crpsRef: null, crpss: null,
             rps: null, rpsClim: null, rpss: null, exceedances: 0,
             rpssSkipped: 'no paired day inside the flood window' };
  }
  const crps = crpsSum / n;
  const crpsRef = nRef === n && nRef > 0 ? refSum / n : null;
  const crpss = crpsRef != null && crpsRef > 0 ? 1 - crps / crpsRef : null;
  const rps = nRps > 0 ? rpsSum / nRps : null;
  const rpsClim = nRps > 0 && climProbs ? climSum / nRps : null;
  // Same guards as `rpsByLead`: with no observed exceedance the climatological
  // reference is right by default, and 1e-3 is its MIN_REFERENCE_RPS backstop.
  let rpss: number | null = null;
  let rpssSkipped: string | null = null;
  if (rps == null || rpsClim == null) {
    rpssSkipped = 'no categorical reference';
  } else if (exceedances === 0) {
    rpssSkipped = 'no observed exceedance in the flood window';
  } else if (rpsClim < 1e-3) {
    rpssSkipped = 'climatological reference too small to test against';
  } else {
    rpss = 1 - rps / rpsClim;
  }
  return { n, crps, crpsRef, crpss, rps, rpsClim, rpss, exceedances, rpssSkipped };
}

function scoreEvent(e: EventMeta, buf: Float32Array) {
  const forecasts = new Map<string, ForecastRun>();
  for (const m of e.runs) forecasts.set(m.date, buildRun(buf, m));
  const observed = buildDense(buf, e.obs);
  const retroSeries = e.retro && e.retro.n ? buildDense(buf, e.retro) : null;
  const retroByDay = retroSeries
    ? new Map(retroSeries.time.map((t, i) => [t.getTime(), retroSeries.values[i]]))
    : null;
  const obsRp = toRp(e.obsRp);
  const simRp = toRp(e.simRp);

  const eventStart = dayToDate(e.startDay);
  const eventEnd = dayToDate(e.endDay);
  const opts = { eventStart, eventEnd, toleranceDays: TOLERANCE_DAYS, maxLead: MAX_LEAD };

  const buckets = reorganizeByLead(forecasts, MAX_LEAD);

  // Observation-free: did the model raise its own alarm, and how early.
  const fc = Object.keys(simRp).length ? floodCheck(forecasts, simRp, opts) : null;
  const med = Object.keys(simRp).length ? medianByLead(forecasts, simRp, opts) : null;

  // Observation-based.
  // On the EVENT, not on the padded array. `determineEventReturnPeriod` takes
  // the maximum of whatever it is handed, so feeding it the padded series let a
  // separate, larger flood up to 16 days away relabel this one: 1,315 of 21,873
  // events came out rarer than stage 1's `rp_class`, and none commoner. That
  // `eventRp` then picks the threshold for `computeThresholdCrossing` and the
  // category sets for CSI and RPS, so the error reached three metrics.
  // Clipping to [startDay, endDay] reproduces stage 1 exactly: days inside the
  // window that dipped below RP2 cannot raise a maximum they sit beneath.
  const eventRp = determineEventReturnPeriod(onDays(observed, e.startDay, e.endDay), obsRp);

  // RPSS and CRPSS need a climatological reference or they are simply null --
  // which is what this harness produced for all 48,525 per-lead records before
  // the reference was wired up. Both are built by src/lib from the gauge's own
  // seasonal record, on the same daily grid the observations are scored on.
  const historical = buildClimSeries(buf, e.clim);
  const obsThresholds = orderedThresholds(obsRp, eventRp);
  const contRef = continuousReference(historical, observed, DAY_MS);
  const catRef = categoricalReference(historical, observed, DAY_MS, 'median', obsThresholds);

  const crps = computeCrpsByLead(buckets, observed, MAX_LEAD, contRef);
  const rps = rpsByLead(
    buckets, observed,
    obsThresholds,
    orderedThresholds(simRp, eventRp),
    catRef ? catRef.climatology : null,
    { maxLead: MAX_LEAD },
  );
  const csi = csiByLead(buckets, observed, obsRp, simRp, eventRp, MAX_LEAD);

  // Pointwise metrics BELONG on lead buckets: CRPS, RPS and CSI each score a
  // forecast-observation pair at one lead and average over pairs, so a bucket of
  // one point per run is exactly the right sample. Only the hydrograph metrics
  // were wrong here; they moved to perRun below.
  const perLead = [];
  for (let lead = 0; lead <= MAX_LEAD; lead++) {
    const bucket = buckets[lead];
    if (!bucket || bucket.time.length === 0) continue;
    // Both skill scores are emitted with their references beside them. CRPSS
    // and rpsClim were computed here from the first run and then dropped on the
    // floor, which made every reported skill score the categorical one only.
    // `rpssSkipped` is the string that says WHY an rpss is null -- without it a
    // degenerate reference and a missing one look identical downstream.
    perLead.push({
      lead,
      nSteps: bucket.time.length,
      crps: crps.crps[lead], crpsMae: crps.mae[lead], crpsSpread: crps.spread[lead],
      crpss: crps.crpss[lead], crpsRef: crps.refCrps[lead],
      rps: rps.rps[lead], rpss: rps.rpss[lead], rpsClim: rps.rpsClim[lead],
      exceedances: rps.exceedances[lead], rpssSkipped: rps.rpssSkipped[lead],
    });
  }

  // Hydrograph metrics, one entry per RUN, each over that run's own consecutive
  // days. Peak timing comes from the app's per-run sibling rather than being
  // re-derived: it already handles censoring, runs that never reach the observed
  // peak, and the coarsening sample spacing across a run's horizon.
  const ptr = computePeakTimingByRun(forecasts, observed);
  const ptByInit = new Map<string, { dt: number; members: number; resolutionHours: number | null }>();
  for (let i = 0; i < ptr.initDates.length; i++) {
    const vals = (ptr.values[i] ?? []).filter((v) => Number.isFinite(v));
    if (vals.length) {
      ptByInit.set(ptr.initDates[i], {
        dt: median(vals),
        members: vals.length,
        resolutionHours: ptr.resolutionHours[i] ?? null,
      });
    }
  }

  const level = eventRp || 2;
  const obsAt = new Map<number, number>();
  for (let i = 0; i < observed.time.length; i++) {
    const v = observed.values[i];
    if (Number.isFinite(v)) obsAt.set(observed.time[i].getTime(), v);
  }
  const simThr = orderedThresholds(simRp, eventRp);
  const climProbs = catRef ? catRef.climatology : null;
  const floodLo = e.startDay - TOLERANCE_DAYS;
  const floodHi = e.endDay + TOLERANCE_DAYS;
  const perRun = [];
  for (const [date, run] of forecasts) {
    const init = parseInit(date);
    const series = runCentreSeries(run, 'median');
    const k = kge(series, observed);
    // Question 2's envelope is a MAXIMUM OVER RUNS, so it grows with how many
    // inits were fetched and two runs on different ladders cannot be compared.
    // These two are per-RUN peaks: fix the lead and the run count drops out.
    const peakMedian = maxFinite(series.values);
    const peakAnyMember = maxFinite(run.discharge.flat() as number[]);
    // The retrospective is ONE deterministic run; the line above is the centre
    // of 51. An ensemble median sits below its own mean on a skewed flow
    // distribution, so the mean is carried too and the comparison can be made
    // against a like-for-like centre rather than resting on that asymmetry.
    const km = kge(runCentreSeries(run, 'mean'), observed);
    const cross = computeThresholdCrossing(
      series, observed, obsRp[level] ?? NaN, simRp[level] ?? NaN,
    );
    const iso = init.toISOString().slice(0, 10);
    const pt = ptByInit.get(iso) ?? ptByInit.get(date) ?? null;
    const rk = kgeOrNull(onRunDays(retroByDay, run), observed);
    perRun.push({
      init: date,
      leadDays: Math.round((eventStart.getTime() - init.getTime()) / DAY_MS),
      nDays: series.time.length,
      kge: k.kge, kgeR: k.r, kgeBeta: k.beta, kgeGamma: k.gamma, nse: k.nse, kgeN: k.n,
      peakTimingHours: pt?.dt ?? null,
      peakTimingMembers: pt?.members ?? 0,
      peakTimingResolutionHours: pt?.resolutionHours ?? null,
      crossingHours: cross.deltaT,
      crossedObs: cross.crossedObs, crossedFcst: cross.crossedFcst,
      peakMedian, peakAnyMember,
      flood: floodWindowScores(run, obsAt, contRef, obsThresholds, simThr,
                               climProbs, floodLo, floodHi),
      meanBeta: km.beta, meanR: km.r, meanKge: km.kge, meanNse: km.nse,
      retroKge: rk.kge, retroR: rk.r, retroBeta: rk.beta, retroGamma: rk.gamma,
      retroNse: rk.nse, retroN: rk.n,
    });
  }
  perRun.sort((a, b) => b.leadDays - a.leadDays);

  // Coverage counts travel with the numbers: excluding anything silently is
  // survivorship bias, and peakTimingByRun's own doc says to report them.
  const peakTimingCoverage = {
    obsPeak: ptr.obsPeak ? ptr.obsPeak.toISOString().slice(0, 10) : null,
    censoredMembers: ptr.censoredMembers,
    noPeakMembers: ptr.noPeakMembers,
    runsAfterPeak: ptr.runsAfterPeak,
    runsNotCoveringPeak: ptr.runsNotCoveringPeak,
    emptyRuns: ptr.emptyRuns,
    unusableRuns: ptr.unusableRuns,
    unusableMembers: ptr.unusableMembers,
  };

  const levels = (fc?.levels ?? []).map((l) => {
    const ms = memberCrossShare(forecasts, simRp[String(l.level)] ?? NaN);
    return {
    level: l.level,
    everCrossed: l.everCrossed,
    peakShare: l.peakShare,
    // each member on its own timing -- see memberCrossShare
    memberShareBest: ms.best,
    memberShareMean: ms.mean,
    memberShareRuns: ms.runs,
    majorityInit: l.majorityInit,
    majorityLeadDays: l.majorityLeadDays,
    majorityShare: l.majorityShare,
    majorityForecasts: l.majorityForecasts,
    anyForecasts: l.anyForecasts,
  };
  });

  return {
    gid: e.gid, eid: e.eid, riverId: e.riverId, tier: e.tier,
    rpClass: e.rpClass, eventRp,
    startDay: e.startDay, endDay: e.endDay, durationDays: e.durationDays,
    peakOffsetDays: e.peakDay - e.startDay, overlong: e.overlong,
    completeWindow: e.obsDays >= e.windowDays,
    nyears: e.nyears, grade: e.grade, country: e.country,
    runsUsed: fc?.runsUsed ?? forecasts.size,
    highestLevelReached: fc?.highestLevelReached ?? null,
    peakForecast: fc?.peakForecast ?? null,
    peakForecastInit: fc?.peakForecastInit ?? null,
    levels,
    medianMaxLevel: med ? med.rows.map((r) => ({ lead: r.lead, maxLevel: r.maxLevel, maxMedian: r.maxMedian })) : [],
    csi: csi
      ? csi.thresholds.map((t) => ({ category: t.category, label: t.label, csi: t.csi, pod: t.pod, far: t.far }))
      : null,
    // Event-level retrospective: the same model without a weather forecast.
    // `peak` and `obsPeak` are taken over the event body on identical days, so
    // their ratio is comparable to peakForecast / observed peak above.
    retro: retroSeries
      ? {
          ...kgeOrNull(retroSeries, observed),
          peak: maxOnDays(retroSeries, e.startDay, e.endDay),
          obsPeak: maxOnDays(observed, e.startDay, e.endDay),
          ...(() => {
            const c = computeThresholdCrossing(
              retroSeries, observed, obsRp[level] ?? NaN, simRp[level] ?? NaN,
            );
            return { crossingHours: c.deltaT, crossedObs: c.crossedObs, crossedFcst: c.crossedFcst };
          })(),
        }
      : null,
    climN: historical ? historical.time.length : 0,
    crpssRefN: contRef ? contRef.sorted.length : 0,
    rpssRefN: catRef ? catRef.n : 0,
    perLead,
    perRun,
    peakTimingCoverage,
  };
}

function main() {
  const files = readdirSync(BUNDLES).filter((f) => f.endsWith('.json')).sort();
  const out: string[] = [];
  let n = 0;
  let failed = 0;
  for (const f of files) {
    const meta = JSON.parse(readFileSync(join(BUNDLES, f), 'utf8')) as {
      summary: string; events: EventMeta[];
    };
    const raw = readFileSync(join(BUNDLES, f.replace(/\.json$/, '.bin')));
    const buf = new Float32Array(raw.buffer, raw.byteOffset, raw.byteLength / 4);
    for (const e of meta.events) {
      try {
        out.push(JSON.stringify({ ...scoreEvent(e, buf), dailySummary: meta.summary }));
        n += 1;
      } catch (err) {
        failed += 1;
        out.push(JSON.stringify({
          gid: e.gid, eid: e.eid, error: String((err as Error).message ?? err),
        }));
      }
    }
    process.stderr.write(`  ${f}: ${meta.events.length} events\n`);
  }
  writeFileSync(OUT, out.join('\n') + '\n');
  process.stderr.write(`scored ${n} events (${failed} failed) -> ${OUT}\n`);
}

main();
