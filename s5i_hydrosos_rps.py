"""RPS over HydroSOS-like status categories, for every gauge and every day.

The return-period RPSS answers "did it warn of the flood".  It can only be
asked where a Gumbel fit exists, it nulls wherever the window held no
exceedance, and its climatological reference puts ~98.6% of its mass in the
bottom band -- so the reference is right by default most days and the skill
score sits on zero.  See the guard in `rps.ts` and the degeneracy on the
every-day grid, where 48.5% of gauges score exactly 1.0.

This asks a different question on the same forecasts: did the ensemble put the
flow in the right STATUS band.  Bands after WMO HydroSOS, by percentile of that
river's own record for that time of year:

    0  low flow        Q <= 0.10
    1  below normal    0.10 < Q < 0.25
    2  normal          0.25 <= Q <= 0.75
    3  above normal    0.75 < Q < 0.90
    4  high flow       Q >= 0.90

WHY THE REFERENCE STOPS BEING A PROBLEM.  The band edges ARE the climatological
percentiles, so climatology's category probabilities are 0.10/0.15/0.50/0.15/
0.10 by construction -- known, not estimated.  RPS_clim is then a closed form
in the observed band alone (1.445 / 0.645 / 0.145 / 0.645 / 1.445), it is never
near zero, and no guard is needed because no window can make the reference
right by default.

THIS IS NOT A FLOOD SCORE, and must not be read as one.  "High flow" is the top
10% of days, about 36 a year; the RP2 band is the top 0.4%.  A model that
places the status band perfectly can still miss every flood.  Run it beside a
flood-oriented score, not instead of one.

NOR IS IT HydroSOS, and the reason is narrower than it first looks.  WMO's own
pages give the five-category table and its cut points and NOTHING ELSE: they do
not define what Q is measured against, over what averaging period, or against
which reference record.  The operational portal appears to work on monthly
flow; this works on daily values at 1-15 day leads.  So the BANDS are HydroSOS
and everything that turns a discharge into a band here is a local choice --
each side's own day-of-year record over a +/- 15 day window.  Call it
HydroSOS-LIKE and do not set it against a WMO product.  The methodology
document that would settle the rest is linked from the implementation page as
a SharePoint folder and was not read.

TWO AXES, BOTH KEPT.  `rps_model` classifies members on the retrospective's
day-of-year percentiles (stage 4e) and the observation on the GAUGE's, which is
the split-threshold convention stage 5c already uses.  `rps_gauge` classifies
BOTH on the gauge's.

**THE MODEL AXIS DOES NOT DO WHAT IT WAS BUILT TO DO, AND THE NUMBERS BELOW ARE
NOT A SKILL RESULT.**  It was meant to absorb the model's magnitude bias so that
only band placement was scored.  Measured on 1.96M gauge-days it does not: the
forecast ensemble and the reanalysis-driven retrospective are DIFFERENT
distributions, so the transform cancels the retrospective's bias, not the
forecast's.  The ensemble puts 29.4% of its mass in "low flow" where only 12.3%
of days are low, and pooled RPSS comes out -0.67 (model axis) / -0.84 (gauge
axis).

That is miscalibration, not absence of information.  Discrimination is real --
when the ensemble loads "high flow" the observed band is high 18.6% of the time
against a 7.9% base rate, a 2.35x lift -- and the giveaway is the lead curve,
which IMPROVES from -0.83 at lead 0 to -0.60 at lead 11.  Skill does not do
that; a sharp short-lead ensemble is punished hardest for a fixed offset while
a wide long-lead one accidentally hedges it.  Remove the offset in sample and
the same forecasts give +0.078 at lead 0 decaying to +0.027 at lead 14.

The fix is the forecast's OWN lead-dependent climatology, which a 2.4-year
archive cannot support -- DEFERRED BY THE USER 2026-12-04 until the reforecasts
exist.  Until then: quote the -0.67 only with the calibration caveat attached,
never as the model's skill, and prefer the discrimination figures, which the
miscalibration does not touch.
"""
from __future__ import annotations

import argparse
import datetime as dt
import glob
import sys as _sys
import time
from pathlib import Path as _Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import config as C

OUT_NAME = "hydrosos_rps.parquet"
JOINT_NAME = "hydrosos_joint.parquet"
DISC_NAME = "hydrosos_discrimination.parquet"
EPOCH = dt.date(1970, 1, 1)
NBANDS = 5
MAX_LEAD = 15

# Discrimination accumulator shape.
#
# RPS is four yes/no questions stacked -- above the 10th, 25th, 75th, 90th
# percentile -- so each boundary gets its own reliability table: bin the
# forecast probability, count the days and count what happened.  The forecast's
# VALUE is only ever used to choose the bin, never to score, which is exactly
# why the result survives the miscalibration that sinks the RPSS.
#
# Five equal-width bins.  Resolution estimated from a thin sample is biased
# UPWARD -- noise between bins looks like separation -- and the bias runs about
# K*obar*(1-obar)/N.  At ~216 days per gauge per LEAD that is a quarter to a
# half of the signal here; pooled over all fifteen leads (~3,250 days) it is a
# couple of percent.  So leads are grouped, not kept apart, and the groups are
# stored as RAW COUNTS so that summing them back to a single pooled estimate is
# exact rather than an average of ratios.
NBIN = 5
NGROUP = 3                                  # leads 0-4, 5-9, 10-14
BIN_EDGES = np.linspace(0.0, 1.0, NBIN + 1)

# Climatological band probabilities, exact by construction.
CLIM_P = np.array([0.10, 0.15, 0.50, 0.15, 0.10])
CLIM_CDF = np.cumsum(CLIM_P)[:-1]                      # 0.10 0.25 0.75 0.90
# RPS of climatology against each observed band -- the closed form.
_steps = np.arange(NBANDS - 1)[None, :]
CLIM_RPS = ((CLIM_CDF[None, :]
             - (_steps >= np.arange(NBANDS)[:, None]).astype(float)) ** 2).sum(axis=1)


def bands_from_edges(values, edges):
    """Band index 0..4 from the four percentile edges.

    `>=` throughout, matching `categoryOf` in the app rather than HydroSOS's
    own edge text, which is inconsistent between its bands anyway (the normal
    range is printed closed while the ones either side are open).  It moves a
    vanishing number of cases and keeps one convention across the codebase.
    """
    b = np.zeros(values.shape, dtype="int8")
    for i in range(edges.shape[-1]):
        b = np.where(values >= edges[..., i], i + 1, b)
    return b


def load_gauge_edges(path: _Path):
    """(gauge, doy) -> the four HydroSOS edges, from the stored 18 quantiles.

    q10 and q90 are stored exactly; q25 and q75 sit midway between neighbours
    ten points apart, which is a short interpolation on a grid that is
    deliberately denser in the tails than here.
    """
    t = pq.read_table(path, columns=["gid", "doy", "q10_0", "q20_0", "q30_0",
                                     "q70_0", "q80_0", "q90_0"])
    g = t.column("gid").to_numpy().astype("int64")
    d = t.column("doy").to_numpy().astype("int64")
    col = {c: t.column(c).to_numpy().astype("float32") for c in
           ("q10_0", "q20_0", "q30_0", "q70_0", "q80_0", "q90_0")}
    edges = np.stack([
        col["q10_0"],
        0.5 * (col["q20_0"] + col["q30_0"]),
        0.5 * (col["q70_0"] + col["q80_0"]),
        col["q90_0"],
    ], axis=1)
    key = g * 1000 + d
    order = np.argsort(key)
    return key[order], edges[order]


def load_model_edges(path: _Path):
    t = pq.read_table(path)
    g = t.column("gid").to_numpy().astype("int64")
    d = t.column("doy").to_numpy().astype("int64")
    edges = np.stack([t.column(c).to_numpy().astype("float32")
                      for c in ("q10", "q25", "q75", "q90")], axis=1)
    key = g * 1000 + d
    order = np.argsort(key)
    return key[order], edges[order]


def load_observed(path: _Path):
    t = pq.read_table(path)
    g = t.column("gid").to_numpy().astype("int64")
    d = t.column("day").to_numpy().astype("int64")
    q = t.column("discharge").to_numpy().astype("float64")
    key = g * 100000 + d
    order = np.argsort(key)
    return key[order], q[order]


def lookup(sorted_keys: np.ndarray, want: np.ndarray):
    pos = np.searchsorted(sorted_keys, want)
    ok = pos < sorted_keys.size
    pos_c = np.clip(pos, 0, max(sorted_keys.size - 1, 0))
    ok &= sorted_keys[pos_c] == want
    return pos_c, ok


def rps_from_probs(probs, obs_band):
    """Sum over band boundaries of (cumulative forecast - cumulative obs)^2."""
    cum_f = np.cumsum(probs, axis=1)[:, :-1]
    cum_o = (np.arange(NBANDS - 1)[None, :] >= obs_band[:, None]).astype(float)
    return ((cum_f - cum_o) ** 2).sum(axis=1)


class Accum:
    """Per (gid, lead) sums. Additive, so a partial run is a smaller sample.

    Dense rather than a dict keyed by (gid, lead): the full archive scores
    ~22,400 gauges x 15 leads x 229 init dates, and a Python-level loop over
    that is tens of millions of dict lookups.  Every scored gauge has an
    observation by construction, so the gauge axis is known up front and
    `np.add.at` can do the whole batch at once.
    """

    def __init__(self, all_gids: np.ndarray):
        self.gids = np.unique(all_gids).astype("int64")
        self.sums = np.zeros((self.gids.size, MAX_LEAD, 4))
        self.joint = np.zeros((MAX_LEAD, NBANDS, NBANDS))
        self.obs_count = np.zeros((MAX_LEAD, NBANDS))
        # (gauge, lead group, boundary, probability bin) -> days, events, summed p
        self.disc = np.zeros(
            (self.gids.size, NGROUP, NBANDS - 1, NBIN, 3), dtype="float32")

    def add(self, gids, lead, rps_m, rps_g, rps_c):
        row = np.searchsorted(self.gids, gids)
        np.add.at(self.sums, (row, lead, 0), 1.0)
        np.add.at(self.sums, (row, lead, 1), rps_m)
        np.add.at(self.sums, (row, lead, 2), rps_g)
        np.add.at(self.sums, (row, lead, 3), rps_c)

    def add_disc(self, gids, lead, p_above, o_above):
        """Bin each boundary's forecast probability and record the outcome.

        `p_above[:, k]` is the share of the 51 members above boundary k --
        the forecast's own probability, uncalibrated.  `o_above[:, k]` is
        whether the gauge actually was.  Nothing here subtracts the two; the
        probability only picks a column.
        """
        row = np.searchsorted(self.gids, gids)
        grp = min(lead // 5, NGROUP - 1)
        for k in range(NBANDS - 1):
            b = np.clip((p_above[:, k] * NBIN).astype("int64"), 0, NBIN - 1)
            np.add.at(self.disc, (row, grp, k, b, 0), 1.0)
            np.add.at(self.disc, (row, grp, k, b, 1), o_above[:, k].astype("float64"))
            np.add.at(self.disc, (row, grp, k, b, 2), p_above[:, k])

    def disc_table(self):
        """Non-empty (gauge, group, boundary, bin) cells only."""
        hit = self.disc[..., 0] > 0
        gi, gr, bo, bi = np.nonzero(hit)
        return (self.gids[gi], gr, bo, bi,
                self.disc[..., 0][hit], self.disc[..., 1][hit],
                self.disc[..., 2][hit])

    def table(self):
        n = self.sums[:, :, 0]
        hit = n > 0
        g = np.repeat(self.gids, MAX_LEAD).reshape(-1, MAX_LEAD)[hit]
        l = np.tile(np.arange(MAX_LEAD), self.gids.size).reshape(-1, MAX_LEAD)[hit]
        return g, l, self.sums[hit]


def score_file(path, acc, obs_key, obs_q, ge_key, ge_val, me_key, me_val):
    date = dt.datetime.strptime(_Path(path).stem, "%Y%m%d").date()
    init_day = (date - EPOCH).days
    z = np.load(path)
    q, gids = z["q"], z["gid"].astype("int64")
    if q.size == 0:
        return 0, 0
    # 120 three-hourly steps -> 15 daily values, median of each 8, exactly as
    # stage 5c and the app do.
    daily = np.nanmedian(q.reshape(q.shape[0], C.N_MEMBERS, 15, 8), axis=3)

    scored = skipped = 0
    for lead in range(MAX_LEAD):
        target = init_day + lead
        doy = (EPOCH + dt.timedelta(days=int(target))).timetuple().tm_yday
        po, oko = lookup(obs_key, gids * 100000 + target)
        pg, okg = lookup(ge_key, gids * 1000 + doy)
        pm, okm = lookup(me_key, gids * 1000 + doy)

        mem = daily[:, :, lead].astype("float64")
        y = np.where(oko, obs_q[po], np.nan)
        ge = np.where(okg[:, None], ge_val[pg], np.nan).astype("float64")
        me = np.where(okm[:, None], me_val[pm], np.nan).astype("float64")

        good = (oko & okg & okm & np.isfinite(y)
                & np.isfinite(mem).all(axis=1)
                & np.isfinite(ge).all(axis=1) & np.isfinite(me).all(axis=1))
        sel = np.nonzero(good)[0]
        skipped += int(gids.size - sel.size)
        if sel.size == 0:
            continue

        obs_band = bands_from_edges(y[sel], ge[sel])
        b_model = bands_from_edges(mem[sel], me[sel][:, None, :])
        b_gauge = bands_from_edges(mem[sel], ge[sel][:, None, :])

        def probs_of(b):
            p = np.zeros((b.shape[0], NBANDS))
            for k in range(NBANDS):
                p[:, k] = (b == k).sum(axis=1)
            return p / p.sum(axis=1, keepdims=True)

        p_model, p_gauge = probs_of(b_model), probs_of(b_gauge)
        rps_m = rps_from_probs(p_model, obs_band)
        rps_g = rps_from_probs(p_gauge, obs_band)
        rps_c = CLIM_RPS[obs_band]

        acc.add(gids[sel], lead, rps_m, rps_g, rps_c)

        # RPS is four yes/no questions stacked: P(above boundary k) is one
        # minus the cumulative band probability up to k, and the gauge was
        # above boundary k exactly when its band index exceeds k.
        p_above = 1.0 - np.cumsum(p_model, axis=1)[:, :NBANDS - 1]
        o_above = obs_band[:, None] > np.arange(NBANDS - 1)[None, :]
        acc.add_disc(gids[sel], lead, p_above, o_above)
        for k in range(NBANDS):
            m = obs_band == k
            if m.any():
                acc.joint[lead, k] += p_model[m].sum(axis=0)
                acc.obs_count[lead, k] += int(m.sum())
        scored += sel.size
    return scored, skipped


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--inits", type=int, default=0,
                    help="score only this many init dates, spread evenly")
    ap.add_argument("--out-name", default=OUT_NAME)
    args = ap.parse_args()

    obs_p = C.OUT / "observed_grid.parquet"
    ge_p = C.OUT / "climatology_q.parquet"
    me_p = C.OUT / "model_climatology_q.parquet"
    for p in (obs_p, ge_p, me_p):
        if not p.exists():
            raise SystemExit(f"missing {p}")

    print("  loading observations ...", flush=True)
    obs_key, obs_q = load_observed(obs_p)
    print(f"    {obs_key.size:,} gauge-days", flush=True)
    print("  loading gauge day-of-year edges ...", flush=True)
    ge_key, ge_val = load_gauge_edges(ge_p)
    print(f"    {ge_key.size:,} rows", flush=True)
    print("  loading model day-of-year edges ...", flush=True)
    me_key, me_val = load_model_edges(me_p)
    print(f"    {me_key.size:,} rows", flush=True)

    files = sorted(glob.glob(str(C.EXTRACTS / "*.npz")))
    if args.inits and args.inits < len(files):
        idx = np.linspace(0, len(files) - 1, args.inits).round().astype(int)
        files = [files[i] for i in sorted(set(idx.tolist()))]
    print(f"  {len(files)} init dates", flush=True)

    acc = Accum(obs_key // 100000)
    t0 = time.time()
    tot_s = tot_k = 0
    for i, f in enumerate(files, 1):
        s, k = score_file(f, acc, obs_key, obs_q, ge_key, ge_val, me_key, me_val)
        tot_s += s
        tot_k += k
        el = time.time() - t0
        print(f"    [{i}/{len(files)}] {_Path(f).stem}  scored {s:,}  "
              f"{el:,.0f}s  eta {el / i * (len(files) - i):,.0f}s", flush=True)

    g_out, l_out, arr = acc.table()
    tbl = pa.table({
        "gid": pa.array(g_out.astype("int64")),
        "lead": pa.array(l_out.astype("int32")),
        "n": pa.array(arr[:, 0].astype("int64")),
        "sum_rps_model": pa.array(arr[:, 1]),
        "sum_rps_gauge": pa.array(arr[:, 2]),
        "sum_rps_clim": pa.array(arr[:, 3]),
    })
    pq.write_table(tbl, C.OUT / args.out_name, compression="zstd")

    L, O, F = np.meshgrid(np.arange(MAX_LEAD), np.arange(NBANDS),
                          np.arange(NBANDS), indexing="ij")
    pq.write_table(pa.table({
        "lead": pa.array(L.ravel().astype("int32")),
        "obs_band": pa.array(O.ravel().astype("int8")),
        "fcst_band": pa.array(F.ravel().astype("int8")),
        "mass": pa.array(acc.joint.ravel()),
        "obs_n": pa.array(acc.obs_count[L, O].ravel()),
    }), C.OUT / JOINT_NAME, compression="zstd")

    dg, dgr, dbo, dbi, dn, do, dp = acc.disc_table()
    dtbl = pa.table({
        "gid": pa.array(dg.astype("int64")),
        "lead_group": pa.array(dgr.astype("int8")),      # 0 = leads 0-4, etc.
        "boundary": pa.array(dbo.astype("int8")),        # 0 = above the 10th pct
        "bin": pa.array(dbi.astype("int8")),
        "n": pa.array(dn.astype("float64")),             # days in this cell
        "o": pa.array(do.astype("float64")),             # of which the event happened
        "sum_p": pa.array(dp.astype("float64")),         # summed forecast probability
    })
    dtbl = dtbl.replace_schema_metadata({
        "bin_edges": ",".join(f"{x:.3f}" for x in BIN_EDGES),
        "lead_groups": "0-4,5-9,10-14",
        "boundaries": "p10,p25,p75,p90",
        "note": ("raw counts -- sum n and o across lead_group before computing "
                 "resolution; pooling the ratios instead is not the same number"),
    })
    pq.write_table(dtbl, C.OUT / DISC_NAME, compression="zstd")

    print(f"\nwrote {args.out_name}: {tbl.num_rows:,} gauge-lead rows, "
          f"{np.unique(g_out).size:,} gauges")
    print(f"wrote {DISC_NAME}: {dtbl.num_rows:,} reliability cells, "
          f"{np.unique(dg).size:,} gauges")
    print(f"  scored {tot_s:,} gauge-days, skipped {tot_k:,}")
    if tot_s:
        print(f"  pooled RPSS, model axis: "
              f"{1 - arr[:,1].sum()/arr[:,3].sum():.4f}")
        print(f"  pooled RPSS, gauge axis: "
              f"{1 - arr[:,2].sum()/arr[:,3].sum():.4f}")


if __name__ == "__main__":
    main()
