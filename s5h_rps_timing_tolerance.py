"""
What does RPS's strict date pairing cost, and what happens if we score the
window instead of the day?

`rpsByLead` pairs each forecast day to the observation by exact timestamp and
scores that day alone, so a forecast right in magnitude and one day out in
timing is charged twice: a false alarm on the day it called, a miss on the day
it happened.  Measured on RP2 events, a quarter of runs score WORSE than a
forecast that never cries flood at all.

Two replacements are measured here, and they are NOT the same kind of thing.

A. BEST NEARBY DAY  (rps_k0 / k1 / k2 / best)
   For each observed day, the best-scoring forecast day within +/- K days of the
   SAME run.  An oracle picks the shift after seeing the observation, so every
   K > 0 is an UPPER BOUND -- "how much of the penalty is timing", never skill.
   K = 0 reproduces the date-paired rule; rps_best allows any day in the window.

B. DID THIS MEMBER EVER CROSS  (rps_mem_win / rps_mem_any)
   Each member's MAXIMUM over the window is classified into a band, giving a
   distribution over "highest band this member reached".  The observation is the
   window's own maximum.  Both sides are the peak of the same window, so this is
   a PROPER score -- no oracle, nothing chosen after the fact.  It is the RPS
   twin of everCrossed/peakShare, which report the same construction as a bare
   rate.  `_any` takes the member max over the run's whole horizon instead of
   the window, so the gap `_any` - `_win` is what the timing window withholds.

REFERENCES.  A and B need different ones and the difference is the trap.
  * A keeps the per-day climatology untouched -- climatology has no timing to
    shift -- so RPSS is comparable across K by construction.
  * B is scored against the distribution of a W-DAY MAXIMUM.  Handing it the
    daily climatology would compare a max against a single-day baseline and
    manufacture skill.  Two references are written instead:
      `ref_mem_clim`  P(max<=t) = F(t)^W, the independence approximation.  Daily
                      flow is autocorrelated, so the effective number of
                      independent days is below W and this OVERSTATES the
                      climatological peak -- which makes the reference look
                      better and the forecast look WORSE.  Conservative.
      `ref_mem_silent` a forecast that never puts any member above the lowest
                      band.  Exact, assumption-free, and equal to the observed
                      band index.  Prefer it when quoting.
`ref_silent_daily` is the same silence baseline for framing A.

Self-contained: its own window and references, so rps_k0 is close to but not
identical to the shipped `perLead[].rps`.  Only the construction varies between
columns, which is what makes the contrast readable.
"""
import json
import datetime as dt
from pathlib import Path

import os

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

import config as C

# The run directory, like every other stage: config resolves GAUGE_EVAL_OUT and
# falls back to .gauge-eval beside this file. This used to be one absolute path
# into a particular machine's home directory, with no override, so the stage
# could not run anywhere else at all.
OUT_DIR = Path(os.environ.get("GAUGE_EVAL_OUT", C.OUT))
BUNDLES = OUT_DIR / "bundles"
OUT_NAME = "rps_timing_tolerance.parquet"

RP_LEVELS = [2, 5, 10, 25, 50, 100]
TOLERANCE_DAYS = 2          # the app's flood window padding (score.ts)
EPOCH = dt.date(1970, 1, 1)
MEMBERS, HORIZON = 51, 15
MIN_REFERENCE_RPS = 1e-3    # mirrors rps.ts

COLS = ("gid eid lead n_days window_days exceedances event_rp n_bands obs_cat "
        "rps_k0 rps_k1 rps_k2 rps_best ref_clim_daily ref_silent_daily "
        "rps_mem_win rps_mem_any ref_mem_clim ref_mem_silent clim_measured").split()


def daynum(yyyymmdd: str) -> int:
    s = str(yyyymmdd)
    return (dt.date(int(s[:4]), int(s[4:6]), int(s[6:8])) - EPOCH).days


def ordered(rp: dict, cap: int) -> list[float]:
    out = []
    for level in RP_LEVELS:
        if level > cap:
            break
        t = rp.get(str(level))
        if t is not None and np.isfinite(t):
            out.append(float(t))
    return out


def category(values, thresholds):
    """0 = below the lowest threshold. Mirrors categoryOf()."""
    v = np.asarray(values)
    k = np.zeros(v.shape, dtype=np.int16)
    for i, t in enumerate(thresholds):
        k = np.where(v >= t, i + 1, k)
    return k


def _floor_normalise(raw, n, nb):
    """A band never seen still needs non-zero mass, or the reference is
    infinitely confident and the skill score blows up the first time it occurs."""
    floor = 1.0 / (n + nb)
    out = np.maximum(raw, floor)
    return out / out.sum()


def clim_daily(sample, thresholds):
    s = sample[np.isfinite(sample)]
    nb = len(thresholds) + 1
    if s.size == 0:
        return np.full(nb, 1.0 / nb)
    counts = np.bincount(category(s, thresholds), minlength=nb).astype(float)
    return _floor_normalise(counts / s.size, s.size, nb)


def rolling_maxima(days, values, w):
    """Every w-day window maximum in the climatological record.

    The record is seasonal, so its days are consecutive runs separated by
    year gaps; a window is only taken inside one contiguous run, never across
    a gap (which would mix a September with the following June).
    """
    ok = np.isfinite(values)
    d, v = days[ok], values[ok]
    if d.size == 0:
        return np.empty(0)
    order = np.argsort(d, kind="stable")
    d, v = d[order], v[order]
    cuts = np.flatnonzero(np.diff(d) != 1) + 1
    out = []
    for seg in np.split(np.arange(d.size), cuts):
        if seg.size < w:
            continue
        s = v[seg]
        out.append(np.max(np.lib.stride_tricks.sliding_window_view(s, w), axis=1))
    return np.concatenate(out) if out else np.empty(0)


def clim_blockmax(days, values, thresholds, w, min_sample=30):
    """Band distribution of a w-day maximum.

    Measured from the record where there is enough of it.  The fallback assumes
    independent days, which OVERSTATES the climatological peak because flow is
    autocorrelated -- a harder reference, so it understates the forecast.
    """
    nb = len(thresholds) + 1
    m = rolling_maxima(days, values, max(1, w))
    if m.size >= min_sample:
        counts = np.bincount(category(m, thresholds), minlength=nb).astype(float)
        return _floor_normalise(counts / m.size, m.size, nb), True
    s = values[np.isfinite(values)]
    if s.size == 0 or w < 1:
        return np.full(nb, 1.0 / nb), False
    cdf = np.array([(s <= t).mean() for t in thresholds]) ** w   # P(max <= t)
    raw = np.empty(nb)
    raw[0] = cdf[0]
    raw[1:-1] = np.diff(cdf)
    raw[-1] = 1.0 - cdf[-1]
    return _floor_normalise(np.maximum(raw, 0.0), s.size, nb), False


def rps_matrix(probs, obs_cats):
    """R[f, o] = RPS of forecast distribution f against observed category o.

    Cumulative difference squared over all but the last boundary -- both CDFs
    are 1 there by construction, so it would contribute a zero.
    """
    cum_f = np.cumsum(probs, axis=1)[:, :-1]                         # (F, B-1)
    steps = np.arange(probs.shape[1] - 1)[None, :]
    cum_o = (steps >= np.asarray(obs_cats)[:, None]).astype(float)   # (O, B-1)
    return ((cum_f[:, None, :] - cum_o[None, :, :]) ** 2).sum(axis=2)


def main() -> None:
    rows = {k: [] for k in COLS}
    n_events = n_runs = n_skipped = 0

    for bj in sorted(BUNDLES.glob("batch_*.json")):
        meta = json.loads(bj.read_text())
        buf = np.fromfile(bj.with_suffix(".bin"), dtype=np.float32)
        for ev in meta["events"]:
            n_events += 1
            o_off, o_n, o_s0 = ev["obs"]["off"], ev["obs"]["n"], ev["obs"]["startDay"]
            obs = buf[o_off:o_off + o_n]
            obs_days = np.arange(o_s0, o_s0 + o_n)

            lo = ev["startDay"] - TOLERANCE_DAYS
            hi = ev["endDay"] + TOLERANCE_DAYS
            in_win = (obs_days >= lo) & (obs_days <= hi) & np.isfinite(obs)
            if not in_win.any():
                n_skipped += 1
                continue

            # eventRp from the event window's observed maximum -- checked
            # against the scorer's own eventRp on 2,000 events, exact match.
            peak = float(obs[in_win].max())
            event_rp = 2
            for level in RP_LEVELS:
                t = ev["obsRp"].get(str(level))
                if t is not None and np.isfinite(t) and peak >= t:
                    event_rp = level

            obs_thr = ordered(ev["obsRp"], event_rp)
            sim_thr = ordered(ev["simRp"], event_rp)
            if not obs_thr or len(obs_thr) != len(sim_thr):
                n_skipped += 1
                continue
            nb = len(obs_thr) + 1

            w_days = obs_days[in_win]
            w_vals = obs[in_win]
            w_cats = category(w_vals, obs_thr)
            exceed = int((w_cats > 0).sum())
            if exceed == 0:
                n_skipped += 1      # reference right by default -- guard from rps.ts
                continue

            # The clim block is n DAY NUMBERS followed by n values -- it has no
            # startDay because the record is seasonal and therefore not
            # contiguous.  Reading only the first half scores the climatology
            # on epoch day numbers, which silently makes every band the top one.
            c_off, c_n = ev["clim"]["off"], ev["clim"]["n"]
            clim_days = buf[c_off:c_off + c_n]
            sample = buf[c_off + c_n:c_off + 2 * c_n]
            cd = clim_daily(sample, obs_thr)
            ref_daily = float(rps_matrix(cd[None, :], w_cats)[0].mean())
            if not np.isfinite(ref_daily) or ref_daily < MIN_REFERENCE_RPS:
                n_skipped += 1
                continue
            # Silence scores (1 - 0)^2 on every boundary below the observed
            # band and 0 at or above it, so its RPS is the band index itself.
            ref_silent_daily = float(np.mean(w_cats))

            obs_peak_cat = int(category([peak], obs_thr)[0])
            w = int(len(w_days))
            cb, cb_measured = clim_blockmax(clim_days, sample, obs_thr, w)
            ref_mem_clim = float(rps_matrix(cb[None, :], [obs_peak_cat])[0, 0])
            ref_mem_silent = float(obs_peak_cat)

            for run in ev["runs"]:
                init = daynum(run["date"])
                days = run.get("days", HORIZON)
                block = buf[run["off"]:run["off"] + MEMBERS * days]
                if block.size < MEMBERS * days:
                    continue
                mem = block.reshape(MEMBERS, days)       # member-major, verified
                f_days = init + np.arange(days)

                counts = np.stack([
                    np.bincount(category(mem[:, j], sim_thr), minlength=nb)
                    for j in range(days)
                ]).astype(float)
                tot = counts.sum(axis=1, keepdims=True)
                good = tot[:, 0] > 0
                if not good.any():
                    continue
                probs = counts / np.where(tot == 0, 1.0, tot)

                R = rps_matrix(probs, w_cats)            # (run days, window days)
                gap = np.abs(f_days[:, None] - w_days[None, :])
                usable = good[:, None]

                vals, dead = {}, False
                for name, k in (("rps_k0", 0), ("rps_k1", 1),
                                ("rps_k2", 2), ("rps_best", None)):
                    allowed = usable if k is None else (usable & (gap <= k))
                    best = np.where(allowed, R, np.inf).min(axis=0)
                    hit = np.isfinite(best)
                    if not hit.any():
                        dead = True
                        break
                    vals[name] = float(best[hit].mean())
                if dead:
                    continue

                # B. each member's own maximum, clipped to the window and not.
                sel = np.isin(f_days, w_days)
                if not sel.any():
                    continue
                mem_win = np.nanmax(np.where(np.isfinite(mem[:, sel]), mem[:, sel], -np.inf), axis=1)
                mem_any = np.nanmax(np.where(np.isfinite(mem), mem, -np.inf), axis=1)

                def member_rps(peaks):
                    ok = np.isfinite(peaks)
                    if not ok.any():
                        return None
                    c = np.bincount(category(peaks[ok], sim_thr), minlength=nb).astype(float)
                    return float(rps_matrix((c / c.sum())[None, :], [obs_peak_cat])[0, 0])

                r_win, r_any = member_rps(mem_win), member_rps(mem_any)
                if r_win is None or r_any is None:
                    continue

                n_runs += 1
                for name, v in (
                    ("gid", ev["gid"]), ("eid", float(ev["eid"])),
                    ("lead", int(ev["startDay"] - init)),
                    ("n_days", int(np.isfinite(R).any(axis=0).sum())),
                    ("window_days", w), ("exceedances", exceed),
                    ("event_rp", event_rp), ("n_bands", nb), ("obs_cat", obs_peak_cat),
                    ("ref_clim_daily", ref_daily), ("ref_silent_daily", ref_silent_daily),
                    ("rps_mem_win", r_win), ("rps_mem_any", r_any),
                    ("ref_mem_clim", ref_mem_clim), ("ref_mem_silent", ref_mem_silent),
                    ("clim_measured", bool(cb_measured)),
                ):
                    rows[name].append(v)
                for name, v in vals.items():
                    rows[name].append(v)

        print(f"  {bj.name}: events {n_events:,}  runs {n_runs:,}  skipped {n_skipped:,}",
              flush=True)

    tbl = pa.table({k: pa.array(rows[k]) for k in COLS})
    pq.write_table(tbl, OUT_DIR / OUT_NAME)
    print(f"\nwrote {OUT_NAME}: {tbl.num_rows:,} run rows, "
          f"{n_events:,} events read, {n_skipped:,} events skipped")


if __name__ == "__main__":
    main()
