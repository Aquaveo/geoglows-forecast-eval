"""Split Brier resolution into what the site is and what the forecast says.

`s5d_rel_by_gauge.py` keeps the reliability bins on the gauge axis. This stage
is the arithmetic that axis was kept for.

Pooled Brier resolution rewards a forecast for sorting cases into groups that
flood at different rates, and "which gauge it is" is such a group. Partitioning
the same forecasts three ways separates the two contributions:

    RES_bin    = (1/N) sum_k  n_k  (o_k  - o)^2    probability bin alone
    RES_gauge  = (1/N) sum_g  n_g  (o_g  - o)^2    gauge alone
    RES_full   = (1/N) sum_gk n_gk (o_gk - o)^2    gauge x bin
    RES_within = RES_full - RES_gauge              what the probability adds

RES_bin is the number the overview card reports. It is NOT an upper bound on
the forecast's discrimination, and in this dataset it sits far below one:
pooling gauges with different base rates into shared bins drags every bin's
observed rate toward the global mean. RES_within is the honest figure.

Reliability moves the other way. REL_full >= REL_bin here, because pooling
HIDES miscalibration -- a bin where the model said 50% has an observed rate
near zero at a quiet gauge, and gauges that do flood average it back up.

    REL_bin    = (1/N) sum_k  n_k  (p_k  - o_k )^2
    REL_full   = (1/N) sum_gk n_gk (p_gk - o_gk)^2

Both threshold configurations stage 5d scored are carried through:

    control -- members vs the GAUGE's return level
    split   -- members vs the MODEL's return level

--per-gauge additionally scores every gauge against ITS OWN base rate, which
is the figure to quote next to the pooled BSS: the two differ by about an
order of magnitude and they are not measuring the same thing.

A caveat the input table cannot lift: it stores n, events and sum_p but not
sum_p^2, so the spread of the issued probability inside a cell is gone and the
true Brier score cannot be rebuilt from it. Everything here is a decomposition
term, not a score, and REL/RES will not sum back to an exact BS.

Writes `resolution_split.parquet`, and with --per-gauge also
`resolution_split_gauge.parquet`. Reads nothing the app serves and writes
nothing it reads, so it is safe to run against a live server.
"""
import sys as _sys
import time
from pathlib import Path as _Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import config as C

IN_NAME = "reliability_gauge.parquet"
OUT_NAME = "resolution_split.parquet"
OUT_GAUGE_NAME = "resolution_split_gauge.parquet"

ALL_LEADS = -1          # the lead value standing for "pooled over every lead"
TERM_COLS = ["rel_bin", "rel_full", "res_bin", "res_gauge", "res_full",
             "res_within"]


def _terms(d: pd.DataFrame) -> dict | None:
    """Decomposition terms for one (cfg, level) slice, already lead-pooled.

    `d` carries one row per (gid, bin) with columns n, e, sp.
    """
    d = d[d["n"] > 0]
    if d.empty:
        return None
    N = float(d["n"].sum())
    E = float(d["e"].sum())
    obar = E / N
    unc = obar * (1.0 - obar)

    # gauge x bin -- the finest partition the table supports
    o_c = d["e"] / d["n"]
    p_c = d["sp"] / d["n"]
    res_full = float((d["n"] * (o_c - obar) ** 2).sum() / N)
    rel_full = float((d["n"] * (p_c - o_c) ** 2).sum() / N)

    # gauge alone -- the free resolution, available without any forecast
    g = d.groupby("gid", sort=False)[["n", "e"]].sum()
    res_gauge = float((g["n"] * (g["e"] / g["n"] - obar) ** 2).sum() / N)

    # bin alone -- what the overview card draws
    b = d.groupby("bin", sort=False)[["n", "e", "sp"]].sum()
    o_b, p_b = b["e"] / b["n"], b["sp"] / b["n"]
    res_bin = float((b["n"] * (o_b - obar) ** 2).sum() / N)
    rel_bin = float((b["n"] * (p_b - o_b) ** 2).sum() / N)

    res_within = res_full - res_gauge
    nan = float("nan")
    return {
        "gauges": int(d["gid"].nunique()), "n": int(N), "events": int(E),
        "obar": obar, "unc": unc,
        "rel_bin": rel_bin, "rel_full": rel_full,
        "res_bin": res_bin, "res_gauge": res_gauge, "res_full": res_full,
        "res_within": res_within,
        "within_frac": res_within / res_full if res_full else nan,
        "bin_understates": res_within / res_bin if res_bin else nan,
        "bss_bin": (res_bin - rel_bin) / unc if unc else nan,
        "bss_full": (res_full - rel_full) / unc if unc else nan,
    }


def _per_gauge(d: pd.DataFrame) -> pd.DataFrame:
    """Score each gauge against its own base rate, not the global one."""
    d = d[d["n"] > 0]
    g = d.groupby("gid", sort=False)[["n", "e"]].sum()
    o_g = g["e"] / g["n"]

    o_c = d["e"] / d["n"]
    p_c = d["sp"] / d["n"]
    parts = pd.DataFrame({
        "gid": d["gid"].values,
        "_rel": (d["n"] * (p_c - o_c) ** 2).values,
        "_res": (d["n"] * (o_c - d["gid"].map(o_g)) ** 2).values,
    })
    s = parts.groupby("gid", sort=False)[["_rel", "_res"]].sum().reindex(g.index)

    out = pd.DataFrame({
        "gid": g.index.values,
        "n": g["n"].values,
        "events": g["e"].values,
        "o_g": o_g.values,
        "rel_g": (s["_rel"].values / g["n"].values),
        "res_g": (s["_res"].values / g["n"].values),
    })
    out["unc_g"] = out["o_g"] * (1.0 - out["o_g"])
    # A gauge that never flooded, or always did, has zero uncertainty and no
    # skill score. Keep the row, leave the score missing.
    scorable = (out["events"] > 0) & (out["events"] < out["n"])
    out["bss_g"] = np.where(
        scorable, (out["res_g"] - out["rel_g"]) / out["unc_g"].mask(~scorable),
        np.nan)
    return out


def main() -> None:
    import argparse
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--per-gauge", action="store_true",
                    help="also score each gauge against its own base rate")
    ap.add_argument("--level", type=int, default=0,
                    help="restrict to one return period (default: all)")
    args = ap.parse_args()

    C.ensure_out()
    src = C.OUT / IN_NAME
    if not src.exists():
        raise SystemExit(f"{src} not found -- run s5d_rel_by_gauge.py first")

    t0 = time.time()
    print(f"reading {src} ...", flush=True)
    df = pq.read_table(src).to_pandas()
    if args.level:
        df = df[df["level"] == args.level]
    df = df.rename(columns={"events": "e", "sum_p": "sp"})
    print(f"  {len(df):,} rows  {time.time() - t0:.0f}s", flush=True)

    rows = []
    for (cfg, lvl), d in df.groupby(["cfg", "level"], sort=True):
        pooled = d.groupby(["gid", "bin"], sort=False)[["n", "e", "sp"]].sum()
        t = _terms(pooled.reset_index())
        if t:
            rows.append({"cfg": cfg, "level": int(lvl), "lead": ALL_LEADS, **t})
        for ld, dl in d.groupby("lead", sort=True):
            t = _terms(dl[["gid", "bin", "n", "e", "sp"]])
            if t:
                rows.append({"cfg": cfg, "level": int(lvl), "lead": int(ld),
                             **t})

    res = pd.DataFrame(rows)
    out = C.OUT / OUT_NAME
    pq.write_table(pa.Table.from_pandas(res, preserve_index=False), out,
                   compression="zstd")

    pooled = res[res["lead"] == ALL_LEADS].set_index(["level", "cfg"])
    print("\n=== pooled over every lead ===")
    print(pooled[TERM_COLS].to_string(float_format=lambda x: f"{x:.4e}"))
    print()
    print(pooled[["within_frac", "bin_understates", "bss_bin", "bss_full"]]
          .to_string(float_format=lambda x: f"{x:9.4f}"))

    if args.per_gauge:
        grows = []
        for (cfg, lvl), d in df.groupby(["cfg", "level"], sort=True):
            pg = _per_gauge(
                d.groupby(["gid", "bin"], sort=False)[["n", "e", "sp"]]
                 .sum().reset_index())
            pg.insert(0, "level", int(lvl))
            pg.insert(0, "cfg", cfg)
            grows.append(pg)
            s = pg["bss_g"].dropna()
            print(f"\n=== per gauge, own base rate -- {cfg} RP{int(lvl)} ===")
            print(f"  scored {len(s):,} of {len(pg):,} gauges "
                  f"({len(pg) - len(s)} with no events or no quiet days)")
            print(f"  median BSS_g          {s.median():9.4f}")
            print(f"  mean BSS_g            {s.mean():9.4f}")
            print(f"  share with BSS_g > 0  {(s > 0).mean() * 100:8.1f}%")
        gout = C.OUT / OUT_GAUGE_NAME
        pq.write_table(
            pa.Table.from_pandas(pd.concat(grows, ignore_index=True),
                                 preserve_index=False),
            gout, compression="zstd")
        print(f"\nwrote {gout}  {gout.stat().st_size / 1e6:.1f} MB")

    print(f"\nwrote {out}")
    print(f"  {len(res):,} (config, level, lead) rows, "
          f"{out.stat().st_size / 1e3:.0f} kB, {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
