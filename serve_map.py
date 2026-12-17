"""Serve the gauge map: the page, the gauge table, and one gauge's detail.

Mirrors the shape of geoglows-historical-eval/serve.py -- stdlib http.server,
no framework, no network at request time -- but the table it serves is one row
per GAUGE rather than one per scored reach, and most of its columns describe
the gauge rather than the model.

    python serve_map.py                      # then open http://localhost:8766
    GAUGE_EVAL_OUT=.gauge-eval-full python serve_map.py

THE PAYLOAD IS COLUMNAR, AND THAT IS NOT AN OPTIMISATION DETAIL
---------------------------------------------------------------
94,409 gauges as an array of objects is ~40 MB of repeated key names. As
parallel arrays with the strings enum-coded it is ~4 MB gzipped, which is the
difference between a page that opens and one that does not.

Two consequences the page depends on:
  * every scalar column is an array of length n, indexed the same way;
  * forecast columns are sent only for the gauges that HAVE a forecast number,
    with `scored` mapping each of those rows back into the main index.

Names, licences and the rest of the per-gauge prose are NOT in the payload.
They are fetched per gauge from /api/gauge when one is clicked, which keeps
94,409 station names out of the opening request.
"""

from __future__ import annotations

import gzip
import json
import os
import sys
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent))

import duckdb
import numpy as np
import pandas as pd
import pyarrow.parquet as pq

import config as C

HERE = Path(__file__).resolve().parent
PAGE = HERE / "webapp" / "gauge_map.html"
BASEMAP_CACHE = C.OUT / "basemap_world.json"

# Per-case ensemble quantiles for the box-and-whisker panel. Written by the
# GRID scorer, which may live in a different run directory from the map the
# server is serving -- the event run has the map, the grid run has the boxes --
# so it is named separately rather than assumed to sit beside everything else.
BOXES = Path(os.environ.get("GAUGE_EVAL_BOXES", str(C.OUT / "boxes_grid.parquet")))
FDC = Path(os.environ.get("GAUGE_EVAL_FDC", str(C.OUT / "fdc.parquet")))

# The same applies to the two tables behind the overview page. They are
# written by the grid scorer, beside the boxes, and the map's own run
# directory is usually somewhere else entirely.
PEAKBOX = Path(os.environ.get("GAUGE_EVAL_PEAKBOX",
                              str(C.OUT / "peakbox.parquet")))
GRID_DIR = Path(os.environ.get("GAUGE_EVAL_GRID_DIR", str(BOXES.parent)))
RELIABILITY = GRID_DIR / "reliability_grid.parquet"
# The same bins with the gauge axis kept, written by s5d_rel_by_gauge.py.
# Too big to ship in the opening payload (2.3M rows), and only ever wanted
# one gauge at a time, so it is read per request like the rank histogram.
RELIABILITY_GAUGE = GRID_DIR / "reliability_gauge.parquet"
SCORES_GRID = GRID_DIR / "scores_grid.parquet"
# The MODEL's return-period ladder, fitted on the reach's own simulated annual
# maxima by stage 2b with the app's Gumbel, keyed by river_id. The gauge's
# ladder lives in inventory.parquet beside each event; this is the other half
# of the split-threshold convention the scorer uses, and the hydrograph draws
# both so the reader can see which line is being judged against which.
SIM_RP = C.OUT / "sim_return_periods.parquet"
CRPSS_RETRO = GRID_DIR / "crpss_retro.parquet"
# Stage 5k: the same reference for the two CATEGORY scores. RPS of a point
# forecast over ordered bands is |band(x) - band(y)| and its Brier score is 1
# when it disagrees, which is what lets a deterministic run stand in a
# denominator here as it does for CRPS.
RETRO_CAT = GRID_DIR / "retro_cat_refs.parquet"
# The flood-window twin of the above. This one IS a product of the event run,
# so it sits beside gauge_map.parquet rather than in the grid directory, but it
# is still joined at serve time for the same reason: re-scoring the events
# should not force a rebuild of the map table.
CRPSS_RETRO_EV = C.OUT / "crpss_retro_events.parquet"
# Series Distance (stage 5f). Also a product of the event run, and joined at
# serve time for the same reason as the line above: re-running s5f should not
# force a rebuild of the map table. It is named separately because the stage
# writes wherever it was told to, which is often not beside gauge_map.parquet.
SERIES_DIST = Path(os.environ.get("GAUGE_EVAL_SD",
                                  str(C.OUT / "series_distance.parquet")))

# ---------------------------------------------------------- the retrospective
# The sibling repo geoglows-historical-eval scores the retrospective against
# these same gauges and writes one vpu<N>_metrics.parquet per VPU. Point
# GAUGE_EVAL_HIST_DIR at one of its global output directories -- the same thing
# its own `serve.py --global <dir>` reads -- and the map gains a Retrospective
# layer group. Unset, every layer and panel row below is simply absent.
#
# JOIN ON THE GAUGE, NEVER ON THE REACH. A reach id is an identifier inside one
# model network: the gauge database's final_river_id is a v2-era assignment,
# matched by area and distance against the v2 network, so it does not survive a
# model version change -- and nobody has yet checked whether a reach id present
# in both v2 and v3 is still the same river. A gid is a real-world gauge and
# does survive. Measured cost of choosing the gauge key: 4 points of coverage
# (94.4% of the every-day-scored gauges against 98.3%), because a forecast
# gauge that lost the historical run's per-reach deduplication has no row here
# even though its reach does. The alternative buys those 4 points by handing a
# gauge its NEIGHBOUR's score, and 36,329 gauges here share a reach with
# another one.
#
# WHICH MODEL. The historical runs come in v2 and v3 flavours and the forecast
# archive is v2, so this should normally point at a v2 run: the retrospective
# earns its place as a reference by being the SAME model driven by reanalysis,
# and a v3 reference under a v2 forecast would carry a model-version difference
# as if it were forecast skill. Nothing here hard-codes that -- the label is
# read from the run's own run.json, so when the v3 reforecasts land and the
# forecast side moves, this moves with it and the page relabels itself.
HIST_DIR = Path(os.environ.get("GAUGE_EVAL_HIST_DIR", ""))

# page name -> column in vpu<N>_metrics.parquet. Full record, every day the
# gauge and the model both have, NOT the flood windows -- the `retro_*` columns
# already on the map are a median of per-run KGEs over 15-day event windows and
# are a different number: +0.273 against -0.093 at the median gauge, measured
# on the 10,083 gauges carrying both. They are kept apart by `s:` in the layer
# picker so the two can never be read as one quantity.
HIST_COLS = {
    "h_kge":    "kge_2012",
    "h_nse":    "nse",
    "h_r":      "r",
    "h_pbias":  "pbias_pct",
    "h_ssclim": "ss_clim",
    # The same comparison on ABSOLUTE error. Both are shipped because they
    # disagree: the historical app measured 53.8% of gauges beating
    # climatology on squared error against 62.4% on absolute error, a 13%
    # disagreement, so "beats climatology" is not one number and the summary
    # reports both rather than picking the flattering one.
    "h_ssclim_mae": "ss_clim_mae",
    "h_n":      "n_pairs",
}
# Per calendar month, for the GAUGE PANEL only. Twelve values x 94,409 gauges
# x three metrics would dwarf the opening payload; the historical app measured
# its own monthly arrays at 63% of its bytes and moved them behind a per-gauge
# endpoint for exactly this reason. Same split here.
HIST_MONTHLY = {"h_kge_m": "kge_2012", "h_nse_m": "nse", "h_pbias_m": "pbias_pct"}
# Decision mode: one verdict per gauge rather than a number, from
# vpu<N>_decisions.parquet. Panel only, for now.
HIST_VERDICTS = ["hs_verdict", "tr_verdict", "fl_verdict", "fl_csi"]

_hist: dict[int, dict] | None = None
_hist_meta: dict = {}
# The source columns this run actually turned out to have, which is not
# necessarily all of HIST_COLS -- see load_hist(). Everything downstream asks
# this rather than assuming, so a run missing a column loses that one layer
# instead of the whole page.
_hist_cols: set[str] = set()


def load_hist() -> dict[int, dict]:
    """gid -> one gauge's row from the historical run. Empty if not configured.

    The metrics parquet carries no gid: its identity is `fname`, the flattened
    {ISO_A3}_{provider}_{station}.csv spelling. This rebuilds that from the
    gauge database exactly as the historical repo's kge_map.py builds it, and
    uses it as the bridge. The per-VPU files do NOT share a schema -- a VPU
    with no fittable return period is missing the whole contingency block --
    so every read of them needs union_by_name.
    """
    global _hist, _hist_meta
    if _hist is not None:
        return _hist
    _hist = {}
    if not str(HIST_DIR) or not HIST_DIR.is_dir():
        return _hist
    if not sorted(HIST_DIR.glob("vpu*_metrics.parquet")):
        print(f"  no vpu*_metrics.parquet in {HIST_DIR.name} -- "
              "the Retrospective layers will be absent")
        return _hist
    if not C.GAUGE_DB.exists():
        print(f"  {HIST_DIR.name}: no gauge database, so no fname->gid bridge")
        return _hist

    con = duckdb.connect()
    con.execute(f"pragma threads={C.DUCKDB_THREADS}")
    con.execute(f"attach '{C.GAUGE_DB}' as gdb (read_only)")
    con.execute("""
        create or replace table bridge as
        select l.gid,
               p.country || '_' ||
                 case when p.provider like p.country || '-%'
                      then substr(p.provider, length(p.country) + 2)
                      else p.provider end
                 || '_' || l.gauge_id || '.csv' as fname
          from gdb.locations l join gdb.providers p using (provider_id)
         where coalesce(l.n_discharge, 0) > 0
    """)

    mcols = [f"{c}_m{m:02d}" for c in dict.fromkeys(HIST_MONTHLY.values())
             for m in range(1, 13)]
    want = list(dict.fromkeys(list(HIST_COLS.values()) + mcols))

    # ASK THE RUN WHAT IT HAS BEFORE NAMING A COLUMN. union_by_name reconciles
    # files that each carry SOME of a column -- one of the 99 VPUs here has no
    # ss_clim at all and is filled with nulls -- but a column absent from EVERY
    # file is a BinderException, not a null. This read happens inside
    # build_payload(), which main() calls BEFORE the server binds, so one
    # renamed or not-yet-written column in the sibling repo would take the
    # whole map down: the forecast half included, which needs none of this.
    # The Retrospective group is supposed to be optional, so it degrades one
    # column at a time instead. A column that does not arrive is left out of
    # the payload entirely rather than shipped as 94,409 nulls, and the page's
    # own hasData() then drops the layers that read it.
    have = {r[0] for r in con.execute(
        f"describe select * from read_parquet('{HIST_DIR}/vpu*_metrics.parquet', "
        "union_by_name=true)").fetchall()}
    if "fname" not in have:
        print(f"  {HIST_DIR.name}: metrics carry no fname, so no gid bridge -- "
              "the Retrospective layers will be absent")
        return _hist
    sel = [c for c in want if c in have]
    gone = [c for c in want if c not in have]
    if gone:
        # Named, not counted: which column went missing is the thing a reader
        # needs to go and look at the other repo with. A whole missing year of
        # one monthly series collapses to one name, because twelve of
        # "pbias_pct_m01" is a wall of text saying one thing.
        miss = []
        for c in dict.fromkeys(HIST_MONTHLY.values()):
            ms = [g for g in gone if g.startswith(f"{c}_m")]
            if len(ms) == 12:
                miss.append(f"{c}_m01..12")
                gone = [g for g in gone if g not in ms]
        print(f"  {HIST_DIR.name}: not in this run, so absent from the map: "
              f"{', '.join(gone + miss)}")
    if not any(c in have for c in HIST_COLS.values()):
        print(f"  {HIST_DIR.name}: none of the metrics columns are present -- "
              "the Retrospective layers will be absent")
        return _hist
    _hist_cols.clear(); _hist_cols.update(sel)

    mdf = con.execute(
        f"select b.gid, {', '.join('h.' + c for c in sel)} "
        f"from read_parquet('{HIST_DIR}/vpu*_metrics.parquet', "
        "union_by_name=true) h join bridge b using (fname)").df()
    for rec in mdf.to_dict("records"):
        _hist[int(rec["gid"])] = rec

    dfiles = sorted(HIST_DIR.glob("vpu*_decisions.parquet"))
    if dfiles:
        try:
            # Same intersection as above. The try/except below would already
            # stop a missing verdict column from being fatal, but it would
            # cost every OTHER verdict too; this keeps the ones that are there.
            dhave = {r[0] for r in con.execute(
                f"describe select * from read_parquet("
                f"'{HIST_DIR}/vpu*_decisions.parquet', union_by_name=true)"
            ).fetchall()}
            dsel = [c for c in HIST_VERDICTS if c in dhave]
            if "fname" in dhave and dsel:
                ddf = con.execute(
                    f"select b.gid, {', '.join('d.' + c for c in dsel)} "
                    f"from read_parquet('{HIST_DIR}/vpu*_decisions.parquet', "
                    "union_by_name=true) d join bridge b using (fname)").df()
                for rec in ddf.to_dict("records"):
                    row = _hist.get(int(rec["gid"]))
                    if row is not None:
                        row.update(rec)
        except Exception as exc:
            print(f"  {HIST_DIR.name}: decisions skipped: {exc}")

    # The run's own account of what it scored, so the page can label the model
    # rather than assume it. A run directory need not carry one: the glob can
    # come back empty and the parse can fail, and then there is no label and
    # no window. Both the line below and the page's warnbox drop the clause
    # rather than print the word None at a reader.
    for rj in sorted(HIST_DIR.glob("vpu*_run.json"))[:1]:
        try:
            j = json.loads(rj.read_text())
            # verdict_schema travels with the rest because the decision
            # verdicts are integer CODES whose meaning lives in the other
            # repository. The page carries one schema's labels and refuses to
            # name a code from any other, which is the only way a renumbering
            # over there shows up here as a missing block rather than as
            # confidently wrong words.
            _hist_meta = {k: j.get(k) for k in
                          ("label", "model_source", "date_start", "date_end",
                           "kge_col", "kge_label", "verdict_schema")}
        except Exception:
            pass
    lab = _hist_meta.get("label") or HIST_DIR.name
    d0, d1 = _hist_meta.get("date_start"), _hist_meta.get("date_end")
    span = f"{lab}, {d0} to {d1}" if d0 and d1 else lab
    print(f"  retrospective: {len(_hist):,} gauges from {HIST_DIR.name} "
          f"({span})")
    return _hist


# Columns every gauge has. Sent for all n rows.
GAUGE_COLS = [
    "lat", "lon", "span_years", "completeness", "days_since_last",
    "days_with_data", "n_discharge", "n_water_level", "fit_nyears",
    "n_events_found", "n_events", "n_runs",
]
# Columns only a scored gauge has. Sent for the `scored` subset only.
GRID_COLS = [
    "grid_pairs", "grid_crpss", "grid_rpss", "grid_spread_ratio",
    "grid_bss_rp2", "grid_base_rp2", "grid_rank_below", "grid_rank_above",
    # peak box: timing and amplitude on separate axes, which is the whole
    # point of it -- every other score here mixes the two into one number
    "pb_runs", "pb_events", "pb_hit", "pb_iqr_hit", "pb_day_in", "pb_height_in",
    "pb_above_all", "pb_below_all", "pb_dtime", "pb_within1d", "pb_tspread",
    "pb_iqr_tspread", "pb_p50_ratio", "pb_p100_ratio", "pb_line_ratio",
]
GRID_ARRAYS = ["grid_crps_by_lead", "grid_crpss_by_lead", "grid_rpss_by_lead"]

SCORE_COLS = [
    "fc_kge", "fc_r", "fc_beta", "fc_gamma", "fc_nse",
    "retro_kge", "retro_r", "retro_beta", "retro_gamma", "retro_nse",
    "d_kge", "d_r", "d_beta", "d_gamma", "d_nse",
    "peak_timing_h", "crossing_h", "share_fcst_crossed", "share_obs_crossed",
    # Absolute peak-time error. Separate columns rather than a sign flip on
    # peak_timing_h: the absolute value is taken per run before aggregating,
    # so it cannot be derived from the signed median the page already has.
    "mapte_h", "mapte_med_h", "n_peak_timing",
    "median_event_rp", "median_duration_days",
]
ARRAY_COLS_LEAD = ["crps_by_lead", "crpss_by_lead", "rps_by_lead",
                   "rpss_by_lead", "n_by_lead"]
ARRAY_COLS_LEVEL = ["events_by_level", "any_crossed_by_level",
                    "peak_share_by_level", "warn_lead_by_level",
                    "member_share_by_level",
                    # One value per return-period rung, not one per gauge:
                    # these are DOUBLE[] in the parquet. Shipping them
                    # through the scalar path handed the page an array
                    # where it expected a number, so every layer and every
                    # group median built on them came out empty.
                    "csi", "pod", "far"]
# Enum-coded: the page gets integer codes plus one list of the distinct values.
# fit_tier_all rides here so the page can FILTER on it, not just print it in
# the detail panel: A means the gauge's Gumbel had at least 20 annual maxima
# behind it, B means it had at least 2. It bears on the return-period ladder
# and therefore on RPSS and the Brier score, and on nothing else -- CRPSS and
# the spread ratio are computed on raw discharge and never touch a return
# level.
ENUM_COLS = ["measures", "shareable", "river_status", "grade", "country",
             "provider", "fc_tier", "fit_tier_all", "strm_order"]

_payload: bytes | None = None
_meta: dict = {}


def r4(x):
    """Four significant figures. Beyond that is noise and bytes.

    pandas hands back three different nulls -- None, NaN and pd.NA -- and
    pd.NA raises on bool(), so the test has to be pd.isna and nothing else.
    """
    if x is None:
        return None
    ndim = getattr(x, "ndim", None)
    if ndim == 0:                        # numpy 0-d: a scalar in a box
        x = x.item()
        if x is None:
            return None
    elif ndim is not None and ndim > 0:  # a list column: round elementwise
        return [r4(v) for v in x]
    elif hasattr(x, "__len__") and not isinstance(x, (str, bytes)):
        return [r4(v) for v in x]
    if pd.isna(x):
        return None
    if isinstance(x, (float, int)) and not isinstance(x, bool):
        return float(f"{float(x):.4g}")
    return x


def col(df, name):
    """One dataframe column as a JSON-safe list, every flavour of null as None."""
    return [r4(v) for v in df[name].tolist()]


def aslist(row):
    """A list column's value as a plain list, however pandas spelled its null.

    A gauge with no comprehensive scores yields pd.NA rather than None here,
    and pd.NA is not None and not iterable -- so the obvious `row or []` and
    `row is not None` both fail on it.
    """
    if row is None:
        return []
    if hasattr(row, "__len__") and not isinstance(row, (str, bytes)):
        return [r4(v) for v in row]
    return [] if pd.isna(row) else [r4(row)]


def boolcol(df, name):
    return [None if pd.isna(v) else bool(v) for v in df[name].tolist()]


def table_path() -> Path:
    p = C.OUT / "gauge_map.parquet"
    if not p.exists():
        raise SystemExit(f"no {p} -- run `python s9_gauge_map.py` first")
    return p


def build_basemap() -> dict:
    """World coastlines and borders, from the Natural Earth data cartopy caches.

    110m, not the 50m the per-VPU maps use: this map is the whole world, and at
    50m the outlines alone outweigh every gauge on it.
    """
    if BASEMAP_CACHE.exists():
        return json.loads(BASEMAP_CACHE.read_text())
    try:
        import cartopy.io.shapereader as shpreader
    except ImportError:
        print("cartopy not available -- the map will draw without a basemap")
        return {"coast": [], "countries": []}

    out = {}
    layers = {
        "countries": ("cultural", "admin_0_boundary_lines_land"),
        "coast": ("physical", "coastline"),
    }
    for name, (cat, ne) in layers.items():
        try:
            path = shpreader.natural_earth(resolution="110m", category=cat, name=ne)
            lines = []
            for g in shpreader.Reader(path).geometries():
                g = g.simplify(0.05, preserve_topology=True)
                if g.is_empty:
                    continue
                for part in (g.geoms if hasattr(g, "geoms") else [g]):
                    coords = (list(part.exterior.coords)
                              if part.geom_type == "Polygon" else list(part.coords))
                    if len(coords) > 1:
                        lines.append([[round(x, 2), round(y, 2)] for x, y in coords])
            out[name] = lines
            print(f"  basemap {name}: {len(lines)} polylines")
        except Exception as exc:
            print(f"  basemap {name} skipped: {exc}")
            out[name] = []
    BASEMAP_CACHE.parent.mkdir(parents=True, exist_ok=True)
    BASEMAP_CACHE.write_text(json.dumps(out))
    return out


def build_payload() -> bytes:
    global _meta
    src = table_path()
    con = duckdb.connect()
    con.execute(f"pragma threads={C.DUCKDB_THREADS}")

    meta_path = C.OUT / "gauge_map.json"
    _meta = json.loads(meta_path.read_text()) if meta_path.exists() else {}

    sel = ("gid, latitude as lat, longitude as lon, span_years, completeness, "
           "days_since_last, days_with_data, n_discharge, n_water_level, "
           "fit_nyears, n_events_found, n_events, n_runs, covers_archive, "
           + ", ".join(ENUM_COLS))
    df = con.execute(f"select {sel} from read_parquet('{src}') "
                     "order by gid").df()
    n = len(df)

    cols: dict[str, list] = {"gid": [int(x) for x in df.gid]}
    for c in GAUGE_COLS:
        cols[c] = col(df, c)
    cols["covers_archive"] = boolcol(df, "covers_archive")

    enums: dict[str, list] = {}
    for c in ENUM_COLS:
        vals = [None if pd.isna(v) else v for v in df[c].tolist()]
        levels = sorted({v for v in vals if v is not None}, key=str)
        idx = {v: i for i, v in enumerate(levels)}
        enums[c] = [str(v) for v in levels]
        cols[c] = [idx.get(v, -1) if v is not None else -1 for v in vals]

    # The retrospective half. These ride in `cols`, alongside every gauge,
    # rather than in the `scored` subset below, because the two halves do not
    # cover the same gauges: the historical run reaches ~48,000 and the
    # forecast ~22,000, and about 26,000 gauges have a retrospective score and
    # no forecast at all. Putting them in `scored` would silently drop those.
    hist = load_hist()
    if hist:
        for name, src_col in HIST_COLS.items():
            # Left out entirely when the run did not carry it, rather than
            # shipped as a column of nulls: an absent key is what tells the
            # page's hasData() to take those layers out of the picker.
            if src_col not in _hist_cols:
                continue
            # h_n is a tally of paired days. r4() keeps FOUR SIGNIFICANT
            # FIGURES, which is right for a score and wrong for a count --
            # 27,759 days would be served as 27,760.
            fin = (lambda v: None if v is None or v != v
                   else (int(v) if name == "h_n" else r4(v)))
            cols[name] = [fin((hist.get(int(g)) or {}).get(src_col))
                          for g in df.gid]
        _meta["hist"] = dict(_hist_meta)
        _meta["hist"]["gauges"] = len(hist)

    # The forecast half, for the gauges that have one.
    pos = {int(g): i for i, g in enumerate(df.gid)}
    have = set(con.execute(f"describe select * from read_parquet('{src}')")
               .df().column_name)
    gcols = [c for c in GRID_COLS if c in have]
    garrs = [c for c in GRID_ARRAYS if c in have]
    # A gauge is in the forecast half if EITHER half of the pipeline scored it.
    #
    # This used to read `where n_runs is not null`, which is the event run's
    # predicate, and that silently dropped the 11,538 gauges the comprehensive
    # run scored on every day but which never flooded. Those are exactly the
    # gauges the all-days layers exist to show -- a model that correctly says
    # "no flood" is the other half of the result -- so the map was reporting
    # the intersection of the two runs while labelling it the whole.
    where = "n_runs is not null"
    if "grid_pairs" in have:
        where += " or grid_pairs is not null"
    sdf = con.execute(
        f"select gid, {', '.join(SCORE_COLS + ARRAY_COLS_LEAD + ARRAY_COLS_LEVEL + gcols + garrs)} "
        f"from read_parquet('{src}') where {where} order by gid"
    ).df()
    scored = [pos[int(g)] for g in sdf.gid]
    sc: dict[str, list] = {}
    for c in SCORE_COLS + gcols:
        sc[c] = col(sdf, c)
    for c in ARRAY_COLS_LEAD + ARRAY_COLS_LEVEL + garrs:
        sc[c] = [aslist(row) for row in sdf[c].tolist()]

    # CRPSS against the model driven by reanalysis, instead of against the
    # gauge's own seasonal climatology. Joined here rather than written into
    # gauge_map.parquet because it is a product of the all-days run while the
    # map table is built by the event run: joining at serve time means
    # re-scoring one never forces a rebuild of the other.
    #
    #   1 - sum(CRPS of the 51 members) / sum(AE of the retrospective)
    #
    # The denominator is an absolute error because the CRPS of a deterministic
    # point forecast IS its absolute error -- the only reason a one-member
    # reference can stand inside a CRPS skill score at all. Both sums are
    # restricted to the days the retrospective covers, which is why the
    # numerator is sum_crps_on_retro and not sum_crps.
    sc["grid_crpss_retro"] = [None] * len(scored)
    if CRPSS_RETRO.exists():
        rdf = con.execute(
            "select gid, sum(sum_crps_on_retro) as num, "
            "sum(sum_ae_retro) as den "
            f"from read_parquet('{CRPSS_RETRO}') group by gid"
        ).df()
        spos = {int(g): i for i, g in enumerate(sdf.gid)}
        hit = 0
        for g, num, den in zip(rdf.gid, rdf.num, rdf.den):
            i = spos.get(int(g))
            if i is None or not np.isfinite(den) or den <= 0:
                continue
            sc["grid_crpss_retro"][i] = r4(1.0 - num / den)
            hit += 1
        print(f"  CRPSS vs the retrospective on {hit:,} gauges")
    else:
        print(f"  no {CRPSS_RETRO.name} -- the retrospective CRPSS layer "
              "will be empty")

    # RPSS and the Brier skill score against the same reference, so that every
    # skill score on the map divides by the same thing. The numerator comes
    # from the grid scorer and the denominator from stage 5k; both are summed
    # over the gauge-leads the retrospective reaches, which is a shade fewer
    # than the forecast was scored on.
    #
    # THE REFERENCE IS WEAKER THAN CLIMATOLOGY HERE, which is the opposite of
    # the usual worry about a deterministic reference in category space.
    # Measured: 0.0222 RPS per day against climatology's 0.0132. The
    # retrospective lands in the observed band on 98.29% of days, but it bands
    # on the MODEL's ladder while the observation bands on the GAUGE's, and the
    # two disagree often enough to carry a denominator.
    sc["grid_rpss_retro"] = [None] * len(scored)
    sc["grid_bss_rp2_retro"] = [None] * len(scored)
    if RETRO_CAT.exists() and SCORES_GRID.exists():
        cdf = con.execute(f"""
            select r.gid,
                   sum(g.rps)      as num_rps,
                   sum(r.sum_rps_retro) as den_rps,
                   sum(g.bs_rp2)   as num_bs,
                   sum(r.sum_bs_retro)  as den_bs
              from read_parquet('{RETRO_CAT}') r
              join read_parquet('{SCORES_GRID}') g
                on g.gid = r.gid and g.lead = r.lead
             where r.n_retro > 0
             group by r.gid""").df()
        spos = {int(g): i for i, g in enumerate(sdf.gid)}
        hr = hb = 0
        for row in cdf.itertuples(index=False):
            i = spos.get(int(row.gid))
            if i is None:
                continue
            if np.isfinite(row.den_rps) and row.den_rps > 0:
                sc["grid_rpss_retro"][i] = r4(1.0 - row.num_rps / row.den_rps)
                hr += 1
            if np.isfinite(row.den_bs) and row.den_bs > 0:
                sc["grid_bss_rp2_retro"][i] = r4(1.0 - row.num_bs / row.den_bs)
                hb += 1
        print(f"  RPSS vs the retrospective on {hr:,} gauges, "
              f"Brier skill on {hb:,}")
    else:
        print(f"  no {RETRO_CAT.name} -- run s5k_retro_cat_refs.py; the "
              "retrospective RPSS and Brier layers will be empty")

    # The same question asked inside the flood windows (stage 5g). The
    # every-day layer above and this one disagree in SIGN against climatology
    # and agree against the retrospective, which is the whole argument for
    # carrying both: pooled, the flood windows give -0.21 on the climatology
    # reference and +0.11 on this one.
    #
    # Two columns, because they answer different questions. sum_crps is the
    # 51-member ensemble, which is allowed to hedge where a point forecast is
    # not; sum_crps_mae is the ensemble MEAN's absolute error, which is the
    # like-for-like comparison against a deterministic retrospective. The
    # ensemble figure flatters the forecast and is the one usually quoted, so
    # both are carried and the layer note says which is which.
    sc["crpss_retro"] = [None] * len(scored)
    sc["crpss_retro_mean"] = [None] * len(scored)
    sc["crpss_retro_by_lead"] = [None] * len(scored)
    if CRPSS_RETRO_EV.exists():
        spos = {int(g): i for i, g in enumerate(sdf.gid)}
        edf = con.execute(
            "select gid, sum(sum_crps) as num, sum(sum_crps_mae) as num_mean, "
            "sum(sum_ae_retro) as den "
            f"from read_parquet('{CRPSS_RETRO_EV}') group by gid").df()
        hit = 0
        for g, num, num_mean, den in zip(edf.gid, edf.num, edf.num_mean, edf.den):
            i = spos.get(int(g))
            if i is None or not np.isfinite(den) or den <= 0:
                continue
            sc["crpss_retro"][i] = r4(1.0 - num / den)
            if np.isfinite(num_mean):
                sc["crpss_retro_mean"][i] = r4(1.0 - num_mean / den)
            hit += 1
        ldf = con.execute(
            "select gid, lead, 1 - sum(sum_crps)/nullif(sum(sum_ae_retro),0) as v "
            f"from read_parquet('{CRPSS_RETRO_EV}') group by gid, lead "
            "order by gid, lead").df()
        nlead = int(ldf["lead"].max()) + 1 if len(ldf) else 0
        for g, grp in ldf.groupby("gid", sort=False):
            i = spos.get(int(g))
            if i is None:
                continue
            row = [None] * nlead
            for L, v in zip(grp["lead"], grp["v"]):
                if v is not None and np.isfinite(v):
                    row[int(L)] = r4(v)
            sc["crpss_retro_by_lead"][i] = row
        print(f"  flood-window CRPSS vs the retrospective on {hit:,} gauges")
    else:
        print(f"  no {CRPSS_RETRO_EV.name} -- run s5g_crpss_retro_events.py; "
              "the flood-window retrospective layers will be empty")

    # Series Distance (stage 5f), collapsed run -> gauge. Each run's value is
    # ALREADY a median over its 51 members, so a gauge value here is a median
    # of medians -- the same caution the MAPTE note carries, and the reason the
    # layer notes say so rather than leaving it to be discovered.
    #
    # The isfinite filters are load-bearing, not defensive. amp_med and
    # abstim_mean are a float NaN rather than a SQL NULL wherever no member
    # rose far enough to have a limb, so `is not null` does NOT filter them and
    # median() returns the NaN, which then paints a blank gauge and drags any
    # quantile-based colour scale with it.
    for _k in ("sd_occ", "sd_amp", "sd_tim", "sd_dir"):
        sc[_k] = [None] * len(scored)
    if SERIES_DIST.exists():
        spos = {int(g): i for i, g in enumerate(sdf.gid)}
        ddf = con.execute(
            "select gid, "
            "  median(occ_med)     filter (where isfinite(occ_med))     as occ, "
            "  median(amp_med)     filter (where isfinite(amp_med))     as amp, "
            "  median(abstim_mean) filter (where isfinite(abstim_mean)) as tim, "
            # extra MINUS miss, not the other way round: this page's diverging
            # layers all read blue-good / red-bad (see the crpss_retro note),
            # and under-flooding is the bad outcome. Signing it this way puts
            # the common case on the red side instead of inventing a second
            # convention for one layer.
            "  median(extra_med - miss_med) "
            "    filter (where isfinite(miss_med) and isfinite(extra_med)) as dir "
            f"from read_parquet('{SERIES_DIST}') group by gid").df()
        hit = 0
        for g, _occ, _amp, _tim, _dir in zip(
                ddf.gid, ddf.occ, ddf.amp, ddf.tim, ddf["dir"]):
            i = spos.get(int(g))
            if i is None:
                continue
            if not pd.isna(_occ):
                sc["sd_occ"][i] = r4(_occ)
            if not pd.isna(_amp):
                sc["sd_amp"][i] = r4(_amp)
            if not pd.isna(_tim):
                sc["sd_tim"][i] = r4(_tim)
            if not pd.isna(_dir):
                sc["sd_dir"][i] = r4(_dir)
            hit += 1
        print(f"  Series Distance on {hit:,} gauges")
    else:
        print(f"  no {SERIES_DIST.name} -- run s5f_series_distance.py; "
              "the Series Distance layers will be empty")

    # n_runs lives in the main frame, not the score frame -- it is a gauge fact
    n_event = int(df["n_runs"].notna().sum())
    n_grid = int(sdf["grid_pairs"].notna().sum()) if "grid_pairs" in sdf else 0

    payload = {
        "n": n,
        "n_event_scored": n_event,
        "n_grid_scored": n_grid,
        "meta": _meta,
        "cols": cols,
        "enums": enums,
        "scored": scored,
        "score": sc,
        "basemap": build_basemap(),
    }
    raw = json.dumps(payload, allow_nan=False).encode()
    gz = gzip.compress(raw, 6)
    print(f"payload: {n:,} gauges, {len(scored):,} scored "
          f"({n_event:,} with a flood, {n_grid:,} on every day)  "
          f"({len(raw)/1e6:.1f} MB raw, {len(gz)/1e6:.1f} MB gzipped)")
    return gz


# ---- flow-duration curves, for drawing a panel in percentiles ------------
#
# A discharge axis cannot be read across gauges: the same number is a drought
# on one river and a flood on another. Each gauge's own record turns a flow
# into a position on one 0-100 scale that means the same thing everywhere.
#
# Two curves, because the two axes are not the same quantity. The observation
# belongs on the GAUGE's curve. The members belong on the MODEL's -- the same
# argument that puts the Brier threshold on the model's return levels, since
# ranking the model's discharge inside the gauge's distribution charges the
# forecast for the model's reach-level bias before the weather is considered.
# Drawn on the gauge curve BOTH axes get one monotone transform, so no point
# crosses the 1:1 line and the picture is the m3/s picture, legibly. On the
# model curve points do move. The panel offers both.
_fdc = None
_PGRID = np.arange(101, dtype="float64")


def fdc_tables():
    global _fdc
    if _fdc is None:
        if not FDC.exists():
            _fdc = ({}, {})
        else:
            t = pq.read_table(FDC)
            gid = t.column("gid").to_numpy()
            g = {}
            m = {}
            for i, k in enumerate(gid.tolist()):
                gv = t.column("gauge_fdc")[i].as_py()
                mv = t.column("model_fdc")[i].as_py()
                if gv is not None and len(gv) == _PGRID.size:
                    g[k] = np.asarray(gv, dtype="float64")
                if mv is not None and len(mv) == _PGRID.size:
                    m[k] = np.asarray(mv, dtype="float64")
            _fdc = (g, m)
    return _fdc


def to_pct(curve, vals):
    """Where each flow sits on a 0-100 scale of that curve.

    A flat stretch in the curve -- a river that reads zero for months -- maps
    every flow inside it to the bottom of the stretch rather than its middle,
    which is the conservative direction: it never claims a dry day was high.
    """
    if curve is None:
        return None
    out = np.interp(np.asarray(vals, dtype="float64"), curve, _PGRID)
    return [round(float(v), 2) for v in out]


def gauge_boxes(gid: int) -> dict:
    """One gauge's forecasts as shapes: five quantiles against the observation.

    This is the panel in WMO-1364 Figure 6, and the same panel carries
    reliability (Figure 8) and resolution (Figure 9) as annotations. The
    accumulators cannot draw it -- they answer "how good on average", and this
    needs each forecast kept whole.
    """
    if not BOXES.exists():
        return {"lead": None, "cases": []}
    con = duckdb.connect()
    df = con.execute(
        f"select obs, qmin, q20, q50, q80, qmax from read_parquet('{BOXES}') "
        "where gid = ? order by obs", [gid]).df()
    meta = pq.read_schema(BOXES).metadata or {}
    lead = int(meta.get(b"lead", b"-1"))
    rows = [list(row) for row in df.itertuples(index=False)]
    gfdc, mfdc = fdc_tables()
    gc, mc = gfdc.get(gid), mfdc.get(gid)
    pct_gauge = pct_model = None
    if rows and gc is not None:
        flat = [v for row in rows for v in row]
        pg = to_pct(gc, flat)
        pct_gauge = [pg[i:i + 6] for i in range(0, len(pg), 6)]
        if mc is not None:
            # observation on its own curve, the five member quantiles on the
            # model's -- the plot-level twin of the split thresholds
            po = to_pct(gc, [r[0] for r in rows])
            pm = to_pct(mc, [v for row in rows for v in row[1:]])
            pct_model = [[po[i]] + pm[i * 5:(i + 1) * 5]
                         for i in range(len(rows))]
    return {
        "lead": lead,
        "cases": [[r4(v) for v in row] for row in rows],
        "cases_pct_gauge": pct_gauge,
        "cases_pct_model": pct_model,
    }


# Counts are counts. r4 rounds to four significant figures, which turns
# 1,917,252 forecast-observation pairs into 1,917,000 -- fine for a score,
# wrong for the sample size the reader uses to judge it.
# Names in here are integers and are emitted whole. Everything else goes
# through r4(), which keeps FOUR SIGNIFICANT FIGURES -- fine for a score,
# wrong for a tally: a count of 22,286 gauges would be shipped as 22,290.
COUNTS = {"gauges", "pairs", "n", "events", "bss_n", "flooded", "rpss_trivial",
          "rpss_noref", "rpss_scored_dry",
          "crpss_retro_gauges", "crpss_retro_pairs",
          "rpss_retro_gauges", "bss_retro_gauges",
          "lead", "n_ref", "rps_n", "runs", "rp", "d", "gauges_limb"}


def keep(name, v):
    if name in COUNTS:
        return None if v is None or pd.isna(v) else int(v)
    return r4(v)


_overview: dict | None = None


def overview() -> dict:
    """The whole comprehensive run on one page: skill by lead, calibration, bias.

    Three things here are deliberate and each one changes what the page says.

    POOLED AND MEDIAN ARE BOTH REPORTED, ALWAYS TOGETHER. Pooling sums raw
    scores across gauges, so one river carrying a thousand cumecs outweighs a
    hundred small ones; the pooled CRPSS and the median gauge's CRPSS differ by
    a full point, and RPSS disagrees about the SIGN (-2.40 pooled, +0.73
    median). Neither is wrong -- they answer "how much error is there in total"
    and "how does a typical gauge do" -- but quoting one alone is how you get a
    headline that reverses under re-reading.

    THE RANK HISTOGRAM AND THE RELIABILITY CURVE ARE POOLED WITHOUT APOLOGY.
    Both are counts of dimensionless outcomes -- which rank, which probability
    bin -- so adding them across gauges is addition of like things, unlike
    adding cumecs of CRPS. The caveat that remains is that pooling gauges with
    different base rates inflates the uncertainty term, which the page says.

    EVERY NUMBER IS A SUM OVER WHATEVER DATES HAVE BEEN SCORED. The
    accumulators are additive, so a partial archive gives a smaller sample
    rather than a wrong answer -- but a smaller one, and `pairs` is how the
    reader tells which.
    """
    global _overview
    if _overview is not None:
        return _overview
    if not SCORES_GRID.exists():
        return {"ok": False, "why": f"no {SCORES_GRID.name} -- run score-grid first"}

    con = duckdb.connect()
    con.execute(f"pragma threads={C.DUCKDB_THREADS}")
    f = f"read_parquet('{SCORES_GRID}')"

    # -- skill by lead, pooled and per-gauge-median side by side -----------
    #
    # `split` decomposes each gauge-lead's mean squared error into the part a
    # wider ensemble could fix and the part it could not:
    #
    #     MSE = bias^2 + variance-of-error
    #
    # with the sample bias squared corrected for its own sampling noise.
    # E[bias_hat^2] = bias^2 + sigma^2/n, so on n=6 init dates the raw
    # bias_hat^2 overstates the systematic part by about a sixth of the random
    # part; the unbiased estimator is (n*bias_hat^2 - mse)/(n-1), floored at
    # zero. Uncorrected the median bias share reads 62-74%, corrected 55-69%.
    # The conclusion survives either way, but the corrected one is the one that
    # can be quoted.
    by_lead = con.execute(f"""
        with split as (
          select *,
                 sum_err2 / nullif(n, 0)                      as mse,
                 (sum_fc - sum_obs) / nullif(n, 0)            as bias_hat,
                 sqrt(sum_var / nullif(n, 0))                 as sprd,
                 greatest((n * pow((sum_fc - sum_obs) / nullif(n, 0), 2)
                           - sum_err2 / nullif(n, 0)) / nullif(n - 1, 0), 0)
                                                              as bias2
          from {f}
        )
        select lead,
               count(*)                                        as gauges,
               sum(n)                                          as pairs,
               sum(crps)      / nullif(sum(n), 0)               as crps,
               sum(crps_fair) / nullif(sum(n), 0)               as crps_fair,
               sum(crps_ref)  / nullif(sum(n_ref), 0)           as crps_ref,
               1 - sum(crps)      / nullif(sum(crps_ref), 0)    as crpss,
               1 - sum(crps_fair) / nullif(sum(crps_ref), 0)    as crpss_fair,
               1 - sum(rps)       / nullif(sum(rps_ref), 0)     as rpss,
               sqrt(sum(sum_err2) / nullif(sum(n), 0))          as rmse,
               sqrt(sum(sum_var)  / nullif(sum(n), 0))          as spread,
               sqrt(sum(sum_var)  / nullif(sum(n), 0))
                 / nullif(sqrt(sum(sum_err2) / nullif(sum(n), 0)), 0)
                                                               as spread_ratio,
               median(case when n_ref > 0
                           then 1 - (crps / nullif(n, 0))
                                  / nullif(crps_ref / nullif(n_ref, 0), 0) end)
                                                               as crpss_med,
               median(case when rps_ref_n > 0
                           then 1 - (rps / nullif(rps_n, 0))
                                  / nullif(rps_ref / nullif(rps_ref_n, 0), 0) end)
                                                               as rpss_med,
               -- and the same conditioned on a gauge that actually exceeded
               -- RP2 at this lead, because the unconditional median is a
               -- mass of 1.0s from gauges where nothing happened
               median(case when bs_sumo_rp2 > 0 and rps_ref_n > 0
                           then 1 - (rps / nullif(rps_n, 0))
                                  / nullif(rps_ref / nullif(rps_ref_n, 0), 0) end)
                                                               as rpss_med_wet,
               count(case when bs_sumo_rp2 > 0 then 1 end)     as flooded,
               median(case when sum_err2 > 0
                           then sqrt(sum_var / nullif(n, 0))
                                  / nullif(sqrt(sum_err2 / nullif(n, 0)), 0) end)
                                                               as sr_med,
               -- THE SAME RATIO WITH EACH GAUGE'S OWN MEAN BIAS TAKEN OUT.
               -- MSE = bias^2 + variance-of-error, and at the median gauge
               -- bias^2 is 50.9% of it. A spread/error ratio below one is
               -- therefore not evidence of under-dispersion: debiased it comes
               -- out ABOVE one. Both are drawn so the difference is visible
               -- rather than asserted.
               median(case when sum_err2 / nullif(n, 0)
                             - pow((sum_fc - sum_obs) / nullif(n, 0), 2) > 0
                           then sqrt(sum_var / nullif(n, 0))
                                / sqrt(sum_err2 / nullif(n, 0)
                                       - pow((sum_fc - sum_obs) / nullif(n, 0), 2))
                      end)                                     as sr_med_debias,

               -- THE SAME SPLIT IN CUMECS, so a reader can see WHICH of the
               -- two the error is made of rather than inferring it from a
               -- ratio. All four are medians over gauges, in m3/s:
               median(sprd)                                    as e_spread,
               median(sqrt(mse))                               as e_total,
               median(sqrt(bias2))                             as e_systematic,
               median(sqrt(greatest(mse - bias2, 0)))          as e_random,
               median(bias2 / nullif(mse, 0))                  as bias_share,
               -- and the honest dispersion ratio: spread against the random
               -- part only, which is the only part spread could ever match
               median(case when mse - bias2 > 0
                           then sprd / sqrt(mse - bias2) end)  as sr_med_rand,
               avg((bias_hat > 0)::int)                        as share_high,
               -- THE OFFSET POINTS OPPOSITE WAYS IN THE TWO REGIMES, and the
               -- median over all gauge-leads is 98% quiet ones, so the single
               -- "systematic share" above hides a sign flip. Split it.
               avg(case when bs_sumo_rp2 > 0 then (bias_hat > 0)::int end)
                                                               as share_high_wet,
               avg(case when bs_sumo_rp2 = 0 then (bias_hat > 0)::int end)
                                                               as share_high_dry,
               median(case when bs_sumo_rp2 > 0 then bias_hat end)
                                                               as bias_med_wet,
               median(case when bs_sumo_rp2 = 0 then bias_hat end)
                                                               as bias_med_dry
        from split where n >= 2 group by lead order by lead""").df()

    # -- the headline, each score computed per gauge first then pooled -----
    head = con.execute(f"""
        with per as (
          select gid,
                 sum(n) as n,
                 -- THE RAW SCORE, IN CUMECS, NOT JUST THE SKILL RATIO.
                 -- CRPSS says whether the forecast beat climatology; it cannot
                 -- say whether either of them is any good in absolute terms, or
                 -- how big the error is next to the river. These three carry
                 -- that, and the relative one is the only one of the three that
                 -- can be compared between a creek and a continental river.
                 sum(crps)/nullif(sum(n),0)              as crps_abs,
                 sum(crps_ref)/nullif(sum(n_ref),0)      as crps_ref_abs,
                 case when sum(sum_obs) > 0
                      then (sum(crps)/nullif(sum(n),0))
                           / (sum(sum_obs)/nullif(sum(n),0)) end as crps_rel,
                 1 - sum(crps)/nullif(sum(crps_ref),0) as crpss,
                 1 - sum(rps)/nullif(sum(rps_ref),0)   as rpss,
                 sqrt(sum(sum_var)/nullif(sum(n),0))
                   / nullif(sqrt(sum(sum_err2)/nullif(sum(n),0)),0) as sr,
                 sum(sum_var)                            as v,
                 sum(sum_err2)/nullif(sum(n),0)          as mse,
                 pow((sum(sum_fc)-sum(sum_obs))/nullif(sum(n),0), 2) as bias2,
                 (sum(sum_fc)-sum(sum_obs))/nullif(sum(n),0)         as bias,
                 sum(bs_rp2)/nullif(sum(bs_n_rp2),0)     as bs,
                 sum(bs_sumo_rp2)/nullif(sum(bs_n_rp2),0) as base,
                 sum(bs_sumo_rp2)                        as ev,
                 sum(rps) = 0                            as rps0,
                 -- A QUIET GAUGE IS EXCLUDED, NOT SCORED 1.0. Where the river
                 -- never approaches its own RP2, climatology's bands are as
                 -- empty as the forecast's, so rps_ref is 0 as well and the
                 -- score is 0/0 -- null, and out of every median. The page
                 -- used to say these gauges scored a perfect 1.0 and sat above
                 -- the median; measured, 9,062 of them have no reference at
                 -- all and exactly 5 score 1.0.
                 coalesce(sum(rps_ref), 0) = 0           as noref
          from {f} group by gid)
        select count(*)                                   as gauges,
               sum(n)                                     as pairs,
               median(crps_abs)                           as crps_med,
               median(crps_ref_abs)                       as crps_ref_med,
               median(crps_rel)                           as crps_rel_med,
               median(crpss)                              as crpss_med,
               median(rpss)                               as rpss_med,
               median(sr)                                 as sr_med,
               median(case when base > 0 and base < 1
                           then 1 - bs / (base * (1 - base)) end) as bss_med,
               median(bias2 / nullif(mse, 0))                     as bias_share,
               median(case when mse - bias2 > 0
                           then sqrt(v / nullif(n, 0)) / sqrt(mse - bias2) end)
                                                                  as sr_med_debias,
               avg((bias > 0)::int)                               as share_high,
               count(case when base > 0 and base < 1 then 1 end)  as bss_n,
               -- RPSS IS DEGENERATE ON A QUIET GAUGE AND THE MEDIAN HIDES IT.
               -- Half of these gauges never put a single member above RP2 and
               -- never flooded, so their RPS is exactly 0 and their RPSS is 1
               -- by construction -- not skill, just a climatology penalised
               -- for admitting any chance of a flood on a river that had none.
               -- The honest figure is conditioned on a gauge that flooded.
               count(case when rps0 then 1 end)                   as rpss_trivial,
               count(case when noref then 1 end)                  as rpss_noref,
               count(case when not noref and ev = 0 then 1 end)   as rpss_scored_dry,
               count(case when ev > 0 then 1 end)                 as flooded,
               median(case when ev > 0 then rpss end)             as rpss_med_flooded,
               median(case when ev > 0 then crpss end)            as crpss_med_flooded
        from per""").df().iloc[0].to_dict()
    pooled = con.execute(f"""
        select sum(crps)/nullif(sum(n),0)              as crps_abs,
               sum(crps_ref)/nullif(sum(n_ref),0)      as crps_ref_abs,
               case when sum(sum_obs) > 0
                    then (sum(crps)/nullif(sum(n),0))
                         / (sum(sum_obs)/nullif(sum(n),0)) end as crps_rel,
               1 - sum(crps)/nullif(sum(crps_ref),0)   as crpss,
               1 - sum(rps)/nullif(sum(rps_ref),0)     as rpss,
               sqrt(sum(sum_var)/nullif(sum(n),0))
                 / nullif(sqrt(sum(sum_err2)/nullif(sum(n),0)),0) as sr,
               sum(bs_rp2)/nullif(sum(bs_n_rp2),0)     as bs,
               sum(bs_sumo_rp2)/nullif(sum(bs_n_rp2),0) as base
        from {f}""").df().iloc[0].to_dict()
    base = pooled.get("base") or 0.0
    pooled["bss"] = (1 - pooled["bs"] / (base * (1 - base))
                     if 0 < base < 1 and pooled.get("bs") is not None else None)

    # -- the same CRPS against the retrospective instead of climatology ----
    #
    # The Summary tab reports ONE CRPSS and it is this one, so that it matches
    # the single CRPSS layer the map draws. Same numerator, different
    # denominator: the forecast's CRPS against the absolute error of the same
    # model driven by reanalysis. The CRPS of a deterministic point forecast IS
    # its absolute error, which is the only reason a one-member reference can
    # stand inside a CRPS skill score at all.
    #
    # The reference is most of the answer. Against the gauge's own climatology
    # the score is dominated by the model's standing error at the reach, which
    # the forecast inherits and cannot fix; this reference holds that constant
    # and scores what the weather forecast added. Climatology is also the far
    # harder opponent in absolute terms -- 25.4 cumecs of CRPS against the
    # reanalysis run's 57.5 -- which is the whole of the sign change.
    #
    # n == n_retro on every row of this table (measured: 334,305 of 334,305),
    # so numerator and denominator are sums over the same days, and the join
    # below carries crps_fair for exactly those days rather than for a wider
    # set. The join keeps 333,875 gauge-lead cells of the grid's 335,489: the
    # rest are cells the retrospective does not reach, and that is why the
    # Gauges count on this score is short of the one beside it.
    head["crpss_retro_gauges"] = None
    for k in ("crpss_retro_med", "crps_on_retro_med", "crps_retro_med"):
        head[k] = None
    for k in ("crpss_retro", "crps_on_retro_abs", "crps_retro_abs"):
        pooled[k] = None
    if CRPSS_RETRO.exists():
        rsql = f"""
          select gid, cast(lead as integer) as lead,
                 n_retro, sum_crps_on_retro as crps_on, sum_ae_retro as ae
            from read_parquet('{CRPSS_RETRO}')
           where n_retro > 0"""
        rl = con.execute(f"""
            with r as ({rsql}),
                 gf as (select gid, cast(lead as integer) as lead, crps_fair
                          from {f}),
                 j as (select r.lead, r.n_retro, r.crps_on, r.ae, gf.crps_fair
                         from r join gf on gf.gid = r.gid and gf.lead = r.lead)
            select lead,
                   count(*)                              as crpss_retro_gauges,
                   sum(n_retro)                          as crpss_retro_pairs,
                   1 - sum(crps_on)/nullif(sum(ae), 0)   as crpss_retro,
                   1 - sum(crps_fair)/nullif(sum(ae), 0) as crpss_retro_fair,
                   median(case when ae > 0 then 1 - crps_on/ae end)
                                                         as crpss_retro_med
              from j group by lead order by lead""").df()
        by_lead["lead"] = by_lead["lead"].astype(int)
        rl["lead"] = rl["lead"].astype(int)
        by_lead = by_lead.merge(rl, on="lead", how="left")

        rg = con.execute(f"""
            with r as (
              select gid, sum(n_retro) as n, sum(sum_crps_on_retro) as crps_on,
                     sum(sum_ae_retro) as ae
                from read_parquet('{CRPSS_RETRO}')
               where n_retro > 0 group by gid)
            select count(*)                                   as gauges,
                   sum(n)                                     as pairs,
                   sum(crps_on)/nullif(sum(n), 0)             as crps_on_abs,
                   sum(ae)/nullif(sum(n), 0)                  as crps_retro_abs,
                   1 - sum(crps_on)/nullif(sum(ae), 0)        as crpss,
                   median(crps_on/nullif(n, 0))               as crps_on_med,
                   median(ae/nullif(n, 0))                    as crps_retro_med,
                   median(case when ae > 0 then 1 - crps_on/ae end) as crpss_med
              from r""").df().iloc[0].to_dict()
        head["crpss_retro_gauges"] = int(rg["gauges"])
        head["crpss_retro_pairs"] = int(rg["pairs"])
        head["crpss_retro_med"] = rg["crpss_med"]
        head["crps_on_retro_med"] = rg["crps_on_med"]
        head["crps_retro_med"] = rg["crps_retro_med"]
        pooled["crpss_retro"] = rg["crpss"]
        pooled["crps_on_retro_abs"] = rg["crps_on_abs"]
        pooled["crps_retro_abs"] = rg["crps_retro_abs"]
        print(f"  overview: CRPSS vs the retrospective on "
              f"{int(rg['gauges']):,} gauges, pooled {rg['crpss']:+.4f}")

    # -- and the two category scores against the same reference (stage 5k) --
    head["rpss_retro_gauges"] = head["bss_retro_gauges"] = None
    for k in ("rpss_retro_med", "bss_retro_med", "rps_retro_abs_med",
              "bs_retro_abs_med"):
        head[k] = None
    for k in ("rpss_retro", "bss_retro", "rps_retro_abs", "bs_retro_abs",
              "rps_on_retro_abs", "bs_on_retro_abs"):
        pooled[k] = None
    if RETRO_CAT.exists():
        joined = f"""
          select r.gid, r.lead, r.n_retro,
                 g.rps as num_rps, r.sum_rps_retro as den_rps,
                 g.bs_rp2 as num_bs, r.sum_bs_retro as den_bs
            from read_parquet('{RETRO_CAT}') r
            join {f} g on g.gid = r.gid and g.lead = r.lead
           where r.n_retro > 0"""
        cl = con.execute(f"""
            with j as ({joined})
            select lead,
                   count(*)                                   as rpss_retro_gauges,
                   1 - sum(num_rps)/nullif(sum(den_rps), 0)   as rpss_retro,
                   1 - sum(num_bs)/nullif(sum(den_bs), 0)     as bss_retro,
                   median(case when den_rps > 0
                               then 1 - num_rps/den_rps end)  as rpss_retro_med,
                   median(case when den_bs > 0
                               then 1 - num_bs/den_bs end)    as bss_retro_med
              from j group by lead order by lead""").df()
        by_lead["lead"] = by_lead["lead"].astype(int)
        cl["lead"] = cl["lead"].astype(int)
        by_lead = by_lead.merge(cl, on="lead", how="left")

        cg = con.execute(f"""
            with j as ({joined}),
                 per as (select gid, sum(n_retro) n, sum(num_rps) nr,
                                sum(den_rps) dr, sum(num_bs) nb, sum(den_bs) db
                           from j group by gid)
            select count(*)                                    as gauges,
                   sum(n)                                      as pairs,
                   1 - sum(nr)/nullif(sum(dr), 0)              as rpss,
                   1 - sum(nb)/nullif(sum(db), 0)              as bss,
                   sum(nr)/nullif(sum(n), 0)                   as rps_fc,
                   sum(dr)/nullif(sum(n), 0)                   as rps_ref,
                   sum(nb)/nullif(sum(n), 0)                   as bs_fc,
                   sum(db)/nullif(sum(n), 0)                   as bs_ref,
                   median(case when dr > 0 then 1 - nr/dr end) as rpss_med,
                   median(case when db > 0 then 1 - nb/db end) as bss_med,
                   median(dr/nullif(n, 0))                     as rps_ref_med,
                   median(db/nullif(n, 0))                     as bs_ref_med,
                   count(case when dr > 0 then 1 end)          as n_rpss,
                   count(case when db > 0 then 1 end)          as n_bss
              from per""").df().iloc[0].to_dict()
        head["rpss_retro_gauges"] = int(cg["n_rpss"])
        head["bss_retro_gauges"] = int(cg["n_bss"])
        head["rpss_retro_med"] = cg["rpss_med"]
        head["bss_retro_med"] = cg["bss_med"]
        head["rps_retro_abs_med"] = cg["rps_ref_med"]
        head["bs_retro_abs_med"] = cg["bs_ref_med"]
        pooled["rpss_retro"] = cg["rpss"]
        pooled["bss_retro"] = cg["bss"]
        pooled["rps_retro_abs"] = cg["rps_ref"]
        pooled["bs_retro_abs"] = cg["bs_ref"]
        pooled["rps_on_retro_abs"] = cg["rps_fc"]
        pooled["bs_on_retro_abs"] = cg["bs_fc"]
        print(f"  overview: RPSS vs the retrospective pooled "
              f"{cg['rpss']:+.4f} on {int(cg['n_rpss']):,} gauges, "
              f"Brier skill {cg['bss']:+.4f}")
    else:
        print(f"  no {CRPSS_RETRO.name} -- the Summary tab's CRPSS rows "
              f"will read as blank")

    # -- the rank histogram, pooled over gauges, kept per lead -------------
    import numpy as np
    rk = con.execute(f"select lead, rank_counts from {f}").df()
    nbins = len(rk.rank_counts.iloc[0]) if len(rk) else 52
    rank_by_lead: dict[str, list] = {}
    tot = np.zeros(nbins, dtype="int64")
    for lead, arr in zip(rk.lead, rk.rank_counts):
        a = np.asarray(arr, dtype="int64")
        k = str(int(lead))
        rank_by_lead[k] = (rank_by_lead.get(k, np.zeros(nbins, "int64")) + a)
        tot += a
    rank = {k: v.tolist() for k, v in rank_by_lead.items()}
    rank["all"] = tot.tolist()

    # -- reliability and the Brier pieces, per level ------------------------
    rel: dict = {}
    brier: dict = {}
    if RELIABILITY.exists():
        rdf = con.execute(f"select * from read_parquet('{RELIABILITY}') "
                          "order by level, lead, bin").df()
        nb = int(rdf["bin"].max()) + 1 if len(rdf) else 11
        for lv, g in rdf.groupby("level"):
            key = str(int(lv))
            per_lead: dict = {}
            allbins = [[0.0, 0.0, 0.0] for _ in range(nb)]
            for ld, gg in g.groupby("lead"):
                rows = [[0.0, 0.0, 0.0] for _ in range(nb)]
                for b, n_, e, sp in zip(gg["bin"], gg["n"], gg["events"], gg["sum_p"]):
                    rows[int(b)] = [float(n_), float(e), float(sp)]
                    allbins[int(b)][0] += float(n_)
                    allbins[int(b)][1] += float(e)
                    allbins[int(b)][2] += float(sp)
                per_lead[str(int(ld))] = rows
            per_lead["all"] = allbins
            rel[key] = per_lead
        bdf = con.execute(f"""
            select lead,
                   {', '.join(f"sum(bs_n_rp{rp}) n{rp}, sum(bs_rp{rp}) s{rp}, "
                              f"sum(bs_sumo_rp{rp}) o{rp}" for rp in (2, 5, 10))}
            from {f} group by lead order by lead""").df()
        for rp in (2, 5, 10):
            per_lead = {str(int(r.lead)): {"n": float(getattr(r, f"n{rp}")),
                                           "bs": float(getattr(r, f"s{rp}")),
                                           "events": float(getattr(r, f"o{rp}"))}
                        for r in bdf.itertuples()}
            n_all = sum(v["n"] for v in per_lead.values())
            per_lead["all"] = {"n": n_all,
                               "bs": sum(v["bs"] for v in per_lead.values()),
                               "events": sum(v["events"] for v in per_lead.values())}
            brier[str(rp)] = per_lead

    # -- the peak box, pooled and split by lead and by return period -------
    #
    # Pooling is right here for the same reason it is right for the rank
    # histogram: every one of these is a share or a ratio, not a discharge, so
    # a big river and a small one contribute one run each.
    pb: dict = {}
    if PEAKBOX.exists():
        pf = f"read_parquet('{PEAKBOX}')"
        # The containment tests need a timing axis matched to the observation.
        # s5d_peakbox writes per-member peak-DAY counts for that; an older
        # table has not got them, so fall back to the instant tests and say so.
        pbcols = {c[0] for c in con.execute(f"describe select * from {pf}")
                  .fetchall()}
        day_res = {"n_on", "n_early", "n_late", "nmem"} <= pbcols
        print("  peak box: timing axis is "
              + ("the member peak DAY" if day_res
                 else "the 00:00 instant -- no n_on column, rebuild s5d"))
        timing_sql = """
                   -- Matched resolution. The gauge is a daily series, so the
                   -- DAY is the finest timing question the observation can
                   -- pose. day_in below pins it to 00:00 and then asks an
                   -- hourly question of it, which fails in one direction only
                   -- -- every run the loose reading rescues has the whole
                   -- member range AFTER the stamp, not one before it -- and
                   -- files a run with all 51 members on the correct day as a
                   -- miss. 1,632 such runs also had the height contained.
                   n_on > 0                                      as day_hit,
                   -- The middle half of the members, read off the three
                   -- ordered bins: p25 <= obs_day iff at least a quarter of
                   -- members sit at or below it, and p75 >= obs_day iff at
                   -- most three quarters sit strictly below. Exact on the
                   -- bins; being a step function it cannot resolve inside one.
                   (n_early + n_on) >= 0.25 * nmem
                     and n_early <= 0.75 * nmem                  as iqr_day_hit,
        """ if day_res else """
                   s_tmin <= obs_t*24.0 and s_tmax >= obs_t*24.0 as day_hit,
                   s_t25  <= obs_t*24.0 and s_t75  >= obs_t*24.0 as iqr_day_hit,
        """
        member_sql = """
            sum(n_on)::double    / nullif(sum(nmem), 0) as mem_on_day,
            sum(n_early)::double / nullif(sum(nmem), 0) as mem_early,
            sum(n_late)::double  / nullif(sum(nmem), 0) as mem_late,
        """ if day_res else ""
        base = """
          with r as (
            select *,
                   s_tmin <= obs_t*24.0 and s_tmax >= obs_t*24.0 as day_in,
                   s_t25  <= obs_t*24.0 and s_t75  >= obs_t*24.0 as iqr_day,
                   obs_q between s_qmin and s_qmax               as height_in,
                   obs_q between s_q25  and s_q75                as iqr_height,
                   abs(s_tmed/24.0 - obs_t)                      as d_time,
                   abs(line_t - obs_t)                           as d_time_line,
                   -- MAPTE needs a reference or it is just a window width.
                   -- The null here is "a flood is coming inside this window
                   -- and I know nothing about when": a peak time drawn
                   -- uniformly from the window. For t ~ U(lo,hi) with the
                   -- observation inside,
                   --     E|t - obs| = ((obs-lo)^2 + (hi-obs)^2) / (2(hi-lo))
                   -- which is exact per row, so no sampling is needed.
                   case when obs_t between (winlo - init)
                                       and (winhi - init + 1)
                        then (pow(obs_t - (winlo - init), 2)
                              + pow((winhi - init + 1) - obs_t, 2))
                             / (2 * ((winhi - init + 1) - (winlo - init)))
                   end                                           as d_time_ref,
                   -- the generous reading of the same test: the observation
                   -- has a DAY, not an instant, so let the whole day count
                   s_tmax >= obs_t*24.0 and s_tmin <= (obs_t+1)*24.0 as day_loose,
TIMING
            from PF where obs_q > 0)
        """.replace("TIMING", timing_sql.rstrip().rstrip(",")).replace("PF", pf)
        agg = """
            count(*)                              as runs,
            avg((day_hit and height_in)::int)     as hit,
            avg((iqr_day_hit and iqr_height)::int) as iqr_hit,
            avg(day_hit::int)                     as day_hit,
        """ + member_sql + """
            avg(day_in::int)                      as day_in,
            avg(day_loose::int)                   as day_loose,
            avg(height_in::int)                   as height_in,
            avg((obs_q > s_qmax)::int)            as above_all,
            avg((obs_q < s_qmin)::int)            as below_all,
            median(d_time)                        as dtime,
            avg(d_time)                           as mapte,
            avg(d_time_line)                      as mapte_line,
            avg(d_time_ref)                       as mapte_ref,
            1 - avg(d_time) / nullif(avg(d_time_ref), 0)   as mapte_skill,
            avg((d_time <= 1)::int)               as within1d,
            median((s_tmax - s_tmin)/24.0)        as tspread,
            -- HOW MUCH OF THE GIVEN WINDOW DOES THE ENSEMBLE RULE OUT?
            -- The timing window is built from the OBSERVED event start and
            -- end, so every timing score on this page is handed "a flood
            -- happens, and roughly when". This says what is left to answer:
            -- the member range as a fraction of that window. Near one means
            -- the ensemble spans almost everything it was given and the
            -- timing skill is refinement inside a window, not detection.
            median(case when winw > 0
                        then ((s_tmax - s_tmin)/24.0) / winw end) as spread_over_window,
            median((s_t75  - s_t25 )/24.0)        as iqr_tspread,
            median(winw)                          as winw,
            median(s_qmed/nullif(obs_q,0))        as p50_ratio,
            median(s_q75 /nullif(obs_q,0))        as p75_ratio,
            median(s_qmax/nullif(obs_q,0))        as p100_ratio,
            median(line_q/nullif(obs_q,0))        as line_ratio,
            median(subratio)                      as subratio
        """
        pb["all"] = {k: keep(k, v) for k, v in
                     con.execute(base + f"select {agg} from r").df()
                     .iloc[0].to_dict().items()}
        pb["byLead"] = [{k: keep(k, v) for k, v in row.items()} for row in
                        con.execute(base + f"select lead, {agg} from r "
                                    "group by lead having count(*) >= 200 "
                                    "order by lead").df().to_dict("records")]
        pb["byRp"] = [{k: keep(k, v) for k, v in row.items()} for row in
                      con.execute(base + f"select rp, {agg} from r "
                                  "group by rp order by rp").df().to_dict("records")]
        # -- how the MEMBERS' disagreement about timing closes in ---------
        #
        # The x axis here is NOT lead day: it is obs_t, how far ahead of the
        # observed peak the forecast started. That is the axis the question
        # "does the ensemble sharpen as the flood approaches" actually lives on.
        #
        # The window is clipped to the forecast horizon, so it must be held
        # fixed or the geometry does the talking: a run whose peak sits at the
        # window edge has nowhere to spread. Fixing winw=5 leaves 2 days of
        # window each side of the peak for every row with obs_t >= 2. Below
        # that the window cannot reach back before the init, so room_before
        # shrinks and the IQR is TRUNCATED, not small -- the page marks those
        # points rather than dropping them.
        pb["byLeadToPeak"] = [{k: keep(k, v) for k, v in row.items()} for row in
            con.execute(base + """
              select obs_t::int                             as d,
                     count(*)                               as runs,
                     median((s_t75 - s_t25 )/24.0)          as tiqr,
                     median((s_t75 - s_tmed)/24.0)          as tiqr_hi,
                     median((s_q75 - s_q25)/nullif(s_qmed,0)) as viqr,
                     median(obs_t - (winlo - init))         as room_before,
                     median((winhi - init) - obs_t)         as room_after
              from r where winw = 5
              group by 1 having count(*) >= 200 order by 1""")
            .df().to_dict("records")]

        pb["gauges"] = int(con.execute(
            f"select count(distinct gid) from {pf} where obs_q > 0").fetchone()[0])

    # -- Series Distance (stage 5f) ---------------------------------------
    #
    # The duration axis, which the peak box above structurally cannot reach: it
    # keeps each member's crest as a point and says nothing about what happens
    # after it. Series Distance matches the whole rise and fall limb instead.
    #
    # TWO SAMPLES, DELIBERATELY. The headline counts are over every run,
    # because occurrence is defined for every member. The component table is
    # over the runs where members, the collapsed line AND the retrospective all
    # produce a limb, because otherwise the three columns are each defined on a
    # different subset and the comparison between them is not like for like.
    sd = None
    if SERIES_DIST.exists():
        sdq = f"read_parquet('{SERIES_DIST}')"
        h = con.execute(f"""
            select count(*)                                   as runs,
                   count(distinct gid)                        as gauges,
                   count(distinct case when isfinite(amp_med)
                                       then gid end)          as gauges_limb,
                   sum(n_flat) / nullif(sum(nmem), 0)         as no_limb,
                   median(obs_days_over)                      as gauge_days,
                   median(ov_med)                             as member_days,
                   median(miss_med)                           as missed,
                   median(extra_med)                          as extra,
                   avg(case when miss_med  > extra_med
                            then 1.0 else 0.0 end)            as miss_dom,
                   avg(case when extra_med > miss_med
                            then 1.0 else 0.0 end)            as extra_dom
            from {sdq}""").df().to_dict("records")[0]
        m = con.execute(f"""
            select count(*)                  as n,
                   median(occ_med)           as m_occ,
                   median(amp_med)           as m_amp,
                   median(abstim_mean)       as m_tim,
                   median(line_occ)          as l_occ,
                   median(line_amp)          as l_amp,
                   median(abs(line_tim))     as l_tim,
                   median(retro_occ)         as r_occ,
                   median(retro_amp)         as r_amp,
                   median(abs(retro_tim))    as r_tim
            from {sdq}
            where isfinite(amp_med) and isfinite(line_amp)
              and isfinite(retro_amp)""").df().to_dict("records")[0]
        sd = {k: keep(k, v) for k, v in {**h, **m}.items()}

    # WHAT SAMPLE IS THIS? The scorer records it; older files predate that, so
    # fall back on max(n) at one lead -- a gauge reporting on every scored date
    # contributes exactly one pair per init date, so the maximum IS the count.
    meta = pq.read_schema(SCORES_GRID).metadata or {}
    inits = meta.get(b"inits")
    sample = {
        "inits": int(inits) if inits else int(
            con.execute(f"select max(n) from {f} where lead = 7").fetchone()[0] or 0),
        "first_init": (meta.get(b"first_init") or b"").decode() or None,
        "last_init": (meta.get(b"last_init") or b"").decode() or None,
        "planned": 229,
        # days of the month the plan fires on -- the IFS reforecast cadence,
        # not a daily run; see s3b_plan_all.GRID_DAYS
        "cadence": [1, 5, 9, 13, 17, 21, 25, 29],
        "horizon": 15,
    }
    if sample["first_init"] is None:
        stems = sorted(x.stem for x in (GRID_DIR / "extracts").glob("*.npz"))[:sample["inits"]]
        if stems:
            sample["first_init"], sample["last_init"] = stems[0], stems[-1]
            sample["reconstructed"] = True

    _overview = {
        "ok": True,
        "sample": sample,
        "peakbox": pb,
        "seriesDistance": sd,
        "leads": [int(x) for x in by_lead.lead],
        "byLead": [{k: keep(k, v) for k, v in row.items()}
                   for row in by_lead.to_dict("records")],
        "head": {k: keep(k, v) for k, v in head.items()},
        "pooled": {k: r4(v) for k, v in pooled.items()},
        "rank": rank,
        "rel": rel,
        "brier": brier,
        "levels": sorted(int(k) for k in rel) or [2, 5, 10],
        "dates": len(list(GRID_DIR.glob("extracts/*.npz"))) or None,
    }
    return _overview


def gauge_peakbox(gid: int) -> dict:
    """One gauge's largest flood, drawn as Zappa's peak box at each lead.

    The figure is per-FORECAST, not per-gauge: each run of the same event gives
    one outer box, one IQR box and one median point, and watching them move as
    the lead shortens is the thing the method exists to show. So the panel picks
    the gauge's biggest observed peak and draws every run that forecast it.

    Times come back in days RELATIVE TO THE OBSERVED PEAK, so the observation
    sits at zero and a box straddling the vertical line got the timing right.
    """
    if not PEAKBOX.exists():
        return {"ok": False}
    con = duckdb.connect()
    ev = con.execute(
        f"select eid, max(obs_q) as obs_q, max(rp) as rp, count(*) as runs "
        f"from read_parquet('{PEAKBOX}') where gid = ? and obs_q > 0 "
        f"group by eid order by obs_q desc limit 1", [gid]).df()
    if ev.empty:
        return {"ok": False}
    eid = float(ev.eid.iloc[0])
    df = con.execute(
        f"""select lead, init, nmem, obs_q, obs_t, line_q, line_t,
                   s_tmin, s_t25, s_tmed, s_t75, s_tmax,
                   s_qmin, s_q25, s_qmed, s_q75, s_qmax
            from read_parquet('{PEAKBOX}')
            where gid = ? and eid = ? order by lead""", [gid, eid]).df()
    runs = []
    for r in df.itertuples():
        runs.append({
            "lead": int(r.lead),
            "nmem": int(r.nmem),
            # hours from init -> days from the observed peak
            "t": [r4(getattr(r, f"s_t{k}") / 24.0 - r.obs_t)
                  for k in ("min", "25", "med", "75", "max")],
            "q": [r4(getattr(r, f"s_q{k}"))
                  for k in ("min", "25", "med", "75", "max")],
            "line_q": r4(r.line_q),
            "line_t": r4(float(r.line_t) - float(r.obs_t)),
        })
    return {"ok": True, "eid": eid, "rp": int(ev.rp.iloc[0]),
            "obs_q": r4(float(ev.obs_q.iloc[0])), "runs": runs}


# ---------------------------------------------------------------- the event
# hydrograph: the only place on this page where a forecast is drawn as a SERIES
# rather than reduced to a score. Everything else here answers "how wrong"; this
# answers "wrong how" -- too low, too late, too narrow -- which no scalar does.
#
# It is assembled at request time rather than precomputed because the pieces are
# already on disk and joining them costs one click, not a stage:
#
#   inventory.parquet   the event window, its peak and the gauge's RP ladder
#   observed.parquet    the observed series over that window
#   fetch_plan.parquet  which init dates were fetched for this event, and at
#                       which lead -- the ladder rungs
#   extracts/*.npz      q[row] is (51, 120): 51 members, 120 three-hourly steps
#
# THE DAILY REDUCTION IS THE MEDIAN OF EACH EIGHT, which is what
# s5c_score_grid.py scores. Taking the mean here instead would draw a hydrograph
# that does not match the numbers beside it.

_EV_LRU: dict = {}
_EV_LRU_MAX = 6


def _extract(date: str):
    """(gid, eid, q) for one init date, with the last few kept in memory.

    One .npz of the event run is about 3 MB and holds every event row that init
    touched; a six-rung ladder means six of them per click. numpy cannot read a
    single row out of a compressed member, so the whole array is decompressed
    either way -- hence the cache, which makes a second look at the same gauge
    free.
    """
    hit = _EV_LRU.get(date)
    if hit is not None:
        return hit
    f = C.EXTRACTS / f"{date.replace('-', '')}.npz"
    if not f.exists():
        return None
    z = np.load(f)
    got = (z["gid"], z["eid"], z["q"])
    if len(_EV_LRU) >= _EV_LRU_MAX:
        _EV_LRU.pop(next(iter(_EV_LRU)))
    _EV_LRU[date] = got
    return got


def gauge_events(gid: int) -> dict:
    """Every scored event at one gauge, enough to label a picker and no more."""
    if not C.INVENTORY.exists():
        return {"ok": False, "why": "no inventory.parquet"}
    con = duckdb.connect()
    df = con.execute(f"""
        select eid, start_day, end_day, peak, peak_day, rp_class,
               rp2, rp5, rp10, duration_days
          from read_parquet('{C.INVENTORY}')
         where gid = {int(gid)}
         order by peak_day""").df()
    out = []
    for r in df.itertuples(index=False):
        out.append({
            "eid": float(r.eid), "start_day": int(r.start_day),
            "end_day": int(r.end_day), "peak": r4(r.peak),
            "peak_day": int(r.peak_day),
            "rp_class": None if pd.isna(r.rp_class) else int(r.rp_class),
            "days": int(r.duration_days) if not pd.isna(r.duration_days) else None,
        })
    return {"ok": True, "gid": int(gid), "events": out}


def event_hydrograph(gid: int, eid: float) -> dict:
    """One event drawn: the observed series, and every run that forecast it."""
    if not C.INVENTORY.exists() or not C.OBSERVED.exists():
        return {"ok": False, "why": "the event run's tables are not on this host"}
    con = duckdb.connect()
    inv = con.execute(f"""
        select start_day, end_day, peak, peak_day, rp2, rp5, rp10, rp25,
               river_id
          from read_parquet('{C.INVENTORY}')
         where gid = {int(gid)} and eid = {float(eid)}""").df()
    if not len(inv):
        return {"ok": False, "why": "no such event at this gauge"}
    iv = inv.iloc[0]

    obs = con.execute(f"""
        select day, discharge from read_parquet('{C.OBSERVED}')
         where gid = {int(gid)} and eid = {float(eid)} order by day""").df()
    # A gap in the gauge's record is a HOLE, not a zero and not a bridge: the
    # series is sent on a dense day axis with null where nothing was reported,
    # so the page can break the line rather than draw through the gap.
    obs_lo = int(obs.day.min()) if len(obs) else int(iv.start_day)
    obs_hi = int(obs.day.max()) if len(obs) else int(iv.end_day)
    oq: list = [None] * (obs_hi - obs_lo + 1)
    for d, q in zip(obs.day, obs.discharge):
        oq[int(d) - obs_lo] = r4(q)

    runs = []
    if C.PLAN.exists() and C.EXTRACTS.exists():
        plan = con.execute(f"""
            select date, lead from read_parquet('{C.PLAN}')
             where gid = {int(gid)} and eid = {float(eid)}
             order by lead""").df()
        for r in plan.itertuples(index=False):
            got = _extract(str(r.date))
            if got is None:
                continue
            g, e, q = got
            sel = np.where((g == int(gid)) & (np.isclose(e, float(eid))))[0]
            if not sel.size:
                continue
            # (51, 120) -> (51, 15) by the median of each eight, the same
            # reduction the scorer uses.
            daily = np.nanmedian(
                q[sel[0]].reshape(C.N_MEMBERS, 15, 8), axis=2)
            if not np.isfinite(daily).any():
                continue
            # Seven percentiles per day is the whole ensemble as far as a chart
            # is concerned, and it is 105 numbers instead of 765.
            pct = np.nanpercentile(daily, [0, 10, 25, 50, 75, 90, 100], axis=0)
            init_day = int(iv.peak_day) - int(r.lead)
            runs.append({
                "lead": int(r.lead), "init": str(r.date), "init_day": init_day,
                "p": [[r4(float(v)) for v in col] for col in pct.T],
            })
    return {
        "ok": True, "gid": int(gid), "eid": float(eid),
        "start_day": int(iv.start_day), "end_day": int(iv.end_day),
        "peak": r4(iv.peak), "peak_day": int(iv.peak_day),
        "levels": {k: r4(iv[k]) for k in ("rp2", "rp5", "rp10", "rp25")},
        "model_levels": _model_levels(con, iv),
        "obs_day0": obs_lo, "obs": oq,
        "members": C.N_MEMBERS, "runs": runs,
    }


def _model_levels(con, iv) -> dict:
    """The reach's own return levels, for the same rungs as the gauge's.

    Returned separately rather than merged, because they are NOT interchangeable:
    the observation is banded on the gauge's ladder and the forecast on this one
    everywhere in the scorer, and the gap between the two is a real part of why
    the category scores read as they do.

    The gap is wide and it is NOT one-directional, which is the reason to draw
    both rather than quote a correction factor. Over the 13,955 gauges carrying
    both ladders the median model RP2 is 0.74 of the gauge's -- so the gauge's
    bar is the higher one about 1.35x as often as not -- but the tenth
    percentile of that ratio is 0.28 and the ninetieth is 2.66, and on 5,056
    gauges, over a third, the MODEL's bar is the higher. A flood can clear one
    and not the other in either direction.
    """
    rid = getattr(iv, "river_id", None)
    if rid is None or not SIM_RP.exists():
        return {}
    try:
        got = con.execute(
            f"select sim_rp2, sim_rp5, sim_rp10, sim_rp25 "
            f"from read_parquet('{SIM_RP}') where river_id = ? limit 1",
            [int(rid)]).fetchone()
    except Exception:
        return {}
    if not got:
        return {}
    out = {}
    for k, v in zip(("rp2", "rp5", "rp10", "rp25"), got):
        if v is not None and np.isfinite(v):
            out[k] = r4(float(v))
    return out


def gauge_detail(gid: int) -> dict:
    """Everything about one gauge, including the strings the payload leaves out."""
    con = duckdb.connect()
    df = con.execute(f"select * from read_parquet('{table_path()}') where gid = ?",
                     [gid]).df()
    if df.empty:
        return {}
    row = df.iloc[0].to_dict()
    out = {}
    for k, v in row.items():
        if hasattr(v, "tolist"):
            v = v.tolist()
        if isinstance(v, list):
            out[k] = [r4(x) for x in v]
        elif v is None or (isinstance(v, float) and v != v):
            out[k] = None
        elif isinstance(v, float):
            out[k] = r4(v)
        elif isinstance(v, (int, bool, str)):
            out[k] = v
        else:
            # first_day/last_day are DATE in the parquet but arrive as
            # timestamps; "1945-11-30 00:00:00" in a record range reads as a
            # precision the gauge does not have.
            s = str(v)
            out[k] = s[:10] if s.endswith(" 00:00:00") else s

    # The retrospective's own skill at this gauge, including the per-month
    # breakdown the opening payload deliberately leaves out. `h_*` names match
    # the map layers; `*_m` are twelve values, January first, with None where
    # that month had too few paired days to score.
    hist = load_hist()
    hrow = hist.get(int(gid))
    if hrow:
        out["hist"] = dict(_hist_meta)
        for name, src_col in HIST_COLS.items():
            if src_col not in _hist_cols:
                continue
            v = hrow.get(src_col)
            out[name] = (None if v is None or v != v
                         else (int(v) if name == "h_n" else r4(v)))
        for name, src_col in HIST_MONTHLY.items():
            # A monthly series is twelve columns and a run can have some of
            # them and not others; the panel wants all twelve or none, so the
            # chart is offered only when the whole year arrived.
            if any(f"{src_col}_m{m:02d}" not in _hist_cols
                   for m in range(1, 13)):
                continue
            out[name] = [
                (lambda v: None if v is None or v != v else r4(v))(
                    hrow.get(f"{src_col}_m{m:02d}"))
                for m in range(1, 13)]
        for k in HIST_VERDICTS:
            v = hrow.get(k)
            if v is None or (isinstance(v, float) and v != v):
                out[k] = None
            elif isinstance(v, float):
                out[k] = r4(v)
            else:
                out[k] = v if isinstance(v, (int, bool, str)) else str(v)

    # The full rank histogram for this gauge, summed over every lead. It is not
    # in gauge_map.parquet because 52 counts per gauge x 94,409 gauges would
    # dwarf the opening payload, and the shape is only ever wanted one gauge at
    # a time.
    if SCORES_GRID.exists():
        try:
            rows = con.execute(
                f"select rank_counts from read_parquet('{SCORES_GRID}') "
                "where gid = ? and rank_counts is not null", [gid]).fetchall()
        except Exception:
            rows = []
        total: list[int] = []
        for (counts,) in rows:
            if counts is None:
                continue
            if not total:
                total = [0] * len(counts)
            for i, c in enumerate(counts):
                total[i] += int(c)
        if total and sum(total):
            out["grid_rank_counts"] = total

    # CRPSS against the retrospective is joined at serve time in build_payload
    # rather than living in gauge_map.parquet, so this endpoint has to repeat
    # the join. Without it the detail row beside the map layer reads "--" on
    # every gauge while the dot the user just clicked is coloured, which looks
    # like the gauge is missing data rather than like two code paths
    # disagreeing. Same expression as build_payload, restricted to one gid.
    if CRPSS_RETRO.exists():
        try:
            got = con.execute(
                "select sum(sum_crps_on_retro), sum(sum_ae_retro) "
                f"from read_parquet('{CRPSS_RETRO}') where gid = ?", [gid]
            ).fetchone()
        except Exception:
            got = None
        if got and got[0] is not None and got[1] is not None:
            num, den = float(got[0]), float(got[1])
            if np.isfinite(num) and np.isfinite(den) and den > 0:
                out["grid_crpss_retro"] = r4(1.0 - num / den)

    # The lead slices of the two every-day scores, served here rather than
    # carried in the opening payload: two arrays of 15 for 22,287 gauges is
    # several megabytes nobody has asked for until they click a gauge.
    #
    # An earlier comment on the page claimed stage 5e keeps one pooled
    # numerator and denominator per gauge and so could not supply a lead
    # curve. That was wrong -- crpss_retro.parquet is keyed (gid, lead), as is
    # stage 5k's table -- and the curves below are the correction.
    def _by_lead(sql, params):
        try:
            d = con.execute(sql, params).df()
        except Exception:
            return None
        if not len(d):
            return None
        span = [None] * 15
        for r in d.itertuples(index=False):
            li = int(r.lead)
            if 0 <= li < 15 and r.den and np.isfinite(r.den) and r.den > 0:
                span[li] = r4(1.0 - float(r.num) / float(r.den))
        return span if any(v is not None for v in span) else None

    if CRPSS_RETRO.exists():
        out["grid_crpss_retro_by_lead"] = _by_lead(
            "select lead, sum(sum_crps_on_retro) as num, "
            f"sum(sum_ae_retro) as den from read_parquet('{CRPSS_RETRO}') "
            "where gid = ? group by lead", [gid])
    if RETRO_CAT.exists() and SCORES_GRID.exists():
        out["grid_rpss_retro_by_lead"] = _by_lead(
            f"""select r.lead, sum(g.rps) as num,
                       sum(r.sum_rps_retro) as den
                  from read_parquet('{RETRO_CAT}') r
                  join read_parquet('{SCORES_GRID}') g
                    on g.gid = r.gid and g.lead = r.lead
                 where r.gid = ? and r.n_retro > 0 group by r.lead""", [gid])
        got = con.execute(
            f"""select sum(g.rps), sum(r.sum_rps_retro),
                       sum(g.bs_rp2), sum(r.sum_bs_retro)
                  from read_parquet('{RETRO_CAT}') r
                  join read_parquet('{SCORES_GRID}') g
                    on g.gid = r.gid and g.lead = r.lead
                 where r.gid = ? and r.n_retro > 0""", [gid]).fetchone()
        if got:
            if got[1] and float(got[1]) > 0:
                out["grid_rpss_retro"] = r4(1.0 - float(got[0]) / float(got[1]))
            if got[3] and float(got[3]) > 0:
                out["grid_bss_rp2_retro"] = r4(1.0 - float(got[2]) / float(got[3]))

    # Likewise the flood-window version, plus its lead slice -- the panel draws
    # that as a sparkline beside the climatology one, and the gap between the
    # two curves is the reach's standing model error.
    if CRPSS_RETRO_EV.exists():
        try:
            got = con.execute(
                "select sum(sum_crps), sum(sum_crps_mae), sum(sum_ae_retro) "
                f"from read_parquet('{CRPSS_RETRO_EV}') where gid = ?", [gid]
            ).fetchone()
        except Exception:
            got = None
        if got and got[2] is not None and float(got[2]) > 0:
            den = float(got[2])
            if got[0] is not None:
                out["crpss_retro"] = r4(1.0 - float(got[0]) / den)
            if got[1] is not None:
                out["crpss_retro_mean"] = r4(1.0 - float(got[1]) / den)
        try:
            rows = con.execute(
                "select lead, 1 - sum(sum_crps)/nullif(sum(sum_ae_retro),0) "
                f"from read_parquet('{CRPSS_RETRO_EV}') where gid = ? "
                "group by lead order by lead", [gid]).fetchall()
        except Exception:
            rows = []
        if rows:
            span = [None] * (int(max(r[0] for r in rows)) + 1)
            for L, v in rows:
                if v is not None and np.isfinite(v):
                    span[int(L)] = r4(v)
            out["crpss_retro_by_lead"] = span

    # This gauge's own reliability bins, both threshold configurations, pooled
    # over leads and kept per lead. The pooled curve the overview draws cannot
    # answer "is this gauge calibrated"; bins summed across gauges with very
    # different base rates are dragged toward the global mean (see
    # s5j_resolution_split.py, which measures how far).
    if RELIABILITY_GAUGE.exists():
        try:
            rows = con.execute(
                "select cfg, level, lead, bin, n, events, sum_p "
                f"from read_parquet('{RELIABILITY_GAUGE}') where gid = ? "
                "order by cfg, level, lead, bin", [gid]).fetchall()
        except Exception:
            rows = []
        if rows:
            nb = max(int(r[3]) for r in rows) + 1
            rg: dict = {}
            for cfg, lv, ld, b, n_, e, sp in rows:
                per = rg.setdefault(str(cfg), {}).setdefault(str(int(lv)), {})
                for key in (str(int(ld)), "all"):
                    tgt = per.setdefault(
                        key, [[0.0, 0.0, 0.0] for _ in range(nb)])
                    tgt[int(b)][0] += float(n_)
                    tgt[int(b)][1] += float(e)
                    tgt[int(b)][2] += float(sp)
            for cfgd in rg.values():
                for lvd in cfgd.values():
                    for key, arr in lvd.items():
                        lvd[key] = [[r4(x) for x in row] for row in arr]
            out["rel_gauge"] = rg
    return out


class Handler(SimpleHTTPRequestHandler):
    def log_message(self, fmt, *args):
        if "/api/" in (self.path or ""):
            super().log_message(fmt, *args)

    def _send(self, body: bytes, ctype: str, gzipped: bool = False):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        if gzipped:
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urlparse(self.path or "/")
        if u.path in ("/", "/index.html"):
            if not PAGE.exists():
                self._send(b"gauge_map.html missing", "text/plain; charset=utf-8")
                return
            self._send(PAGE.read_bytes(), "text/html; charset=utf-8")
            return
        if u.path == "/api/gauges":
            global _payload
            if _payload is None:
                _payload = build_payload()
            self._send(_payload, "application/json", gzipped=True)
            return
        if u.path == "/api/overview":
            body = json.dumps(overview(), allow_nan=False).encode()
            self._send(body, "application/json")
            return
        if u.path == "/api/peakbox":
            q = parse_qs(u.query)
            try:
                gid = int(q.get("gid", [""])[0])
            except ValueError:
                self.send_error(400, "gid must be an integer")
                return
            body = json.dumps(gauge_peakbox(gid), allow_nan=False).encode()
            self._send(body, "application/json")
            return
        if u.path == "/api/boxes":
            q = parse_qs(u.query)
            try:
                gid = int(q.get("gid", [""])[0])
            except ValueError:
                self.send_error(400, "gid must be an integer")
                return
            body = json.dumps(gauge_boxes(gid), allow_nan=False).encode()
            self._send(body, "application/json")
            return
        if u.path in ("/api/events", "/api/event"):
            q = parse_qs(u.query)
            try:
                gid = int(q.get("gid", [""])[0])
            except ValueError:
                self.send_error(400, "gid must be an integer")
                return
            if u.path == "/api/events":
                body = json.dumps(gauge_events(gid), allow_nan=False).encode()
            else:
                try:
                    eid = float(q.get("eid", [""])[0])
                except ValueError:
                    self.send_error(400, "eid must be a number")
                    return
                body = json.dumps(event_hydrograph(gid, eid),
                                  allow_nan=False).encode()
            self._send(body, "application/json")
            return
        if u.path == "/api/gauge":
            q = parse_qs(u.query)
            try:
                gid = int(q.get("gid", [""])[0])
            except ValueError:
                self.send_error(400, "gid must be an integer")
                return
            body = json.dumps(gauge_detail(gid), allow_nan=False).encode()
            self._send(body, "application/json")
            return
        self.send_error(404)


def main() -> None:
    port = int(os.environ.get("GAUGE_MAP_PORT", "8766"))
    table_path()
    print(f"reading {C.OUT}")
    global _payload
    _payload = build_payload()
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"\nserving http://localhost:{port}   (ctrl-c to stop)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")


if __name__ == "__main__":
    main()
