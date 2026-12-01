"""Stage 7 -- the retrospective simulation over the same windows as the forecasts.

WHY THIS STAGE EXISTS. Every number in stages 5 and 6 scores the forecast
against a gauge, so a miss there could come from either of two places:

  the MODEL      routing, parameters, the river network, the reach the gauge was
                 assigned to -- error that is present even with perfect rainfall;
  the FORECAST   the NWP forcing and the initial state -- error that only a
                 forecast has.

The retrospective is the same model driven by reanalysis rainfall, so scoring it
against the same gauge on the same days splits the two. What the retrospective
also gets wrong is the model's; what only the forecast gets wrong is forecasting.

`daily.zarr` is the right store: `Q` is a daily MEAN, on the same daily grid as
the gauge record, so no resampling choice enters the comparison.

A caveat this docstring got wrong until 2026-11-30: stage 5 collapses the
forecast with the daily MEDIAN of its eight 3-hourly steps, not the mean, so the
retrospective and the forecast do NOT share an aggregator. Measured on 2.1 M
day-cells drawn from seven extract files: mean/median has a median of 1.0022
overall, but in the top 1% of flows -- the only place a flood metric looks -- it
is 0.99978, with p90 1.0044. At flood flows the within-day shape is flat enough
that the two agree to about 0.02%, so the blame split is not an artefact of the
aggregator. Away from flood flows the ratio is wild (p99 = 5.4) because the
median of a near-zero day is near zero; nothing here reads those.

COST. Q is chunked [31047, 50] -- a whole 85-year time series for 50 rivers --
so a reach costs two chunks and brings 1940-2026 with it whether or not this
stage wants that much. Measured: 4.08 MB + 0.09 MB per chunk, 7,815 chunks for
the full Tier A reach set, ~33 GB and a few minutes. That is 3% of what stage 4
spends, which is why the whole record is kept rather than just the event windows:
the unconditional bias is then free to compute later.

Resume is per river chunk. The .npy is a memmap that persists, and a chunk is
recorded only after its columns are written, so re-running skips finished work.
"""

from __future__ import annotations

import argparse
import json
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
from numcodecs import Blosc

import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))

import config as C

BASE = "https://geoglows-v2.s3-us-west-2.amazonaws.com/retrospective/daily.zarr"
VARIABLE = "Q"
CODEC = Blosc()

# seconds since 1940-01-01 -> days since 1970-01-01, the integer day this
# package uses everywhere else.
DAYS_1940_TO_1970 = 10957

DAILY = C.OUT / "retro_daily.npy"          # [reach, time] float32, the full record
REACHES = C.OUT / "retro_reaches.parquet"  # river_id -> row in DAILY
TIME = C.OUT / "retro_time.npy"            # day number of each column
DONE = C.OUT / "retro_done.txt"            # completed river chunks
ALIGNED = C.OUT / "retrospective.parquet"  # (gid, eid, day, discharge), observed-aligned


def _get(url: str) -> bytes:
    last = None
    for attempt in range(C.HTTP_RETRIES):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "gauge-eval/1.0"})
            with urllib.request.urlopen(req, timeout=C.HTTP_TIMEOUT) as r:
                return r.read()
        except Exception as e:  # noqa: BLE001 -- retried, then re-raised
            last = e
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"{url}: {last}")


def metadata() -> dict:
    return json.loads(_get(f"{BASE}/.zmetadata"))["metadata"]


def load_done() -> set[int]:
    if not DONE.exists():
        return set()
    return {int(x) for x in DONE.read_text().split()}


def targets() -> tuple[np.ndarray, np.ndarray]:
    """The reaches this evaluation needs, with their index in the store."""
    inv = pq.read_table(C.INVENTORY, columns=["river_id"]).column("river_id").to_numpy()
    idx_tbl = pq.read_table(C.INDEX_MAP).to_pydict()
    lookup = {r: i for r, i in zip(idx_tbl["river_id"], idx_tbl["idx"]) if i >= 0}
    rid = np.array(sorted({int(r) for r in np.unique(inv) if int(r) in lookup}), dtype="int64")
    idx = np.array([lookup[int(r)] for r in rid], dtype="int64")
    order = np.argsort(idx)          # chunk-sequential, so the store is read in order
    return rid[order], idx[order]


def verify_order(meta: dict, rid: np.ndarray, idx: np.ndarray, n: int = 5) -> None:
    """The store must be in the same river order as the forecast index.

    s2b asserts this for the return-period store; it is asserted again here
    rather than assumed, because a silent order mismatch would score every reach
    against a different river and look like a model result.
    """
    za = meta["river_id/.zarray"]
    per = za["chunks"][0]
    cache: dict[int, np.ndarray] = {}
    probes = np.linspace(0, len(idx) - 1, min(n, len(idx))).astype(int)
    for p in probes:
        c = int(idx[p]) // per
        if c not in cache:
            cache[c] = np.frombuffer(CODEC.decode(_get(f"{BASE}/river_id/{c}")), dtype=za["dtype"])
        got = int(cache[c][int(idx[p]) % per])
        if got != int(rid[p]):
            raise SystemExit(
                f"daily.zarr river order differs from the forecast index: "
                f"index {idx[p]} holds {got}, expected {rid[p]}"
            )
    print(f"index round-trip ok on {len(probes)} probes "
          f"(e.g. reach {rid[probes[0]]} at index {idx[probes[0]]})")


def fetch(reset: bool = False) -> None:
    C.ensure_out()
    meta = metadata()
    za = meta[f"{VARIABLE}/.zarray"]
    n_time, n_riv = za["shape"]
    t_chunk, r_chunk = za["chunks"]
    n_tc = -(-n_time // t_chunk)

    rid, idx = targets()
    print(f"{len(rid):,} reaches; {VARIABLE} is {n_time:,} days x {n_riv:,} rivers, "
          f"chunks [{t_chunk:,}, {r_chunk}]")
    verify_order(meta, rid, idx)

    # Day number of every column, from the store's own time axis.
    tz = meta["time/.zarray"]
    secs = np.concatenate([
        np.frombuffer(CODEC.decode(_get(f"{BASE}/time/{c}")), dtype=tz["dtype"])
        for c in range(-(-n_time // tz["chunks"][0]))
    ])[:n_time]
    days = np.rint(secs / 86400.0).astype("int64") - DAYS_1940_TO_1970
    np.save(TIME, days)
    print(f"time axis {days[0]} -> {days[-1]} "
          f"(day numbers; {(days[-1] - days[0] + 1) == n_time and 'contiguous' or 'HAS GAPS'})")

    if reset:
        DAILY.unlink(missing_ok=True)
        DONE.unlink(missing_ok=True)
        print("--reset: cleared the record and the checkpoint")

    mode = "r+" if DAILY.exists() else "w+"
    store = np.lib.format.open_memmap(
        DAILY, mode=mode, dtype="float32", shape=(len(rid), n_time))
    if mode == "w+":
        store[:] = np.nan
    pq.write_table(pa.table({"river_id": rid, "row": np.arange(len(rid), dtype="int64")}),
                   REACHES)

    # row(s) of the store that each river chunk feeds
    by_chunk: dict[int, list[int]] = {}
    for row, i in enumerate(idx):
        by_chunk.setdefault(int(i) // r_chunk, []).append(row)
    done = load_done()
    todo = sorted(c for c in by_chunk if c not in done)
    print(f"{len(by_chunk):,} river chunks needed, {len(done):,} already done, "
          f"{len(todo):,} to fetch")
    if not todo:
        return

    def one(c: int):
        cols = np.empty((len(by_chunk[c]), n_time), dtype="float32")
        nb = 0
        for tc in range(n_tc):
            raw = _get(f"{BASE}/{VARIABLE}/{tc}.{c}")
            nb += len(raw)
            block = np.frombuffer(CODEC.decode(raw), dtype=za["dtype"]).reshape(t_chunk, r_chunk)
            lo = tc * t_chunk
            hi = min(lo + t_chunk, n_time)
            local = [int(idx[row]) - c * r_chunk for row in by_chunk[c]]
            cols[:, lo:hi] = block[: hi - lo, local].T
        return c, nb, cols

    t0 = time.time()
    nbytes = 0
    with DONE.open("a") as ck, ThreadPoolExecutor(max_workers=C.WORKERS) as ex:
        for n, (c, nb, cols) in enumerate(ex.map(one, todo), 1):
            store[by_chunk[c], :] = cols
            nbytes += nb
            ck.write(f"{c}\n")
            if n % 250 == 0 or n == len(todo):
                el = time.time() - t0
                ck.flush()
                store.flush()
                print(f"  {n:,}/{len(todo):,} chunks  {nbytes/1e9:.1f} GB  "
                      f"{nbytes/1e6/el:.0f} MB/s  {el/60:.1f} min elapsed", flush=True)
    store.flush()
    print(f"wrote {DAILY} ({store.nbytes/1e9:.2f} GB) and {REACHES}")


def align() -> None:
    """Emit the retrospective on exactly the (gid, eid, day) rows of observed.parquet.

    Same rows, not merely the same date range: the forecast metrics intersect
    forecast days with observed days, so handing the scorer a series on a
    different grid would compare two different samples and call the difference
    a model result.
    """
    days = np.load(TIME)
    store = np.load(DAILY, mmap_mode="r")
    reach = pq.read_table(REACHES).to_pydict()
    row_of = {int(r): int(w) for r, w in zip(reach["river_id"], reach["row"])}

    inv = pq.read_table(C.INVENTORY, columns=["gid", "eid", "river_id"]).to_pydict()
    river_of = {(int(g), int(e)): int(r)
                for g, e, r in zip(inv["gid"], inv["eid"], inv["river_id"])}

    obs = pq.read_table(C.OBSERVED, columns=["gid", "eid", "day"]).to_pydict()
    gid = np.asarray(obs["gid"], dtype="int64")
    eid = np.asarray(obs["eid"], dtype="int64")
    day = np.asarray(obs["day"], dtype="int64")

    # day number -> column. The axis is contiguous, so this is arithmetic, but
    # searchsorted keeps it honest if a future store has gaps.
    col = np.searchsorted(days, day)
    inside = (col < len(days))
    col[~inside] = 0
    inside &= days[col] == day

    rows = np.full(len(gid), -1, dtype="int64")
    for i, key in enumerate(zip(gid.tolist(), eid.tolist())):
        r = river_of.get(key)
        if r is not None:
            rows[i] = row_of.get(r, -1)

    out = np.full(len(gid), np.nan, dtype="float32")
    ok = inside & (rows >= 0)
    # Gather one reach at a time: the memmap is [reach, time], so touching a
    # reach once beats touching it per row. Grouped by run boundaries rather
    # than by `rows[sel] == r` in a loop -- that is a full-length comparison per
    # reach, 13k x 1M, and turns seconds into many minutes.
    sel = np.flatnonzero(ok)[np.argsort(rows[ok], kind="stable")]
    rs = rows[sel]
    bounds = np.flatnonzero(np.r_[True, rs[1:] != rs[:-1], True])
    for i in range(len(bounds) - 1):
        a, b = bounds[i], bounds[i + 1]
        k = sel[a:b]
        out[k] = np.asarray(store[rs[a], col[k]])

    pq.write_table(pa.table({
        "gid": gid, "eid": eid, "day": day, "retro": out,
    }), ALIGNED)
    have = np.isfinite(out)
    print(f"aligned {len(out):,} observed rows; {have.sum():,} ({have.mean()*100:.1f}%) "
          f"have a retrospective value")
    print(f"  rows with no reach row: {(rows < 0).sum():,}; "
          f"outside the time axis: {(~inside).sum():,}")
    print(f"wrote {ALIGNED}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--reset", action="store_true", help="discard the record and refetch")
    ap.add_argument("--align-only", action="store_true",
                    help="skip the fetch, just rebuild retrospective.parquet")
    a = ap.parse_args()
    if not a.align_only:
        fetch(reset=a.reset)
    align()


if __name__ == "__main__":
    main()
