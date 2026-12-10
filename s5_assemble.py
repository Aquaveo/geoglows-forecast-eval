"""Stage 5a -- gather each event's runs and observations into scoring bundles.

The scoring itself runs in Node against src/lib, so the app's metric code is
REUSED rather than reimplemented (see score.ts). This stage is the handoff.

Forecasts are aggregated DOWN to the daily observation cadence here, never the
other way round: upsampling a daily gauge record to 3-hourly would invent 7
points per real measurement and inflate every metric's sample count eightfold.
The summary statistic matches the app's default (median) and is configurable.

Format, chosen so Node needs no parquet or npz reader:
  batch_NNNN.bin   float32, little-endian, concatenated
  batch_NNNN.json  offsets and metadata into that buffer
"""

from __future__ import annotations

import argparse
import collections
import datetime as dt
import json

import numpy as np
import pyarrow.parquet as pq

import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))

import config as C

EPOCH = dt.date(1970, 1, 1)
BUNDLES = C.OUT / "bundles"


def daily(series: np.ndarray, how: str) -> np.ndarray:
    """[51, 120] 3-hourly -> [51, 15] daily. Day k = steps 8k..8k+7 (00:00-21:00)."""
    b = series.reshape(series.shape[0], C.N_STEPS // 8, 8)
    with np.errstate(invalid="ignore"):
        if how == "max":
            return np.nanmax(b, axis=2)
        if how == "mean":
            return np.nanmean(b, axis=2)
        return np.nanmedian(b, axis=2)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--summary", default="median", choices=("median", "mean", "max"),
                    help="how 8 sub-daily steps collapse to one day (app default: median)")
    ap.add_argument("--batch", type=int, default=2000, help="events per bundle")
    ap.add_argument("--leads", default="",
                    help="keep only these ladder leads, e.g. 1,5,10 -- re-scores a "
                         "SUB-LADDER from extracts already on disk, no refetch. "
                         "Continuation inits are always kept, as a real plan would.")
    ap.add_argument("--cadence", type=int, default=1, metavar="N",
                    help="keep only every Nth CALENDAR day of inits, e.g. 4 for a "
                         "reforecast programme that runs twice a week. This is not "
                         "--leads: the grid is fixed to the calendar, so each event's "
                         "phase against it falls out of when its flood started, and "
                         "every event gets a different set of lead times. Continuation "
                         "inits are thinned too, because a real programme would not "
                         "run one off-grid.")
    ap.add_argument("--offset", type=int, default=0, metavar="K",
                    help="which residue of the --cadence grid to keep (0..N-1). Shifts "
                         "the whole programme by K days; run each K to see how much "
                         "the answer depends on where the grid happens to land.")
    args = ap.parse_args()

    keep_leads = ({int(x) for x in args.leads.split(",") if x.strip()}
                  if args.leads else None)
    if keep_leads is not None:
        print(f"sub-ladder: keeping ladder leads {sorted(keep_leads)} "
              "(+ continuation inits)")
    if args.cadence < 1:
        raise SystemExit("--cadence must be >= 1")
    if not 0 <= args.offset < args.cadence:
        raise SystemExit(f"--offset must be in 0..{args.cadence - 1}")
    on_grid = (lambda d: True) if args.cadence == 1 else (
        lambda d: dt.date.fromisoformat(d).toordinal() % args.cadence == args.offset)
    if args.cadence > 1:
        print(f"calendar cadence: one init every {args.cadence} days, "
              f"grid offset {args.offset}")

    BUNDLES.mkdir(parents=True, exist_ok=True)
    for old in BUNDLES.glob("batch_*"):
        old.unlink()

    plan = pq.read_table(C.PLAN).to_pylist()
    inv = {(r["gid"], r["eid"]): r for r in pq.read_table(C.INVENTORY).to_pylist()}

    # floodCheck judges against the MODEL's own thresholds; the contingency and
    # CSI metrics judge against the gauge's. Both travel with every event.
    sim_path = C.OUT / "sim_return_periods.parquet"
    sim = {
        r["river_id"]: {str(rp): r.get(f"sim_rp{rp}") for rp in C.RP_LEVELS}
        for r in pq.read_table(sim_path).to_pylist()
    } if sim_path.exists() else {}
    if not sim:
        print("note: no sim_return_periods.parquet -- run s2b_sim_rp.py, or "
              "floodCheck will be skipped")

    obs_tbl = pq.read_table(C.OBSERVED).to_pylist()
    obs: dict[tuple, dict[int, float]] = collections.defaultdict(dict)
    for r in obs_tbl:
        obs[(r["gid"], r["eid"])][r["day"]] = r["discharge"]

    # The retrospective, on exactly the rows observed.parquet has (stage 7).
    # Optional: without it the scorer simply reports no retrospective block.
    retro: dict[tuple, dict[int, float]] = collections.defaultdict(dict)
    retro_path = C.OUT / "retrospective.parquet"
    if retro_path.exists():
        for r in pq.read_table(retro_path).to_pylist():
            retro[(r["gid"], r["eid"])][r["day"]] = r["retro"]
        print(f"retrospective: {len(retro):,} events carry a simulated series")
    else:
        print("note: no retrospective.parquet -- run `retro`, or the "
              "model-vs-forecast split will be skipped")

    # Seasonal reference record for RPSS/CRPSS. Stored as (day, value) PAIRS
    # rather than a dense range: the +/-15-day seasonal filter keeps roughly 67
    # of every 365 days, so NaN-filling the gaps would be about five times
    # larger. Days are small integers and exact in float32.
    clim: dict[tuple, tuple[np.ndarray, np.ndarray]] = {}
    if C.CLIMATOLOGY.exists():
        ct = pq.read_table(C.CLIMATOLOGY)
        g_, e_ = ct.column("gid").to_numpy(), ct.column("eid").to_numpy()
        d_, v_ = ct.column("day").to_numpy(), ct.column("discharge").to_numpy()
        order = np.lexsort((d_, e_, g_))
        g_, e_, d_, v_ = g_[order], e_[order], d_[order], v_[order]
        new_key = (g_[1:] != g_[:-1]) | (e_[1:] != e_[:-1])
        bounds = np.flatnonzero(np.r_[True, new_key, True])
        for i in range(len(bounds) - 1):
            a, b = bounds[i], bounds[i + 1]
            clim[(int(g_[a]), int(e_[a]))] = (d_[a:b], v_[a:b])
        print(f"climatology: {len(clim):,} events carry a seasonal reference")
    else:
        print("note: no climatology.parquet -- run `climatology`, or RPSS/CRPSS "
              "will be null")

    # Which (gid, eid) needs which dates
    want: dict[str, list[dict]] = collections.defaultdict(list)
    for r in plan:
        want[r["date"]].append(r)

    # (gid, eid, date) -> (kind, lead), so a sub-ladder can be selected without
    # re-planning. Only built when it is needed.
    lead_of: dict[tuple, tuple[str, int]] = {}
    if keep_leads is not None:
        for r in plan:
            lead_of[(r["gid"], r["eid"], r["date"])] = (r["kind"], r["lead"])

    # Walk the extract files once, filling per-event run tables.
    runs: dict[tuple, dict[str, np.ndarray]] = collections.defaultdict(dict)
    missing_files = 0
    dropped = 0
    off_grid = 0
    for date_s in sorted(want):
        if not on_grid(date_s):
            off_grid += len(want[date_s])
            continue
        f = C.EXTRACTS / f"{dt.date.fromisoformat(date_s):%Y%m%d}.npz"
        if not f.exists():
            missing_files += 1
            continue
        z = np.load(f)
        key = list(zip(z["gid"].tolist(), z["eid"].tolist()))
        q = z["q"]
        for i, k in enumerate(key):
            if keep_leads is not None:
                kl = lead_of.get((k[0], k[1], date_s))
                if kl is None or (kl[0] == "ladder" and kl[1] not in keep_leads):
                    dropped += 1
                    continue
            runs[k][date_s] = daily(q[i], args.summary)
    if missing_files:
        print(f"note: {missing_files:,} planned dates have no extract file yet")

    if dropped:
        print(f"sub-ladder dropped {dropped:,} reach-inits")
    if off_grid:
        print(f"cadence dropped {off_grid:,} reach-inits on {args.cadence - 1} of "
              f"every {args.cadence} days")
    keys = sorted(runs)
    print(f"events with at least one run: {len(keys):,}")

    nbatch = 0
    for start in range(0, len(keys), args.batch):
        part = keys[start : start + args.batch]
        buf: list[np.ndarray] = []
        off = 0
        meta = []
        for k in part:
            e = inv[k]
            run_meta = []
            for date_s in sorted(runs[k]):
                arr = runs[k][date_s].astype("<f4").ravel()
                buf.append(arr)
                run_meta.append({"date": date_s.replace("-", ""), "off": off,
                                 "members": C.N_MEMBERS, "days": C.N_STEPS // 8})
                off += arr.size
            series = obs[k]
            if series:
                lo, hi = min(series), max(series)
                vals = np.array([series.get(d, np.nan) for d in range(lo, hi + 1)], "<f4")
            else:
                lo, hi, vals = e["start_day"], e["start_day"], np.array([], "<f4")
            buf.append(vals)
            obs_meta = {"off": off, "startDay": int(lo), "n": int(vals.size)}
            off += vals.size

            # Same day grid as the observations above, so every paired metric
            # sees the retrospective and the forecast on identical samples.
            rseries = retro.get(k)
            if rseries and vals.size:
                rvals = np.array([rseries.get(d, np.nan) for d in range(lo, hi + 1)], "<f4")
                buf.append(rvals)
                retro_meta = {"off": off, "startDay": int(lo), "n": int(rvals.size)}
                off += rvals.size
            else:
                retro_meta = None

            cd, cv = clim.get(k, (None, None))
            if cd is not None and cd.size:
                buf.append(cd.astype("<f4"))
                buf.append(cv.astype("<f4"))
                clim_meta = {"off": off, "n": int(cd.size)}
                off += 2 * cd.size
            else:
                clim_meta = None

            meta.append({
                "gid": e["gid"], "eid": e["eid"], "riverId": e["river_id"],
                "tier": e["tier"], "rpClass": e["rp_class"],
                "startDay": e["start_day"], "endDay": e["end_day"],
                "peakDay": e["peak_day"], "peak": e["peak"],
                "durationDays": e["duration_days"], "overlong": bool(e["overlong"]),
                "obsDays": e["obs_days"], "windowDays": e["window_days"],
                "nyears": e["nyears"], "grade": e["grade"], "country": e["country"],
                "obsRp": {str(rp): e[f"rp{rp}"] for rp in C.RP_LEVELS},
                "simRp": sim.get(e["river_id"]),
                "runs": run_meta, "obs": obs_meta, "clim": clim_meta,
                "retro": retro_meta,
            })

        nbatch += 1
        (BUNDLES / f"batch_{nbatch:04d}.bin").write_bytes(
            np.concatenate(buf).astype("<f4").tobytes() if buf else b""
        )
        (BUNDLES / f"batch_{nbatch:04d}.json").write_text(
            json.dumps({"summary": args.summary, "events": meta})
        )

    total_mb = sum(f.stat().st_size for f in BUNDLES.glob("*")) / 1e6
    print(f"wrote {nbatch} bundle(s) to {BUNDLES}  ({total_mb:,.0f} MB)")


if __name__ == "__main__":
    main()
