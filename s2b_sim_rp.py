"""Stage 2b -- the MODEL's own return periods for every event reach.

floodCheck scores against simulated return periods, not observed ones, and that
is deliberate: a reach the model runs systematically low still crosses its OWN
5-year level, where an observed threshold would report it as having missed every
flood it actually called correctly. See the docblock in src/lib/floodCheck.ts.

So this evaluation needs both:
  observed RPs  fitted here from the gauge record (stage 1) -- used by the
                contingency/CSI metrics, which judge against what happened.
  simulated RPs fetched here from the retrospective -- used by floodCheck,
                which judges whether the model raised its own alarm.

`gumbel_daily` is the right variable: observations are daily and forecasts are
aggregated to daily, so the thresholds must be daily too.

NOTE ON LICENSING: the retrospective return-period store is CC-BY-NC-SA 4.0.
That is a non-commercial licence. The app already depends on it, so this is not
new exposure, but it needs a decision before any of this is published.
"""

from __future__ import annotations

import json
import urllib.request

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
from numcodecs import Blosc

import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))

import config as C

BASE = "https://geoglows-v2.s3-us-west-2.amazonaws.com/retrospective/return-periods.zarr"
VARIABLE = "gumbel_daily"
CODEC = Blosc()


def _get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "gauge-eval/1.0"})
    with urllib.request.urlopen(req, timeout=C.HTTP_TIMEOUT) as r:
        return r.read()


def main() -> None:
    C.ensure_out()
    meta = json.loads(_get(f"{BASE}/.zmetadata"))["metadata"]
    za = meta[f"{VARIABLE}/.zarray"]
    n_rp, n_riv = za["shape"]
    rp_chunk, riv_chunk = za["chunks"]

    rps = np.frombuffer(
        CODEC.decode(_get(f"{BASE}/return_period/0")),
        dtype=meta["return_period/.zarray"]["dtype"],
    ).tolist()
    print(f"{VARIABLE}: {n_rp} return periods {rps} x {n_riv:,} rivers")

    idx_tbl = pq.read_table(C.INDEX_MAP).to_pylist()
    live = [(r["river_id"], r["idx"]) for r in idx_tbl if r["idx"] >= 0]
    idx = np.array([i for _, i in live], dtype="int64")
    rid = np.array([r for r, _ in live], dtype="int64")

    # The retrospective store is indexed by the same river order as the forecast
    # store, so the forecast index is reusable. Verified below against river_id.
    need = np.unique(idx // riv_chunk)
    print(f"need {len(need)} of {-(-n_riv // riv_chunk)} chunks for "
          f"{len(idx):,} reaches")

    values = np.full((len(idx), n_rp), np.nan)
    nbytes = 0
    for c in need:
        raw = _get(f"{BASE}/{VARIABLE}/0.{c}")
        nbytes += len(raw)
        block = np.frombuffer(CODEC.decode(raw), dtype=za["dtype"])
        width = min(riv_chunk, n_riv - c * riv_chunk)
        block = block.reshape(n_rp, riv_chunk)[:, :width]
        sel = (idx // riv_chunk) == c
        values[sel] = block[:, idx[sel] - c * riv_chunk].T

    # Round-trip: the retrospective's own river_id must match ours at that index.
    rid_meta = meta["river_id/.zarray"]
    per = rid_meta["chunks"][0]
    probe = int(idx[0])
    chunk_ids = np.frombuffer(
        CODEC.decode(_get(f"{BASE}/river_id/{probe // per}")), dtype=rid_meta["dtype"]
    )
    assert int(chunk_ids[probe % per]) == int(rid[0]), (
        "retrospective river order differs from the forecast store"
    )
    print(f"index round-trip ok (reach {rid[0]} at index {probe})")

    cols = {"river_id": rid}
    for j, rp in enumerate(rps):
        cols[f"sim_rp{int(rp)}"] = values[:, j]
    pq.write_table(pa.table(cols), C.OUT / "sim_return_periods.parquet")
    finite = np.isfinite(values).all(axis=1).sum()
    print(f"fetched {nbytes/1e6:,.0f} MB; {finite:,} of {len(rid):,} reaches "
          "have a complete set")
    print(f"wrote {C.OUT / 'sim_return_periods.parquet'}")


if __name__ == "__main__":
    main()
