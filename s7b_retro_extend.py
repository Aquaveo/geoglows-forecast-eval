"""Stage 7b -- the retrospective for the reaches stage 7 never fetched.

WHY A SECOND STORE RATHER THAN A BIGGER ONE. Stage 7's target set comes from
`inventory.parquet`, which is the EVENT run: 13,371 reaches, the ones that
carried a scored flood. The comprehensive every-day run scores 22,395 gauges
sitting on 23,402 reaches, so 9,844 of them have no retrospective at all. That
is what makes the model-percentile axis unavailable on 9,002 gauges and what
stops CRPS being scored against the model's own climatology.

`retro_daily.npy` cannot simply be regrown in place. It is a memmap whose rows
are POSITIONAL, and `retro_reaches.parquet` is the only thing that says which
river each row holds. Re-running stage 7 against a larger target set renumbers
every row, while `retro_done.txt` is keyed by river chunk and would skip the
chunks already fetched -- so the finished rows would keep their old contents
under their new river ids. Nothing would error; every reach would simply be
scored against a different river. So this stage never writes to stage 7's
files. It builds a second store of the same shape and the consumers read the
pair as one logical table through `retro_store.py`.

COST, measured before running rather than guessed. Q is chunked [31047, 50] --
85 years for 50 rivers -- so the unit of transfer is a chunk, not a reach, and
the 9,844 missing reaches are scattered over 6,829 of them. 3,908 of those
chunks are new; the other 2,921 were fetched by stage 7 for a different row in
the same group of 50 and have to be pulled again, because only the extracted
columns were kept. 55.6 GB over the wire for 1.25 GB on disk. At the sustained
74 MB/s in config that is about thirteen minutes. The imbalance is the chunk
layout, not waste that can be tuned away.

Resume is per river chunk, as in stage 7, and a chunk is recorded only after
its columns are written.
"""

from __future__ import annotations

import argparse
import json
import os
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path as _Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
from numcodecs import Blosc

import sys as _sys
_sys.path.insert(0, str(_Path(__file__).resolve().parent))

import config as C

BASE = "https://geoglows-v2.s3-us-west-2.amazonaws.com/retrospective/daily.zarr"
VARIABLE = "Q"
CODEC = Blosc()
DAYS_1940_TO_1970 = 10957

# Stage 7's store. Read to find out what is already held; never written.
# Same variable and same default as retro_store.py: the run directory.
RETRO = _Path(os.environ.get("GAUGE_EVAL_RETRO", C.OUT))

# The forecast store's river order, which is also the retrospective's. The
# assertion below is what makes that claim safe to rely on.
RIVID = _Path(os.environ.get("GAUGE_EVAL_RIVID", str(C.OUT / "rivid.npy")))

# Which reaches the every-day run needs, by way of its gauge-to-reach table.
MODEL_RP = _Path(os.environ.get(
    "GAUGE_EVAL_MODEL_RP", str(C.OUT / "gauges_grid_model.parquet")))

# Stage 7's measurement of this store, not the forecast store's CHUNK_MB.
RETRO_CHUNK_MB = 4.17

EXTRA = C.OUT / "retro_extra.npy"
EXTRA_REACHES = C.OUT / "retro_extra_reaches.parquet"
EXTRA_TIME = C.OUT / "retro_extra_time.npy"
EXTRA_DONE = C.OUT / "retro_extra_done.txt"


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
    if not EXTRA_DONE.exists():
        return set()
    return {int(x) for x in EXTRA_DONE.read_text().split()}


def targets() -> tuple[np.ndarray, np.ndarray]:
    """The reaches the every-day run needs and stage 7 does not already hold."""
    if not RIVID.exists():
        raise SystemExit(f"missing {RIVID} -- the store's river order")
    if not MODEL_RP.exists():
        raise SystemExit(f"missing {MODEL_RP} -- run `s4c_model_rp.py` first")
    rv = np.load(RIVID)
    pos = {int(r): i for i, r in enumerate(rv.tolist())}

    want = pq.read_table(MODEL_RP, columns=["river_id"]).column("river_id")
    want = {int(x) for x in want.to_pylist() if x is not None}

    have: set[int] = set()
    hp = RETRO / "retro_reaches.parquet"
    if hp.exists():
        have = {int(x) for x in
                pq.read_table(hp, columns=["river_id"]).column("river_id").to_pylist()}
    else:
        print(f"note: {hp} absent -- treating every reach as missing")

    miss = sorted(r for r in want - have if r in pos)
    skipped = len(want - have) - len(miss)
    rid = np.array(miss, dtype="int64")
    idx = np.array([pos[r] for r in miss], dtype="int64")
    order = np.argsort(idx)              # chunk-sequential, so the store reads in order
    print(f"{len(want):,} reaches wanted, {len(have):,} already held, "
          f"{len(miss):,} to fetch"
          + (f" ({skipped:,} are not in the store's river list)" if skipped else ""))
    return rid[order], idx[order]


def verify_order(meta: dict, rid: np.ndarray, idx: np.ndarray, n: int = 8) -> None:
    """The retrospective must be in the same river order as the forecast store.

    Asserted rather than assumed for the same reason stage 7 asserts it: a
    silent order mismatch would score every reach against a different river and
    would read as a model result rather than as a bug. The indices here come
    from the FORECAST store's rivid.npy, so this is the check that licenses
    using one order for both.
    """
    za = meta["river_id/.zarray"]
    per = za["chunks"][0]
    cache: dict[int, np.ndarray] = {}
    probes = np.linspace(0, len(idx) - 1, min(n, len(idx))).astype(int)
    for p in probes:
        c = int(idx[p]) // per
        if c not in cache:
            cache[c] = np.frombuffer(
                CODEC.decode(_get(f"{BASE}/river_id/{c}")), dtype=za["dtype"])
        got = int(cache[c][int(idx[p]) % per])
        if got != int(rid[p]):
            raise SystemExit(
                f"daily.zarr river order differs from rivid.npy: "
                f"index {idx[p]} holds {got}, expected {rid[p]}")
    print(f"index round-trip ok on {len(probes)} probes "
          f"(e.g. reach {rid[probes[0]]} at index {idx[probes[0]]})")


def fetch(reset: bool = False, plan_only: bool = False) -> None:
    C.ensure_out()
    meta = metadata()
    za = meta[f"{VARIABLE}/.zarray"]
    n_time, n_riv = za["shape"]
    t_chunk, r_chunk = za["chunks"]
    n_tc = -(-n_time // t_chunk)

    rid, idx = targets()
    if not len(rid):
        print("nothing to fetch")
        return
    print(f"{VARIABLE} is {n_time:,} days x {n_riv:,} rivers, "
          f"chunks [{t_chunk:,}, {r_chunk}]")
    verify_order(meta, rid, idx)

    # The two stores are read as one, so their time axes must be the same one.
    tz = meta["time/.zarray"]
    secs = np.concatenate([
        np.frombuffer(CODEC.decode(_get(f"{BASE}/time/{c}")), dtype=tz["dtype"])
        for c in range(-(-n_time // tz["chunks"][0]))
    ])[:n_time]
    days = np.rint(secs / 86400.0).astype("int64") - DAYS_1940_TO_1970
    # The two stores are read as one TABLE, not as one array: the retrospective
    # grows as days are added, so stage 7's store is shorter than this one --
    # 31,738 columns against 31,744 when this was written. That is fine as long
    # as the older one is a PREFIX of the newer, which makes a day number
    # resolve to a column in each store independently. It is not fine if the
    # histories disagree where they overlap, because then the same column index
    # would mean different dates in the two files.
    old_t = RETRO / "retro_time.npy"
    if old_t.exists():
        prev = np.load(old_t)
        n = min(prev.shape[0], days.shape[0])
        if not np.array_equal(prev[:n], days[:n]):
            raise SystemExit(
                f"{old_t} and the store disagree about which day each column "
                f"holds, inside the {n:,} columns they share. The two cannot be "
                f"read as one table.")
        if prev.shape[0] != days.shape[0]:
            print(f"note: stage 7's store ends at day {int(prev[-1])} and this "
                  f"one at {int(days[-1])} ({days.shape[0] - prev.shape[0]} "
                  f"days longer); each store is indexed by its own time axis")
    np.save(EXTRA_TIME, days)

    by_chunk: dict[int, list[int]] = {}
    for row, i in enumerate(idx):
        by_chunk.setdefault(int(i) // r_chunk, []).append(row)
    done = load_done() if not reset else set()
    todo = sorted(c for c in by_chunk if c not in done)
    # NOT config's CHUNK_MB: that is the forecast store's 15.05 MB and costing
    # this stage with it overstates the job four-fold. Stage 7 measured the
    # retrospective's own river chunk at 4.08 MB for the first time chunk plus
    # 0.09 for the 697-day tail -- 4.17 MB for the pair, which is why the Tier A
    # pass came to ~33 GB over 7,815 chunks.
    gb = len(todo) * RETRO_CHUNK_MB / 1024
    print(f"{len(by_chunk):,} river chunks needed, {len(done):,} already done, "
          f"{len(todo):,} to fetch")
    print(f"  ~{gb:,.1f} GB over the wire for "
          f"{len(rid) * n_time * 4 / 1e9:,.2f} GB on disk, "
          f"~{gb * 1024 / C.PLAN_RATE_MBPS / 60:,.0f} min at {C.PLAN_RATE_MBPS:.0f} MB/s")
    if plan_only:
        return

    if reset:
        EXTRA.unlink(missing_ok=True)
        EXTRA_DONE.unlink(missing_ok=True)
        print("--reset: cleared the record and the checkpoint")

    mode = "r+" if EXTRA.exists() else "w+"
    store = np.lib.format.open_memmap(
        EXTRA, mode=mode, dtype="float32", shape=(len(rid), n_time))
    if mode == "w+":
        store[:] = np.nan
    # Written before the fetch so a run killed half way still describes what it
    # holds; the rows it never reached are NaN, which every consumer drops.
    pq.write_table(pa.table({"river_id": rid,
                             "row": np.arange(len(rid), dtype="int64")}),
                   EXTRA_REACHES)
    if not todo:
        print("every chunk already done")
        return

    def one(c: int):
        cols = np.empty((len(by_chunk[c]), n_time), dtype="float32")
        nb = 0
        for tc in range(n_tc):
            raw = _get(f"{BASE}/{VARIABLE}/{tc}.{c}")
            nb += len(raw)
            block = np.frombuffer(CODEC.decode(raw),
                                  dtype=za["dtype"]).reshape(t_chunk, r_chunk)
            lo = tc * t_chunk
            hi = min(lo + t_chunk, n_time)
            local = [int(idx[row]) - c * r_chunk for row in by_chunk[c]]
            cols[:, lo:hi] = block[: hi - lo, local].T
        return c, nb, cols

    t0 = time.time()
    nbytes = 0
    with EXTRA_DONE.open("a") as ck, ThreadPoolExecutor(max_workers=C.WORKERS) as ex:
        for n, (c, nb, cols) in enumerate(ex.map(one, todo), 1):
            store[by_chunk[c], :] = cols
            nbytes += nb
            ck.write(f"{c}\n")
            if n % 250 == 0 or n == len(todo):
                ck.flush()
                el = time.time() - t0
                rate = nbytes / 1e6 / max(el, 1e-9)
                eta = el / n * (len(todo) - n) / 60
                print(f"  {n:,}/{len(todo):,} chunks  {nbytes/1e9:,.1f} GB  "
                      f"{rate:,.0f} MB/s  {el/60:,.1f} min  eta {eta:,.0f} min",
                      flush=True)
    store.flush()
    filled = int(np.isfinite(np.asarray(store[:, -1])).sum())
    print(f"wrote {EXTRA}\n"
          f"  {len(rid):,} reaches x {n_time:,} days, {filled:,} rows carry data, "
          f"{EXTRA.stat().st_size/1e9:,.2f} GB, {(time.time()-t0)/60:,.1f} min")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--reset", action="store_true",
                    help="discard the extra store and its checkpoint and start over")
    ap.add_argument("--plan", action="store_true",
                    help="print what it would cost and stop")
    args = ap.parse_args()
    fetch(reset=args.reset, plan_only=args.plan)


if __name__ == "__main__":
    main()
