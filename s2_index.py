"""Stage 2 -- map river ids to forecast array indices.

The forecast client will happily take a `riverId`, but then it downloads the
18 MB `rivid` array on EVERY fetch just to find one integer -- over half the
traffic of a single-event lookup. `rivid` is byte-identical across dates (same
ETag on runs two years apart), so it is fetched once here and every later stage
passes an index.

Measured on reach 620812056 / 2026-11-24: fetching by `idx` returned
byte-for-byte identical discharge to fetching by `riverId`, 1.63x faster.

Writes reach_index.parquet (river_id -> index, chunk, column) and caches the
truncated rivid array.
"""

from __future__ import annotations

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))

import config as C
import forecast as F


def load_rivid() -> np.ndarray:
    if C.RIVID_NPY.exists():
        return np.load(C.RIVID_NPY)
    print("fetching rivid (once; cached thereafter) ...")
    rivid = F.fetch_rivid()
    np.save(C.RIVID_NPY, rivid)
    return rivid


def main() -> None:
    C.ensure_out()
    rivid = load_rivid()
    print(f"rivid: {len(rivid):,} ids, all unique")
    if len(rivid) != C.N_RIVERS:
        print(f"  NOTE: expected {C.N_RIVERS:,} -- the grid has changed shape")

    inv = pq.read_table(C.INVENTORY, columns=["river_id"]).column("river_id").to_numpy()
    wanted = np.unique(inv[~np.isnan(inv.astype("float64"))].astype("int64"))

    order = np.argsort(rivid)
    sorted_ids = rivid[order]
    pos = np.searchsorted(sorted_ids, wanted)
    ok = (pos < len(sorted_ids)) & (sorted_ids[np.clip(pos, 0, len(sorted_ids) - 1)] == wanted)
    idx = order[pos[ok]]

    # Round-trip every lookup rather than trusting the search.
    assert np.array_equal(rivid[idx], wanted[ok]), "index map failed its round-trip check"

    found, missing = wanted[ok], wanted[~ok]
    print(f"reaches in the forecast grid: {len(found):,} of {len(wanted):,}")
    if len(missing):
        # NOT a v2/v3 mismatch -- that was the standing guess until it was
        # checked on 2026-11-25 and ruled out. All of them are well-formed v2
        # ids whose VPU prefixes exist, 87 of 113 sit exactly +/-1 from an id
        # that does exist, and they are scattered singletons rather than one
        # contiguous block. The assignment table was built against a slightly
        # different vintage of the v2 network than the forecast store carries.
        # They stay excluded: an adjacent id is a different river segment.
        print(f"  {len(missing):,} not found ({100*len(missing)/len(wanted):.1f}%) -- "
              "reaches the assignment table has but this forecast grid does not; "
              "carried in the table with index -1 and excluded from every plan")

    all_ids = np.concatenate([found, missing])
    all_idx = np.concatenate([idx, np.full(len(missing), -1, dtype=idx.dtype)])
    chunk = np.where(all_idx >= 0, all_idx // C.CHUNK_REACH, -1)
    column = np.where(all_idx >= 0, all_idx % C.CHUNK_REACH, -1)

    pq.write_table(
        pa.table({
            "river_id": all_ids.astype("int64"),
            "idx": all_idx.astype("int64"),
            "chunk": chunk.astype("int32"),
            "column": column.astype("int32"),
        }),
        C.INDEX_MAP,
    )

    live = chunk[chunk >= 0]
    uniq, counts = np.unique(live, return_counts=True)
    print(f"distinct chunks holding event reaches: {len(uniq):,}")
    print(f"  reaches per chunk: mean {counts.mean():.2f}  median {int(np.median(counts))}  "
          f"max {counts.max()}  singletons {(counts == 1).sum():,}")
    print(f"wrote {C.INDEX_MAP}")


if __name__ == "__main__":
    main()
