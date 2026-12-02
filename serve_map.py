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
]
GRID_ARRAYS = ["grid_crps_by_lead", "grid_crpss_by_lead", "grid_rpss_by_lead"]

SCORE_COLS = [
    "fc_kge", "fc_r", "fc_beta", "fc_gamma", "fc_nse",
    "retro_kge", "retro_r", "retro_beta", "retro_gamma", "retro_nse",
    "d_kge", "d_r", "d_beta", "d_gamma", "d_nse",
    "peak_timing_h", "crossing_h", "share_fcst_crossed", "share_obs_crossed",
    "csi", "pod", "far", "median_event_rp", "median_duration_days",
]
ARRAY_COLS_LEAD = ["crps_by_lead", "crpss_by_lead", "rps_by_lead",
                   "rpss_by_lead", "n_by_lead"]
ARRAY_COLS_LEVEL = ["events_by_level", "any_crossed_by_level",
                    "peak_share_by_level", "warn_lead_by_level",
                    "member_share_by_level"]
# Enum-coded: the page gets integer codes plus one list of the distinct values.
ENUM_COLS = ["measures", "shareable", "river_status", "grade", "country",
             "provider", "fc_tier"]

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

    # The forecast half, for the gauges that have one.
    pos = {int(g): i for i, g in enumerate(df.gid)}
    have = set(con.execute(f"describe select * from read_parquet('{src}')")
               .df().column_name)
    gcols = [c for c in GRID_COLS if c in have]
    garrs = [c for c in GRID_ARRAYS if c in have]
    sdf = con.execute(
        f"select gid, {', '.join(SCORE_COLS + ARRAY_COLS_LEAD + ARRAY_COLS_LEVEL + gcols + garrs)} "
        f"from read_parquet('{src}') where n_runs is not null order by gid"
    ).df()
    scored = [pos[int(g)] for g in sdf.gid]
    sc: dict[str, list] = {}
    for c in SCORE_COLS + gcols:
        sc[c] = col(sdf, c)
    for c in ARRAY_COLS_LEAD + ARRAY_COLS_LEVEL + garrs:
        sc[c] = [aslist(row) for row in sdf[c].tolist()]

    payload = {
        "n": n,
        "meta": _meta,
        "cols": cols,
        "enums": enums,
        "scored": scored,
        "score": sc,
        "basemap": build_basemap(),
    }
    raw = json.dumps(payload, allow_nan=False).encode()
    gz = gzip.compress(raw, 6)
    print(f"payload: {n:,} gauges, {len(scored):,} scored  "
          f"({len(raw)/1e6:.1f} MB raw, {len(gz)/1e6:.1f} MB gzipped)")
    return gz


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
    return {
        "lead": lead,
        "cases": [[r4(v) for v in row] for row in df.itertuples(index=False)],
    }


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
