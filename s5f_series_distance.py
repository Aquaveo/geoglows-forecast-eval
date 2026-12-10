"""Stage 5f -- Series Distance (Ehret & Zehe 2011), computed on every member.

WHY PER MEMBER. Every other hydrograph metric in this pipeline is computed at a
fixed verification time: the 51 member values on day d against the gauge on day
d. That comparison is vertical, so a forecast that got the size right and the
day wrong scores the same as one that got the day right and the size wrong.
Series Distance exists to separate those two, by matching the RISING LIMB of one
hydrograph to the rising limb of the other and measuring the offset along both
axes.

Doing that on the pointwise median throws the separation away before it starts.
The median line is not a hydrograph any member produced: member peak times span
4.75 days here, so the line's limbs are the smeared average of 51 limbs that
each rise at a different moment. It loses 19% of peak height and 22% of mean to
that smearing. A limb-matching metric applied to it measures the smearing.

So the distance is computed for each member separately and the 51 values are
summarised afterwards. The line's own value is kept beside them, and so is the
retrospective's, which turns the same three components into a blame split: what
the model driven by reanalysis also gets wrong is the model's.

WHAT IS A REDUCTION OF THE PUBLISHED METHOD, AND WHY. The gauge record is daily
-- modal gap 24 h -- so even though the forecast is 3-hourly the comparison has
to be daily, and a flood window is about 15 points. The paper segments a long
record into many rise/fall limbs and matches them in sequence. At 15 points
there is one rise and one fall worth speaking of, so this matches the DOMINANT
limb pair: the rise into each series' own largest peak in the window, and the
fall out of it. Segments below a prominence floor are not invented. That is a
reduction, not the full method, and a longer record would deserve the full one.

WHY PERCENTILE SPACE. Amplitude in m3/s cannot be pooled across gauges -- the
same number is a drought on one river and a flood on another -- and the model's
discharge is not on the gauge's scale, a median 0.75x at RP2 with a p10-p90 of
0.28-2.69. So both series are mapped onto their OWN flow-duration curve before
anything is measured: the observation onto the gauge's, the members and the
retrospective onto the model's. The amplitude component is then in percentile
points and means the same thing everywhere, which is the same argument that
split the Brier thresholds in stage 4c. The m3/s peak ratio is carried too, for
anyone who wants the raw number.

    GAUGE_EVAL_OUT=<event run> GAUGE_EVAL_FDC=<grid run>/fdc.parquet \\
        python -I s5f_series_distance.py [out.parquet] [n_files]

It wants an EVENT run: inventory.parquet for the windows, observed.parquet for
the hydrograph, extracts/ for the members.
"""
from __future__ import annotations

import datetime as dt
import glob
import os
import sys
import time
from pathlib import Path as _Path

import duckdb
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

sys.path.insert(0, str(_Path(__file__).resolve().parent))
import config as C

RUN = str(C.OUT)
OUT = sys.argv[1] if len(sys.argv) > 1 else str(C.OUT / "series_distance.parquet")
NF = int(sys.argv[2]) if len(sys.argv) > 2 else 0
FDC = _Path(os.environ.get("GAUGE_EVAL_FDC", str(C.OUT / "fdc.parquet")))

EPOCH = dt.date(1970, 1, 1)
TOL = 2            # the scorer's flood-window tolerance, in days
MINWIN = 5         # a rise and a fall need room; below this there is no shape
MINMEM = 40        # members finite across the whole window
NP_ = 101          # flow-duration curve breakpoints
K = 11             # relative positions a matched limb is compared at
EVENT_PCT = 90.0   # "an event is happening" -- in each series' own percentiles
PROM = 4.0         # a limb shallower than this (percentile points) is noise


# ---------------------------------------------------------------- percentiles
def to_pct(curve: np.ndarray, vals: np.ndarray) -> np.ndarray:
    """Where each flow sits on its own record, 0-100. Shape is preserved."""
    flat = np.interp(vals.ravel(), curve, np.arange(NP_, dtype="float64"),
                     left=0.0, right=100.0)
    return flat.reshape(vals.shape)


# ------------------------------------------------------------------ the metric
def limbs(y: np.ndarray):
    """For each row, the dominant peak and the limb that rises into and falls
    out of it.

    Vectorised over rows because this runs on 51 members at a time and 16 M
    member-hydrographs in a Python loop is hours rather than minutes.
    """
    n, w = y.shape
    idx = np.arange(w)[None, :]
    pk = np.argmax(y, axis=1)[:, None]
    big = np.inf
    # the lowest point at or before the peak, and at or after it
    st = np.where(idx <= pk, y, big).argmin(axis=1)
    en = np.where(idx >= pk, y, big).argmin(axis=1)
    return pk.ravel(), st, en


def sample(y: np.ndarray, lo: np.ndarray, hi: np.ndarray, u: np.ndarray):
    """Each row sampled at K positions spread between its own lo and hi.

    A limb of zero length (the peak sits on the window edge) samples the single
    point, which makes its amplitude difference well defined and its timing
    contribution zero rather than NaN.
    """
    pos = lo[:, None] + (hi - lo)[:, None] * u[None, :]
    f = np.floor(pos).astype(np.int64)
    c = np.minimum(f + 1, y.shape[1] - 1)
    t = pos - f
    a = np.take_along_axis(y, f, axis=1)
    b = np.take_along_axis(y, c, axis=1)
    return a + (b - a) * t


def series_distance(sim: np.ndarray, obs: np.ndarray):
    """Occurrence, amplitude and timing for each row of `sim` against `obs`.

    Both are in percentile units on a daily grid. `obs` is one row, broadcast.

    occ  share of the window where the two disagree about whether an event is
         under way -- the component that catches a member with no flood at all
    amp  mean absolute difference between MATCHED points on the matched limbs,
         in percentile points: a size error with the timing taken out
    tim  offset between the two peaks, in days, signed (+ is late)
    ov_s days this series spent over its own event threshold
    ov_o days the observation spent over the gauge's

    The last two are what `occ` throws away.  `occ` is symmetric: a member that
    floods for three days too FEW and one that floods for three days too MANY
    score the same.  Keeping the two counts recovers the direction, and nothing
    further has to be stored to split it, because with the window width w
        missed days = (occ*w + ov_o - ov_s) / 2
        extra days  = (occ*w - ov_o + ov_s) / 2
    """
    n, w = sim.shape
    o = np.broadcast_to(obs, (n, w))
    u = np.linspace(0.0, 1.0, K)

    ev_s, ev_o = sim >= EVENT_PCT, o >= EVENT_PCT
    occ = (ev_s != ev_o).mean(axis=1)
    ov_s = ev_s.sum(axis=1).astype("float64")
    ov_o = float(ev_o[0].sum())

    pk_s, st_s, en_s = limbs(sim)
    pk_o, st_o, en_o = limbs(o)

    # a limb too shallow to be a limb: the series has no shape to match
    rise_s = sim[np.arange(n), pk_s] - sim[np.arange(n), st_s]
    rise_o = o[np.arange(n), pk_o] - o[np.arange(n), st_o]
    flat = (rise_s < PROM) | (rise_o < PROM)

    a_rise = np.abs(sample(sim, st_s.astype("float64"), pk_s.astype("float64"), u)
                    - sample(o, st_o.astype("float64"), pk_o.astype("float64"), u))
    a_fall = np.abs(sample(sim, pk_s.astype("float64"), en_s.astype("float64"), u)
                    - sample(o, pk_o.astype("float64"), en_o.astype("float64"), u))
    amp = np.concatenate([a_rise, a_fall], axis=1).mean(axis=1)

    tim = (pk_s - pk_o).astype("float64")
    amp = np.where(flat, np.nan, amp)
    tim = np.where(flat, np.nan, tim)
    return occ, amp, tim, ov_s, ov_o


def q5(a: np.ndarray):
    good = a[np.isfinite(a)]
    if good.size == 0:
        return (np.nan,) * 5
    return tuple(float(v) for v in np.percentile(good, [0, 25, 50, 75, 100]))


# ------------------------------------------------------------------------ main
def main() -> None:
    if not FDC.exists():
        raise SystemExit(f"missing {FDC} -- run `s4d_fdc.py` first")
    con = duckdb.connect()
    con.execute(f"pragma threads={C.DUCKDB_THREADS}")

    inv = con.execute(f"""select gid, eid, start_day, end_day, peak, peak_day,
        rp_class, duration_days from read_parquet('{RUN}/inventory.parquet')
        where peak is not null and peak > 0 and peak_day is not null""").fetchdf()
    INV = {(int(r.gid), float(r.eid)):
           (int(r.start_day), int(r.end_day), float(r.peak), int(r.peak_day),
            int(r.rp_class), int(r.duration_days)) for r in inv.itertuples()}
    print(f"events with a located observed peak: {len(INV):,}")

    print("loading the observed hydrographs ...", flush=True)
    OBS: dict[tuple, dict[int, float]] = {}
    t = con.execute(f"""select gid, eid, day, discharge
        from read_parquet('{RUN}/observed.parquet')
        where discharge is not null""").fetchdf()
    for g, e, d, q in zip(t.gid.to_numpy(), t.eid.to_numpy(),
                          t.day.to_numpy(), t.discharge.to_numpy()):
        OBS.setdefault((int(g), float(e)), {})[int(d)] = float(q)
    print(f"  {len(OBS):,} events carry a series, {len(t):,} daily values")

    RET: dict[tuple, dict[int, float]] = {}
    rp_ = _Path(RUN) / "retrospective.parquet"
    if rp_.exists():
        t = con.execute(f"""select gid, eid, day, retro from read_parquet('{rp_}')
            where retro is not null""").fetchdf()
        for g, e, d, q in zip(t.gid.to_numpy(), t.eid.to_numpy(),
                              t.day.to_numpy(), t.retro.to_numpy()):
            RET.setdefault((int(g), float(e)), {})[int(d)] = float(q)
        print(f"  {len(RET):,} events carry a retrospective series")

    ft = pq.read_table(FDC)
    GC: dict[int, np.ndarray] = {}
    MC: dict[int, np.ndarray] = {}
    for i, g in enumerate(ft.column("gid").to_numpy().tolist()):
        gv = ft.column("gauge_fdc")[i].as_py()
        mv = ft.column("model_fdc")[i].as_py()
        if gv is not None and len(gv) == NP_:
            GC[int(g)] = np.asarray(gv, dtype="float64")
        if mv is not None and len(mv) == NP_:
            MC[int(g)] = np.asarray(mv, dtype="float64")
    print(f"  flow-duration curves: {len(GC):,} gauge, {len(MC):,} model")

    files = sorted(glob.glob(f"{RUN}/extracts/*.npz"))
    if NF:
        files = files[:: max(1, len(files) // NF)][:NF]
    print(f"reading {len(files)} extract files", flush=True)

    COLS = ("gid eid init lead rp dur winlo winhi winw nmem "
            "occ_min occ_25 occ_med occ_75 occ_max "
            "ov_min ov_25 ov_med ov_75 ov_max miss_med extra_med "
            "amp_min amp_25 amp_med amp_75 amp_max "
            "tim_min tim_25 tim_med tim_75 tim_max "
            "amp_mean tim_mean abstim_mean n_flat "
            "line_occ line_amp line_tim line_days_over "
            "retro_occ retro_amp retro_tim retro_days_over "
            "obs_days_over "
            "obs_peak_pct mem_peak_pct_med line_peak_pct peak_ratio").split()
    rows: dict[str, list] = {c: [] for c in COLS}
    skip = {"no_event": 0, "window": 0, "members": 0, "no_curve": 0, "no_obs": 0}
    t0 = time.time()

    for fi, f in enumerate(files):
        D = (dt.datetime.strptime(f.split("/")[-1][:8], "%Y%m%d").date() - EPOCH).days
        z = np.load(f)
        q = z["q"]
        if q.size == 0:
            continue
        q = q.astype("float64")
        nrow = q.shape[0]
        with np.errstate(invalid="ignore"):
            daily = np.nanmedian(q.reshape(nrow, 51, 15, 8), axis=3)
        for i, (g_, e_) in enumerate(zip(z["gid"], z["eid"])):
            key = (int(g_), float(e_))
            meta = INV.get(key)
            if meta is None:
                skip["no_event"] += 1
                continue
            sd, ed, opk, opd, rp, dur = meta
            gc, mc = GC.get(int(g_)), MC.get(int(g_))
            if gc is None or mc is None:
                skip["no_curve"] += 1
                continue
            lo = max(sd - TOL, D)
            hi = min(ed + TOL, D + 14)
            if hi - lo + 1 < MINWIN:
                skip["window"] += 1
                continue
            od = OBS.get(key)
            if od is None:
                skip["no_obs"] += 1
                continue
            days = list(range(lo, hi + 1))
            ov = np.array([od.get(d, np.nan) for d in days], dtype="float64")
            if not np.isfinite(ov).all():
                skip["no_obs"] += 1
                continue

            a, b = lo - D, hi - D
            dw = daily[i][:, a:b + 1]
            ok = np.isfinite(dw).all(axis=1)
            if ok.sum() < MINMEM:
                skip["members"] += 1
                continue
            dw = dw[ok]

            # each series onto its OWN record before anything is measured
            o_p = to_pct(gc, ov)
            m_p = to_pct(mc, dw)
            line_q = np.median(dw, axis=0)            # pointwise median, in m3/s
            l_p = to_pct(mc, line_q[None, :])

            occ, amp, tim, ov, ov_o = series_distance(m_p, o_p)
            ww = hi - lo + 1
            miss = (occ * ww + ov_o - ov) / 2.0      # gauge over, member not
            extra = (occ * ww - ov_o + ov) / 2.0     # member over, gauge not
            # miss + extra == occ*w holds for EACH MEMBER. It does not survive
            # the collapse: miss_med, extra_med and occ_med are three separate
            # medians, so they miss adding up by up to a day. Do not treat the
            # stored triple as an identity.
            l_occ, l_amp, l_tim, l_ov, _ = series_distance(l_p, o_p)

            r_occ = r_amp = r_tim = r_ov = np.nan
            rd = RET.get(key)
            if rd is not None:
                rv = np.array([rd.get(d, np.nan) for d in days], dtype="float64")
                if np.isfinite(rv).all():
                    r_p = to_pct(mc, rv[None, :])
                    ro, ra, rt, rov, _ = series_distance(r_p, o_p)
                    r_occ, r_amp, r_tim = float(ro[0]), float(ra[0]), float(rt[0])
                    r_ov = float(rov[0])

            v = dict(gid=int(g_), eid=float(e_), init=D, lead=sd - D, rp=rp, dur=dur,
                     winlo=lo, winhi=hi, winw=hi - lo + 1, nmem=int(ok.sum()),
                     amp_mean=float(np.nanmean(amp)) if np.isfinite(amp).any() else np.nan,
                     tim_mean=float(np.nanmean(tim)) if np.isfinite(tim).any() else np.nan,
                     abstim_mean=(float(np.nanmean(np.abs(tim)))
                                  if np.isfinite(tim).any() else np.nan),
                     n_flat=int((~np.isfinite(amp)).sum()),
                     line_occ=float(l_occ[0]), line_amp=float(l_amp[0]),
                     line_tim=float(l_tim[0]), line_days_over=float(l_ov[0]),
                     retro_occ=r_occ, retro_amp=r_amp, retro_tim=r_tim,
                     retro_days_over=r_ov, obs_days_over=ov_o,
                     miss_med=float(np.median(miss)),
                     extra_med=float(np.median(extra)),
                     obs_peak_pct=float(o_p.max()),
                     mem_peak_pct_med=float(np.median(m_p.max(axis=1))),
                     line_peak_pct=float(l_p.max()),
                     peak_ratio=float(np.median(dw.max(axis=1)) / max(opk, 1e-9)))
            for name, arr in (("occ", occ), ("ov", ov), ("amp", amp), ("tim", tim)):
                for lab, val in zip(("min", "25", "med", "75", "max"), q5(arr)):
                    v[f"{name}_{lab}"] = val
            for c in COLS:
                rows[c].append(v[c])
        if fi % 100 == 0 and fi:
            el = time.time() - t0
            print(f"  {fi:>4}/{len(files)}  kept {len(rows['gid']):,}  "
                  f"{el/60:.1f} min  eta {el/fi*(len(files)-fi)/60:.1f} min",
                  flush=True)

    print(f"\nscored runs: {len(rows['gid']):,}")
    print("skipped:", skip)
    tbl = pa.table(rows)
    pq.write_table(tbl, OUT, compression="zstd")
    print(f"wrote {OUT}  ({tbl.num_rows:,} rows, "
          f"{_Path(OUT).stat().st_size/1e6:,.1f} MB, {(time.time()-t0)/60:,.1f} min)")

    # ---- the comparison this stage exists to make --------------------------
    if tbl.num_rows:
        d = tbl.to_pydict()
        arr = lambda k: np.array(d[k], dtype="float64")
        am, al, ar = arr("amp_med"), arr("line_amp"), arr("retro_amp")
        tm, tl = arr("abstim_mean"), np.abs(arr("line_tim"))
        om, ol, orr = arr("occ_med"), arr("line_occ"), arr("retro_occ")
        flat, nm = arr("n_flat"), arr("nmem")

        # A member with no appreciable rise has no limb to match, so amplitude
        # and timing are undefined for it. That is not a small exclusion -- it
        # is the occurrence failure itself -- so it is stated, not buried:
        # every amplitude and timing number below is conditioned on it.
        print(f"\n{flat.sum()/nm.sum()*100:.1f}% of all members never rise "
              f"{PROM:.0f} percentile points inside the flood window, so they "
              f"have no limb to match.\nAmplitude and timing below are over the "
              f"members that do. Occurrence is over all of them.")

        def cmp(name, a, b, c, unit, fmt="{:7.3f}"):
            m = np.isfinite(a) & np.isfinite(b)
            if not m.any():
                return
            print(f"\n  {name}  ({unit}, {int(m.sum()):,} runs, median over runs)")
            print(f"    per member, median of the 51  " + fmt.format(np.median(a[m])))
            print(f"    the collapsed median line     " + fmt.format(np.median(b[m])))
            mc = m & np.isfinite(c)
            if mc.any():
                print(f"    the retrospective             "
                      + fmt.format(np.median(c[mc]))
                      + f"   (matched sample, {int(mc.sum()):,} runs: "
                      + fmt.format(np.median(a[mc])) + " per member)")

        cmp("OCCURRENCE", om, ol, orr, "share of the window they disagree")
        cmp("AMPLITUDE ", am, al, ar, "percentile points")
        cmp("|TIMING|  ", tm, tl, np.abs(arr("retro_tim")), "days")
        cmp("DAYS OVER ", arr("ov_med"), arr("line_days_over"),
            arr("retro_days_over"), f"days above the {EVENT_PCT:.0f}th percentile")

        # OCCURRENCE is symmetric -- too few flood days and too many score the
        # same -- so the direction it failed in is only visible here.
        oo, ovm = arr("obs_days_over"), arr("ov_med")
        print(f"\n  DIRECTION  (days, {len(oo):,} runs, median over runs)")
        print(f"    the gauge was over, on          {np.median(oo):7.3f}")
        print(f"    the median member, on           {np.median(ovm):7.3f}")
        print(f"    days the member MISSED          {np.median(arr('miss_med')):7.3f}")
        print(f"    days it flooded and gauge not   {np.median(arr('extra_med')):7.3f}")


if __name__ == "__main__":
    main()
