"""Stage 5c -- score a comprehensive run by STREAMING, not by bundling.

The event scorer hands Node a bundle per flood and gets a record per flood
back. That shape does not survive here: a grid row carries `eid = -1` because
there is no event, and 5.3 million reach-inits will not fit in bundles anyway.

So this reads one init date at a time, scores it, adds to running totals, and
drops the forecasts. What persists is the ACCUMULATORS, which are a few tens of
MB for the whole archive, rather than the forecasts, which are 131 GB.

Everything here is additive on purpose. CRPS, its climatological reference, the
rank counts, the spread and error sums -- each is a sum over scored days, so a
partial run is a smaller sample of the same quantity rather than a wrong one.
That is what lets this run against the dates already on disk while the rest are
still downloading.

WHAT IS AND IS NOT IN THIS VERSION

In: CRPS, the fair (ensemble-size corrected) CRPS, the climatological CRPS
behind CRPSS, the rank histogram, ensemble spread against error, and the plain
error terms. None of these needs a return-period threshold.

Out, for now: Brier, reliability and ROC. Those need each gauge's own return
levels, and the Gumbel fit currently exists only for the gauges that had a
flood event. Fitting the wider set is its own step; the accumulators here leave
room for it rather than pretending it is done.

THE REFERENCE IS A QUANTILE FUNCTION, NOT A SAMPLE

`climatology_q.parquet` stores 18 tail-weighted quantiles per (gauge, day of
year). To score against it, the quantile function is resampled onto a uniform
probability grid and treated as an equally weighted ensemble. Uniform spacing
matters: the stored levels are deliberately NOT uniform, so using them directly
as a sample would weight the tails as heavily as the middle and understate the
reference's CRPS -- which would flatter every skill score computed from it.
"""

from __future__ import annotations

import argparse
import datetime as dt
import glob
import time
import os

import numpy as np
import pyarrow.parquet as pq

import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))

import config as C

EPOCH = dt.date(1970, 1, 1)
N_RANK = C.N_MEMBERS + 1          # 52 bins for 51 members
REF_GRID = 200                    # uniform probability points for the reference
SCORES_GRID = "scores_grid.parquet"
BOXES_GRID = "boxes_grid.parquet"
RELIABILITY_GRID = "reliability_grid.parquet"
PER_INIT_DIR = "per_init"      # one small parquet per init date
MODEL_THRESHOLDS = os.environ.get(
    "GAUGE_EVAL_MODEL_RP", "gauges_grid_model.parquet")   # stage 4c
BRIER_LEVELS = (2, 5, 10)      # return periods Brier is scored at
PROB_BINS = 11                 # 0-0.1, ... 0.9-1.0, plus exactly 1.0

# TWO REFERENCE DISTRIBUTIONS, ONE FOR EACH SIDE OF THE SCORE
#
# The forecast side -- the share of members above the level -- is thresholded on
# levels fitted to RFS's OWN retrospective for that reach. The observation side
# -- did the river flood -- keeps the levels fitted to the gauge's own annual
# maxima. Each series is measured against its own climatology.
#
# This matters more than it looks. Over the 14,237 gauges that carry both, the
# model's RP2 is a median 0.75x the gauge's, with a p10-p90 of 0.28-2.69. Using
# the gauge level on both sides -- what this stage did until 2026-12-03 --
# charges the forecast for the model's reach-level bias before the weather is
# considered. Using the model level on both sides would ask whether the real
# river passed a threshold with no hydrological meaning. Neither is the
# question we want, so the two sides are split.


def crps_batch(members: np.ndarray, obs: np.ndarray):
    """CRPS for a BATCH of ensembles at once. members (n, m), obs (n,).

    Vectorised deliberately. The scalar version ran a Python loop over every
    (reach, lead) pair -- 350,000 sorts per init date, 229 dates -- and the
    reference interpolation inside it was worse. This does fifteen array
    operations per date instead.

    CRPS = mean|x_i - y| - (1/2m^2) sum_ij |x_i - x_j|, with the second term
    from the sorted-order identity so it is O(m log m), not O(m^2). The fair
    estimator divides by m(m-1) instead of m^2, removing the bias that shrinks
    with ensemble size -- which is what makes a 51-member score comparable with
    the 11-member re-forecasts.
    """
    n, m = members.shape
    mae = np.abs(members - obs[:, None]).mean(axis=1)
    x = np.sort(members, axis=1)
    i = np.arange(1, m + 1, dtype="float64")
    pair = 2.0 * (x * (2.0 * i - m - 1.0)).sum(axis=1)
    spread = pair / (m * m)
    return mae - 0.5 * spread, mae - 0.5 * pair / (m * (m - 1)), spread, mae


def interp_weights(levels: np.ndarray):
    """Where each uniform probability point falls between the stored levels.

    Computed once. The stored levels are tail-weighted and NOT uniform, so
    treating them as an equally weighted sample understates the reference's
    CRPS by about 10% -- measured -- and every skill score built on it would be
    flattered by the same amount. Resampling onto a uniform grid in probability
    is what makes the reference mean what it claims to.
    """
    p = (np.arange(REF_GRID) + 0.5) / REF_GRID * 100.0
    hi = np.clip(np.searchsorted(levels, p, side="left"), 1, levels.size - 1)
    lo = hi - 1
    w = (p - levels[lo]) / (levels[hi] - levels[lo])
    return lo, hi, w.astype("float32")


def load_climatology(path: _Path):
    """(gauge, day-of-year) -> the stored quantiles, sorted for lookup.

    Kept as quantiles in memory (~650 MB) rather than pre-resampled to the
    uniform grid, which would be 200 floats a row and need 7 GB. The resample
    happens per batch, on only the rows a date actually scores.
    """
    t = pq.read_table(path)
    levels = np.array([float(x) for x in
                       t.schema.metadata[b"levels"].decode().split(",")])
    qcols = [c for c in t.column_names if c.startswith("q")]
    gid = t.column("gid").to_numpy().astype("int64")
    doy = t.column("doy").to_numpy().astype("int64")
    Q = np.stack([t.column(c).to_numpy() for c in qcols], axis=1).astype("float32")
    key = gid * 1000 + doy
    order = np.argsort(key)
    return key[order], Q[order], interp_weights(levels)


def load_thresholds(path: _Path):
    """Each gauge's own return levels, for the threshold scores.

    Gauge-specific on purpose. A fixed discharge would ask a different question
    of every river; its own RP2 asks the same question everywhere.
    """
    t = pq.read_table(path)
    gid = t.column("gid").to_numpy().astype("int64")
    cols = np.stack([t.column(f"rp{rp}").to_numpy() for rp in BRIER_LEVELS],
                    axis=1).astype("float64")
    order = np.argsort(gid)
    return gid[order], cols[order]


def load_observed(path: _Path):
    """(gauge, day) -> observed discharge, sorted so lookup is a binary search."""
    t = pq.read_table(path)
    gid = t.column("gid").to_numpy().astype("int64")
    day = t.column("day").to_numpy().astype("int64")
    q = t.column("discharge").to_numpy().astype("float64")
    key = gid * 100000 + day
    order = np.argsort(key)
    return key[order], q[order]


def lookup(sorted_keys: np.ndarray, want: np.ndarray):
    """Positions of `want` in a sorted key array, plus a found/not-found mask."""
    pos = np.searchsorted(sorted_keys, want)
    ok = pos < sorted_keys.size
    pos_c = np.clip(pos, 0, max(sorted_keys.size - 1, 0))
    ok &= sorted_keys[pos_c] == want
    return pos_c, ok


class Reliability:
    """Pooled (lead, level, probability bin) -> count, events, summed forecast.

    Pooled rather than per gauge. A reliability curve needs enough cases in
    each probability bin to estimate a frequency, and one gauge contributes a
    few hundred -- spread over eleven bins that is noise. 495 rows hold the
    whole thing; per gauge it would be 24,000 times that and say less.
    """

    def __init__(self):
        self.d: dict[tuple[int, int, int], list[float]] = {}

    def add(self, lead, li, k, n, o, p):
        r = self.d.setdefault((lead, li, k), [0.0, 0.0, 0.0])
        r[0] += n; r[1] += o; r[2] += p


class Boxes:
    """Per-case ensemble quantiles, for the box-and-whisker panel.

    The accumulators answer "how good on average". They cannot draw the plot
    in WMO-1364 Figure 6, which needs each forecast kept as a shape -- smallest
    member, 20th, 50th, 80th, largest -- against the observation that verified
    it. Reliability and resolution are then annotations on that same panel
    rather than separate charts.

    Only ONE lead is kept, and at most `cap` cases per gauge, because keeping
    every case at every lead would be 5.3 million rows x 15 leads. One lead is
    the right unit anyway: a panel mixing lead 1 and lead 14 would show the
    spread growing with lead and call it scatter.
    """

    def __init__(self, lead: int, cap: int):
        self.lead, self.cap = lead, cap
        self.gid: list[int] = []
        self.obs: list[float] = []
        self.q: list[list[float]] = []
        self.seen: dict[int, int] = {}

    def add(self, gids, y, qs):
        for j in range(gids.size):
            g = int(gids[j])
            k = self.seen.get(g, 0)
            if k >= self.cap:
                continue
            self.seen[g] = k + 1
            self.gid.append(g)
            self.obs.append(float(y[j]))
            self.q.append([float(v) for v in qs[:, j]])


class Accum:
    """Per (gauge, lead) running totals. Additive, so partial runs are valid."""

    def __init__(self):
        self.key: dict[tuple[int, int], int] = {}
        self.rows: list[list[float]] = []
        self.rank: list[np.ndarray] = []
        self.brier: list[np.ndarray] = []
        self.rps: list[np.ndarray] = []

    def slot(self, gid: int, lead: int) -> int:
        k = (gid, lead)
        i = self.key.get(k)
        if i is None:
            i = len(self.rows)
            self.key[k] = i
            #  n crps crps_fair crps_ref mae spread err2 var obs fc n_ref
            self.rows.append([0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0])
            self.rank.append(np.zeros(N_RANK, dtype="int64"))
            # per level: n, sum (p-o)^2, sum p, sum o
            self.brier.append(np.zeros((len(BRIER_LEVELS), 4), dtype="float64"))
            self.rps.append(np.zeros(4, dtype="float64"))   # n, sum, n_ref, sum_ref
        return i

    def add_rps(self, gids, lead, rps, rps_ref):
        for j in range(gids.size):
            r = self.rps[self.slot(int(gids[j]), lead)]
            r[0] += 1; r[1] += rps[j]
            if np.isfinite(rps_ref[j]):
                r[2] += 1; r[3] += rps_ref[j]

    def add_brier(self, gids, lead, li, p, o):
        bs = (p - o) ** 2
        for j in range(gids.size):
            i = self.slot(int(gids[j]), lead)
            b = self.brier[i][li]
            b[0] += 1; b[1] += bs[j]; b[2] += p[j]; b[3] += o[j]

    def add_batch(self, gids, lead, crps, crps_fair, crps_ref, mae, spread,
                  err2, var, obs, fc, rank, has_ref):
        for j in range(gids.size):
            i = self.slot(int(gids[j]), lead)
            r = self.rows[i]
            r[0] += 1
            r[1] += float(crps[j]); r[2] += float(crps_fair[j])
            r[3] += float(crps_ref[j]); r[10] += int(has_ref[j])
            r[4] += float(mae[j]); r[5] += float(spread[j])
            r[6] += float(err2[j]); r[7] += float(var[j])
            r[8] += float(obs[j]); r[9] += float(fc[j])
            self.rank[i][int(rank[j])] += 1


class PerInit:
    """Every pair this init date produced, kept before it is summed away.

    WHY THIS EXISTS. The main accumulator keys on (gauge, lead) and adds each
    init date into it, which is what makes a partial run a smaller sample
    rather than a wrong answer -- but it destroys the init axis, and with it
    any question of the form "is the model better in some seasons than
    others?" or "has it drifted over two years?".

    Within ONE date each (gauge, lead) occurs exactly once, so nothing has to
    be accumulated here: the per-pair values ARE the rows. One file per date
    keeps it additive and resumable the same way the extracts are -- a date
    that was never scored simply has no file.

    Cost: about 320k rows per date, ~4 MB compressed, ~900 MB for all 229.
    Against 113 GB of extracts that is free.

    A NOTE ON SEASON. Do not read these by calendar month alone: July is high
    water in Bangladesh and low water in Chile, so a global month average mixes
    opposite regimes. Label each row by the gauge's own climatological
    percentile for its target day-of-year instead -- the climatology that
    produced crps_ref is already keyed that way.
    """

    __slots__ = ("gid", "lead", "crps", "crps_ref", "rps", "rps_ref",
                 "obs", "fc")

    def __init__(self):
        for f in self.__slots__:
            setattr(self, f, [])

    def add(self, gids, lead, crps, crps_ref, obs, fc, has_ref):
        n = gids.size
        self.gid.append(gids.astype("int64"))
        self.lead.append(np.full(n, lead, dtype="int8"))
        self.crps.append(crps.astype("float32"))
        self.crps_ref.append(np.where(has_ref, crps_ref, np.nan).astype("float32"))
        self.obs.append(obs.astype("float32"))
        self.fc.append(fc.astype("float32"))

    def add_rps(self, lead, idx, rps, rps_ref, n_total):
        """RPS covers a subset of the pairs, so it is scattered back by index."""
        a = np.full(n_total, np.nan, dtype="float32")
        b = np.full(n_total, np.nan, dtype="float32")
        a[idx] = rps
        b[idx] = rps_ref
        self.rps.append(a)
        self.rps_ref.append(b)

    def pad_rps(self, n_total):
        self.rps.append(np.full(n_total, np.nan, dtype="float32"))
        self.rps_ref.append(np.full(n_total, np.nan, dtype="float32"))

    def write(self, out_dir, stem) -> int:
        import pyarrow as pa
        if not self.gid:
            return 0
        cols = {f: np.concatenate(getattr(self, f)) for f in self.__slots__}
        out_dir.mkdir(parents=True, exist_ok=True)
        pq.write_table(pa.table(cols), out_dir / f"{stem}.parquet",
                       compression="zstd")
        return len(cols["gid"])


def score_file(path: str, acc: Accum, obs_key, obs_q, clim_key, clim_Q, wts,
               rng, boxes=None, thr_key=None, thr_val=None, rel=None,
               per=None, fth_key=None, fth_val=None) -> tuple[int, int]:
    lo_i, hi_i, w = wts
    date = dt.datetime.strptime(_Path(path).stem, "%Y%m%d").date()
    init_day = (date - EPOCH).days
    z = np.load(path)
    q, gids = z["q"], z["gid"].astype("int64")
    if q.size == 0:
        return 0, 0
    # 120 three-hourly steps -> 15 daily values, median of each 8. That is what
    # `assemble --summary median` does and what the app does.
    daily = np.nanmedian(q.reshape(q.shape[0], C.N_MEMBERS, 15, 8), axis=3)

    scored = skipped = 0
    for lead in range(15):
        target = init_day + lead
        po, oko = lookup(obs_key, gids * 100000 + target)
        doy = (EPOCH + dt.timedelta(days=int(target))).timetuple().tm_yday
        pc, okc = lookup(clim_key, gids * 1000 + doy)

        mem = daily[:, :, lead].astype("float64")
        good = oko & np.isfinite(mem).all(axis=1)
        y_all = np.where(oko, obs_q[po], np.nan)
        good &= np.isfinite(y_all)
        sel = np.nonzero(good)[0]
        skipped += int(oko.sum() - sel.size)
        if sel.size == 0:
            continue

        M, y = mem[sel], y_all[sel]
        crps, crps_fair, spread, mae = crps_batch(M, y)

        # Reference: resample this batch's quantiles onto the uniform p grid.
        crps_ref = np.zeros(sel.size)
        has_ref = okc[sel]
        if has_ref.any():
            rows = clim_Q[pc[sel][has_ref]].astype("float32")
            ref = rows[:, lo_i] * (1.0 - w) + rows[:, hi_i] * w
            crps_ref[has_ref], _, _, _ = crps_batch(ref.astype("float64"),
                                                    y[has_ref])

        # Brier. The members are compared to the MODEL's return levels, the
        # observation to the GAUGE's -- see the note at the top of the file.
        #
        # p is the share of members above the model's level -- the forecast's
        # own probability, with no calibration applied. o is whether the gauge
        # passed its own level. The score is (p - o)^2, and binning p against o
        # is what makes the reliability and resolution terms readable rather
        # than just a total.
        pt, okt = lookup(thr_key, gids[sel])
        pf, okf = lookup(fth_key, gids[sel])
        for li in range(len(BRIER_LEVELS)):
            lv = np.where(okt, thr_val[pt, li], np.nan)       # gauge, for obs
            lf = np.where(okf, fth_val[pf, li], np.nan)       # model, for members
            good_t = (okt & np.isfinite(lv) & (lv > 0)
                      & okf & np.isfinite(lf) & (lf > 0))
            if not good_t.any():
                continue
            jj = np.nonzero(good_t)[0]
            p = (M[jj] > lf[jj, None]).mean(axis=1)
            o = (y[jj] > lv[jj]).astype("float64")
            acc.add_brier(gids[sel][jj], lead, li, p, o)
            b = np.minimum((p * 10).astype(int), PROB_BINS - 1)
            for k in range(PROB_BINS):
                mk = b == k
                if mk.any():
                    rel.add(lead, li, k, int(mk.sum()), float(o[mk].sum()),
                            float(p[mk].sum()))

        # RPS over the return-period categories: below RP2, RP2-RP5, RP5-RP10,
        # above RP10. Brier asks one yes/no question at one level; RPS asks all
        # of them at once and -- unlike Brier -- charges a near miss less than a
        # far one, which is the property that matters when the categories are
        # ordered. Three thresholds give three terms; the last category is
        # whatever is left.
        if thr_key is not None:
            pt2, okt2 = lookup(thr_key, gids[sel])
            pf2, okf2 = lookup(fth_key, gids[sel])
            lv = np.where(okt2[:, None], thr_val[pt2], np.nan)
            lf = np.where(okf2[:, None], fth_val[pf2], np.nan)
            useable = (okt2 & np.isfinite(lv).all(axis=1) & (lv > 0).all(axis=1)
                       & okf2 & np.isfinite(lf).all(axis=1)
                       & (lf > 0).all(axis=1))
            jj = np.nonzero(useable)[0]
            if jj.size:
                L = lv[jj]                                   # (k, 3) gauge
                Lf = lf[jj]                                  # (k, 3) model
                # The forecast's categories are its own return-period bands;
                # the observation's and climatology's are the gauge's. Both
                # sides answer "which band of its own distribution is this in".
                Fm = (M[jj][:, :, None] <= Lf[:, None, :]).mean(axis=1)
                Oo = (y[jj][:, None] <= L).astype("float64")
                rps = ((Fm - Oo) ** 2).sum(axis=1)
                # the same question put to climatology, from its quantiles
                rps_ref = np.full(jj.size, np.nan)
                hr = okc[sel][jj]
                if hr.any():
                    rows = clim_Q[pc[sel][jj][hr]].astype("float32")
                    ref = rows[:, lo_i] * (1.0 - w) + rows[:, hi_i] * w
                    Fc = (ref[:, :, None] <= L[hr][:, None, :]).mean(axis=1)
                    rps_ref[hr] = ((Fc - Oo[hr]) ** 2).sum(axis=1)
                acc.add_rps(gids[sel][jj], lead, rps, rps_ref)
                if per is not None:
                    per.add_rps(lead, jj, rps, rps_ref, sel.size)
            elif per is not None:
                per.pad_rps(sel.size)
        elif per is not None:
            per.pad_rps(sel.size)

        below = (M < y[:, None]).sum(axis=1)
        equal = (M == y[:, None]).sum(axis=1)
        rank = below + np.where(equal > 0,
                                rng.integers(0, np.maximum(equal, 1) + 1), 0)
        fc = M.mean(axis=1)
        var = M.var(axis=1, ddof=1)
        acc.add_batch(gids[sel], lead, crps, crps_fair, crps_ref, mae, spread,
                      (fc - y) ** 2, var, y, fc, rank, has_ref)
        if per is not None:
            per.add(gids[sel], lead, crps, crps_ref, y, fc, has_ref)
        if boxes is not None and lead == boxes.lead:
            # Five numbers an ensemble can be drawn with, against the truth.
            qs = np.percentile(M, [0, 20, 50, 80, 100], axis=1)
            boxes.add(gids[sel], y, qs)
        scored += sel.size
    return scored, skipped


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--limit", type=int, default=0, help="score only N dates")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--box-lead", type=int, default=3,
                    help="lead day whose per-case ensembles are kept for the panel")
    ap.add_argument("--box-cap", type=int, default=60,
                    help="max cases kept per gauge; 0 disables the capture")
    ap.add_argument("--per-init", action="store_true", default=True,
                    help="also write one parquet per init date, keeping the "
                         "init axis the main accumulator sums away")
    ap.add_argument("--no-per-init", dest="per_init", action="store_false")
    args = ap.parse_args()

    C.ensure_out()
    obs_p = C.OUT / "observed_grid.parquet"
    clim_p = C.OUT / "climatology_q.parquet"
    for p in (obs_p, clim_p):
        if not p.exists():
            raise SystemExit(f"missing {p} -- run `run.py grid-inputs` first")

    t0 = time.time()
    print("loading observations ...", flush=True)
    obs_key, obs_q = load_observed(obs_p)
    print(f"  {obs_key.size:,} gauge-days   {time.time()-t0:.0f}s", flush=True)
    print("loading climatology ...", flush=True)
    clim_key, clim_Q, wts = load_climatology(clim_p)
    print(f"  {clim_key.size:,} references   {time.time()-t0:.0f}s", flush=True)

    files = sorted(glob.glob(str(C.EXTRACTS / "*.npz")))
    if args.limit:
        files = files[: args.limit]
    print(f"scoring {len(files):,} init dates", flush=True)

    thr_p = C.OUT / "gauges_grid.parquet"
    fth_p = C.OUT / MODEL_THRESHOLDS
    thr_key = thr_val = fth_key = fth_val = None
    if thr_p.exists():
        thr_key, thr_val = load_thresholds(thr_p)
        print(f"  {thr_key.size:,} gauge return-level fits "
              f"(observation side)", flush=True)
    else:
        print(f"note: {thr_p} absent -- no Brier, no reliability", flush=True)
    if thr_key is not None:
        if not fth_p.exists():
            raise SystemExit(
                f"missing {fth_p} -- run `s4c_model_rp.py` first.\n"
                f"The forecast side is thresholded on the model's own return "
                f"levels; scoring it on the gauge's would charge the forecast "
                f"for the model's bias.")
        fth_key, fth_val = load_thresholds(fth_p)
        ok = np.isfinite(fth_val[:, 0]) & (fth_val[:, 0] > 0)
        print(f"  {int(ok.sum()):,} model return-level fits "
              f"(forecast side)", flush=True)

    rel = Reliability()
    acc = Accum()
    boxes = Boxes(args.box_lead, args.box_cap) if args.box_cap else None
    rng = np.random.default_rng(args.seed)
    scored = skipped = 0
    for n, f in enumerate(files, 1):
        per = PerInit() if args.per_init else None
        s, k = score_file(f, acc, obs_key, obs_q, clim_key, clim_Q, wts, rng,
                          boxes, thr_key, thr_val, rel, per, fth_key, fth_val)
        if per is not None:
            per.write(C.OUT / PER_INIT_DIR, _Path(f).stem)
        scored += s; skipped += k
        el = time.time() - t0
        print(f"  {n}/{len(files)}  {_Path(f).stem}  {scored:,} scored  "
              f"{el/60:.1f} min  eta {(len(files)-n)*el/n/60:.1f} min", flush=True)

    import pyarrow as pa
    keys = sorted(acc.key, key=lambda k: acc.key[k])
    cols = list(zip(*acc.rows))
    names = ["n", "crps", "crps_fair", "crps_ref", "mae", "spread",
             "sum_err2", "sum_var", "sum_obs", "sum_fc", "n_ref"]
    tbl = pa.Table.from_pydict({
        "gid": pa.array([k[0] for k in keys], pa.int64()),
        "lead": pa.array([k[1] for k in keys], pa.int8()),
        **{nm: pa.array(c) for nm, c in zip(names, cols)},
        "rank_counts": pa.array([r.tolist() for r in acc.rank],
                                pa.list_(pa.int64())),
    })
    out = C.OUT / SCORES_GRID
    pq.write_table(tbl, out, compression="zstd")
    print(f"\nwrote {out}")
    print(f"  {tbl.num_rows:,} (gauge, lead) rows over "
          f"{len({k[0] for k in keys}):,} gauges")
    print(f"  {scored:,} forecast-observation pairs scored, {skipped:,} skipped")
    print(f"  {out.stat().st_size/1e6:,.1f} MB, {(time.time()-t0)/60:.1f} min")

    if thr_key is not None:
        ra = np.stack([acc.rps[acc.key[k]] for k in keys])
        for nm, col in (("rps_n", ra[:, 0]), ("rps", ra[:, 1]),
                        ("rps_ref_n", ra[:, 2]), ("rps_ref", ra[:, 3])):
            tbl = tbl.append_column(nm, pa.array(col))
        bcols = {}
        for li, rp in enumerate(BRIER_LEVELS):
            arr = np.stack([acc.brier[acc.key[k]][li] for k in keys])
            bcols[f"bs_n_rp{rp}"] = pa.array(arr[:, 0])
            bcols[f"bs_rp{rp}"] = pa.array(arr[:, 1])
            bcols[f"bs_sump_rp{rp}"] = pa.array(arr[:, 2])
            bcols[f"bs_sumo_rp{rp}"] = pa.array(arr[:, 3])
        tbl = tbl.append_column("_", pa.array([0] * tbl.num_rows)).drop(["_"])
        for nm, col in bcols.items():
            tbl = tbl.append_column(nm, col)
        # WHICH DATES THIS RESTS ON, recorded in the file itself.
        # Without it the reader has to infer the sample from max(n) and guess
        # the calendar span, and a page that cannot state its own sample will
        # eventually overstate it -- which is exactly what happened once.
        stems = sorted(_Path(f).stem for f in files)
        tbl = tbl.replace_schema_metadata({
            b"inits": str(len(stems)).encode(),
            b"first_init": (stems[0] if stems else "").encode(),
            b"last_init": (stems[-1] if stems else "").encode(),
        })
        pq.write_table(tbl, out, compression="zstd")

        rk = sorted(rel.d)
        rp_of = {i: rp for i, rp in enumerate(BRIER_LEVELS)}
        rt = pa.Table.from_pydict({
            "lead": pa.array([k[0] for k in rk], pa.int8()),
            "level": pa.array([rp_of[k[1]] for k in rk], pa.int16()),
            "bin": pa.array([k[2] for k in rk], pa.int8()),
            "n": pa.array([rel.d[k][0] for k in rk]),
            "events": pa.array([rel.d[k][1] for k in rk]),
            "sum_p": pa.array([rel.d[k][2] for k in rk]),
        })
        rp_out = C.OUT / RELIABILITY_GRID
        pq.write_table(rt, rp_out, compression="zstd")
        print(f"wrote {rp_out}  ({rt.num_rows:,} (lead, level, bin) rows)")

    if boxes is not None and boxes.gid:
        bq = np.array(boxes.q, dtype="float32")
        bt = pa.Table.from_pydict({
            "gid": pa.array(boxes.gid, pa.int64()),
            "obs": pa.array(boxes.obs, pa.float32()),
            "qmin": pa.array(bq[:, 0]), "q20": pa.array(bq[:, 1]),
            "q50": pa.array(bq[:, 2]), "q80": pa.array(bq[:, 3]),
            "qmax": pa.array(bq[:, 4]),
        }, metadata={b"lead": str(boxes.lead).encode(),
                     b"cap": str(boxes.cap).encode()})
        bp = C.OUT / BOXES_GRID
        pq.write_table(bt, bp, compression="zstd")
        print(f"wrote {bp}  ({bt.num_rows:,} cases at lead {boxes.lead} over "
              f"{len(boxes.seen):,} gauges, {bp.stat().st_size/1e6:,.1f} MB)")


if __name__ == "__main__":
    main()
