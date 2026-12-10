"""Peak-box (Zappa, Fundel & Jaun 2013) on the gauge-derived flood archive.

The collapsed line throws away the thing that matters: each member's peak is a
POINT in (time, magnitude), and the ensemble is a cloud of 51 such points. The
peak box is that cloud summarised as two nested rectangles plus a median point:

  peak box   [min t, max t] x [min Q, max Q]      -- the full envelope
  IQR box    [p25 t, p75 t] x [p25 Q, p75 Q]      -- the sharp core
  median     (median t, median Q)

Verification asks where the OBSERVED peak (t_obs, Q_obs) falls relative to those.
Zappa's decision criteria are the two containments; sharpness is the area ratio.

Everything is computed twice -- on the model's native 3-hourly grid (120 steps =
15 days) and on the daily grid the scorer uses -- because the observation is a
daily value and the member peaks are not, and that mismatch has to be sized
rather than assumed away.

    GAUGE_EVAL_OUT=.gauge-eval-fullladder python -I s5d_peakbox.py [out.parquet] [n_files]

It wants an EVENT run -- it needs inventory.parquet to know where each observed
peak is -- so point GAUGE_EVAL_OUT at the ladder run, not the comprehensive one.
"""
import datetime as dt
import glob
import sys
from pathlib import Path

import duckdb
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config as C

RUN = str(C.OUT)
OUT = sys.argv[1] if len(sys.argv) > 1 else str(C.OUT / "peakbox.parquet")
NF = int(sys.argv[2]) if len(sys.argv) > 2 else 0
EPOCH = dt.date(1970, 1, 1)
TOL = 2          # the scorer's flood-window tolerance, in days
MINWIN = 3       # a window narrower than this makes timing capture meaningless
MINMEM = 40      # members needing finite values across the whole window

con = duckdb.connect()
con.execute("pragma threads=6")
inv = con.execute(f"""select gid, eid, start_day, end_day, peak, peak_day,
   rp_class, duration_days, tier, nyears from read_parquet('{RUN}/inventory.parquet')
   where peak is not null and peak > 0 and peak_day is not null""").fetchdf()
INV = {(int(r.gid), float(r.eid)): (int(r.start_day), int(r.end_day), float(r.peak),
        int(r.peak_day), int(r.rp_class), int(r.duration_days))
       for r in inv.itertuples()}
print(f"events with a located observed peak: {len(INV):,}")

files = sorted(glob.glob(f"{RUN}/extracts/*.npz"))
if NF:
    files = files[:: max(1, len(files) // NF)][:NF]
print(f"reading {len(files)} extract files")

COLS = ("gid eid init lead rp dur winlo winhi winw nmem "
        "s_tmin s_t25 s_tmed s_t75 s_tmax s_qmin s_q25 s_qmed s_q75 s_qmax "
        "d_tmin d_t25 d_tmed d_t75 d_tmax d_qmin d_q25 d_qmed d_q75 d_qmax "
        "n_early n_on n_late "
        "line_q line_t obs_q obs_t subratio").split()
rows = {c: [] for c in COLS}
skipped = {"no_event": 0, "peak_outside_horizon": 0, "window": 0, "members": 0}

for fi, f in enumerate(files):
    D = (dt.datetime.strptime(f.split("/")[-1][:8], "%Y%m%d").date() - EPOCH).days
    z = np.load(f)
    q = z["q"]
    if q.size == 0:
        continue
    q = q.astype("float64")
    nrow = q.shape[0]
    with np.errstate(invalid="ignore"):
        daily = np.nanmedian(q.reshape(nrow, 51, 15, 8), axis=3)   # scorer's grid
    for i, (g, e) in enumerate(zip(z["gid"], z["eid"])):
        key = (int(g), float(e))
        meta = INV.get(key)
        if meta is None:
            skipped["no_event"] += 1
            continue
        sd, ed, opk, opd, rp, dur = meta
        # flood window, clipped to this run's 15-day horizon
        lo = max(sd - TOL, D)
        hi = min(ed + TOL, D + 14)
        if hi - lo + 1 < MINWIN or not (lo <= opd <= hi):
            skipped["window" if hi - lo + 1 < MINWIN else "peak_outside_horizon"] += 1
            continue
        a, b = lo - D, hi - D                      # day offsets into the horizon
        dw = daily[i][:, a:b + 1]                  # [51, w] daily
        sw = q[i][:, a * 8:(b + 1) * 8]            # [51, 8w] three-hourly
        ok = np.isfinite(dw).all(axis=1) & np.isfinite(sw).all(axis=1)
        if ok.sum() < MINMEM:
            skipped["members"] += 1
            continue
        dw, sw = dw[ok], sw[ok]
        # per-member peaks: a point each, never collapsed
        d_t = a + np.argmax(dw, axis=1)                    # day offset from init
        d_q = dw.max(axis=1)
        # Each member's peak DAY against the observed peak DAY. The gauge is a
        # daily series, so the day is the finest timing question the observation
        # can pose at all -- and the containment tests do not pose it. They
        # compare member peak HOURS against a daily stamp pinned at 00:00, which
        # is why their failures are entirely one-sided and why a run with every
        # member on the correct day scores as a miss.
        #
        # These three counts are matched-resolution and they split the error by
        # DIRECTION, which no containment statistic does: an ensemble that is
        # reliably two days late and one that is scattered either side both land
        # in the same containment bucket and look identical.
        #
        # The denominator is nmem, not 51 -- members with a gap in the window
        # were dropped above, so it varies between MINMEM and 51.
        ot = opd - D                                       # observed peak day
        n_early = int((d_t < ot).sum())
        n_on = int((d_t == ot).sum())
        n_late = int((d_t > ot).sum())
        s_t = (a * 8 + np.argmax(sw, axis=1)) * 3.0        # hours from init
        s_q = sw.max(axis=1)
        # the collapsed line, for comparison: pointwise median, then its peak
        line = np.median(dw, axis=0)
        qs = np.percentile(s_t, [0, 25, 50, 75, 100]), np.percentile(s_q, [0, 25, 50, 75, 100])
        qd = np.percentile(d_t, [0, 25, 50, 75, 100]), np.percentile(d_q, [0, 25, 50, 75, 100])
        vals = dict(
            gid=int(g), eid=float(e), init=D, lead=sd - D, rp=rp, dur=dur,
            winlo=lo, winhi=hi, winw=hi - lo + 1, nmem=int(ok.sum()),
            line_q=float(line.max()), line_t=float(a + int(np.argmax(line))),
            obs_q=opk, obs_t=float(opd - D),
            n_early=n_early, n_on=n_on, n_late=n_late,
            subratio=float(np.median(s_q / np.maximum(d_q, 1e-9))))
        for name, arr in (("s_t", qs[0]), ("s_q", qs[1]), ("d_t", qd[0]), ("d_q", qd[1])):
            for lab, v in zip(("min", "25", "med", "75", "max"), arr):
                vals[f"{name}{lab}"] = float(v)
        for c in COLS:
            rows[c].append(vals[c])
    if fi % 100 == 0:
        print(f"  {fi:>4}/{len(files)}  kept {len(rows['gid']):,}")

print(f"\nscored runs: {len(rows['gid']):,}")
print("skipped:", skipped)
pq.write_table(pa.table(rows), OUT)
print(f"wrote {OUT}")
