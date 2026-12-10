"""Talking to the forecast archive: what runs exist, and reading one chunk.

This is the only module that knows the Zarr layout. Everything else works in
river ids, dates and extracted arrays.

The archive window is DISCOVERED from the bucket, not hardcoded, because
reforecasts are expected to extend it backwards. Run `discover` again after new
runs land and every later stage picks the new window up.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import urllib.request
import xml.etree.ElementTree as ET

import numpy as np
from numcodecs import Blosc

import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))

import config as C

_CODEC = Blosc()
_S3_NS = "{http://s3.amazonaws.com/doc/2006-03-01/}"
_RUN_RE = re.compile(r"^(\d{8})00\.zarr/?$")


def _get(url: str, timeout: int | None = None) -> bytes:
    """GET with retries. Transient 5xx and resets are normal over a 4-hour run."""
    last = None
    for attempt in range(C.HTTP_RETRIES):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "gauge-eval/1.0"})
            with urllib.request.urlopen(req, timeout=timeout or C.HTTP_TIMEOUT) as r:
                return r.read()
        except Exception as exc:  # noqa: BLE001 - any transport failure is retryable
            last = exc
            if attempt < C.HTTP_RETRIES - 1:
                import time

                time.sleep(2**attempt)
    raise RuntimeError(f"GET failed after {C.HTTP_RETRIES} tries: {url}") from last


# ------------------------------------------------------------------ archive


def discover_archive() -> dict:
    """List the bucket's `{YYYYMMDD}00.zarr/` prefixes and report the window.

    Returns a dict with `start`, `end`, `n_runs`, `dates` and any `gaps` --
    calendar days inside the window with no run. Gaps are reported, never
    silently skipped: a missing run changes which leads an event actually has.
    """
    dates: list[str] = []
    token = None
    while True:
        url = C.FORECAST_LIST_URL + (f"&continuation-token={token}" if token else "")
        root = ET.fromstring(_get(url, timeout=60).decode())
        for p in root.findall(f"{_S3_NS}CommonPrefixes/{_S3_NS}Prefix"):
            m = _RUN_RE.match((p.text or "").strip())
            if m:
                dates.append(m.group(1))
        nxt = root.find(f"{_S3_NS}NextContinuationToken")
        truncated = (root.findtext(f"{_S3_NS}IsTruncated") or "false") == "true"
        if not truncated or nxt is None or not nxt.text:
            break
        token = nxt.text

    dates.sort()
    if not dates:
        raise RuntimeError(f"no {{YYYYMMDD}}00.zarr prefixes found at {C.FORECAST_LIST_URL}")

    parsed = [dt.date(int(d[:4]), int(d[4:6]), int(d[6:8])) for d in dates]
    have = set(parsed)
    gaps = []
    d = parsed[0]
    while d <= parsed[-1]:
        if d not in have:
            gaps.append(d.isoformat())
        d += dt.timedelta(days=1)

    return {
        "base": C.FORECAST_BASE,
        "start": parsed[0].isoformat(),
        "end": parsed[-1].isoformat(),
        "n_runs": len(dates),
        "gaps": gaps,
        "dates": dates,
    }


def load_archive() -> dict:
    path = C.OUT / "archive.json"
    if not path.exists():
        raise SystemExit("archive window unknown -- run `discover` first")
    return json.loads(path.read_text())


def archive_bounds() -> tuple[dt.date, dt.date, set[dt.date]]:
    a = load_archive()
    start = dt.date.fromisoformat(a["start"])
    end = dt.date.fromisoformat(a["end"])
    have = {
        dt.date(int(d[:4]), int(d[4:6]), int(d[6:8]))
        for d in a["dates"]
    }
    return start, end, have


# -------------------------------------------------------------------- zarr


def run_url(date: dt.date) -> str:
    return f"{C.FORECAST_BASE}/{date:%Y%m%d}00.zarr"


def fetch_rivid() -> np.ndarray:
    """The river-id array, truncated to the declared shape.

    The 32 chunks hold 32 x 213,716 = 6,838,912 values but the declared shape is
    6,838,900 -- the final chunk is padded with 12 zeros. Truncating is not
    cosmetic: without it the map carries twelve spurious zero ids.

    `rivid` is byte-identical across dates (same ETag on runs two years apart),
    so this is fetched once and cached.
    """
    start, _, _ = archive_bounds()
    base = run_url(start)
    meta = json.loads(_get(f"{base}/.zmetadata", timeout=60))["metadata"]
    zarray = meta["rivid/.zarray"]
    n_chunks = -(-zarray["shape"][0] // zarray["chunks"][0])
    parts = [
        np.frombuffer(_CODEC.decode(_get(f"{base}/rivid/{i}")), dtype=zarray["dtype"])
        for i in range(n_chunks)
    ]
    rivid = np.concatenate(parts)[: zarray["shape"][0]]
    if len(np.unique(rivid)) != len(rivid):
        raise RuntimeError("rivid ids are not unique after truncation")
    return rivid


def fetch_chunk(date: dt.date, chunk: int) -> np.ndarray:
    """One Qout chunk: [52 members, 280 slots, 686 rivers], decoded.

    ~15 MB on the wire for the chunks this evaluation needs, 40 MB decoded.
    This is the unit of transfer -- a single river costs a whole chunk.
    """
    raw = _get(f"{run_url(date)}/Qout/0.0.{chunk}")
    arr = np.frombuffer(_CODEC.decode(raw), dtype="<f4")
    return arr.reshape(C.N_MEMBERS + 1, C.TIME_SLOTS, C.CHUNK_REACH), len(raw)


def extract(chunk_arr: np.ndarray, column: int) -> np.ndarray:
    """One river's ensemble out of a decoded chunk: [51 members, 120 steps].

    Drops the hi-res run and applies the ensemble slot mask. See
    config.ENS_SLOTS for why `[:120]` is wrong.
    """
    return chunk_arr[: C.N_MEMBERS, :, column][:, C.ENS_SLOTS]


def to_daily(series: np.ndarray, how: str = "mean") -> np.ndarray:
    """[51, 120] 3-hourly -> [51, 15] daily, aggregating DOWN to the gauge cadence.

    The observed record is daily and is never resampled up; see
    src/lib/ingest/grid.ts and the temporal-resolution note in plans/.
    """
    blocks = series.reshape(C.N_MEMBERS, C.N_STEPS // 8, 8)
    if how == "max":
        return np.nanmax(blocks, axis=2)
    if how == "median":
        return np.nanmedian(blocks, axis=2)
    return np.nanmean(blocks, axis=2)
