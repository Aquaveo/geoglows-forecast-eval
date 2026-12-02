"""One entry point for the gauge-derived evaluation. See README.md.

    python run.py <stage> [options]

Stages run in order: discover, inventory, index, sim-rp, plan, extract,
assemble, score, rollup. `retro` is optional and independent: it needs only
stages 1-2 and the observed record. Each writes files the next one reads, so a stage can be
re-run on its own without redoing the ones before it.

`gauge-map` and `serve-map` are the map, and they sit outside that chain:
gauge-map reads whatever scores exist and falls back to the gauge layers alone,
so it runs before any forecast has been scored as well as after.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import config as C

STAGES = {
    "discover": "report the forecast archive window",
    "inventory": "stage 1 - fit Gumbel, find flood events",
    "index": "stage 2 - river_id -> forecast index",
    "sim-rp": "stage 2b - the model's own return periods",
    "plan": "stage 3 - which (chunk, date) pairs to fetch",
    "plan-all": "stage 3b - EVERY eligible gauge, every grid date",
    "grid-inputs": "stage 4b - observations and climatology for a grid run",
    "score-grid": "stage 5c - stream the grid extracts into accumulators",
    "extract": "stage 4 - fetch and extract (the expensive one)",
    "climatology": "stage 4b - seasonal reference record for RPSS/CRPSS",
    "assemble": "stage 5a - bundle events for the scorer",
    "score": "stage 5b - run src/lib via Node",
    "rollup": "stage 6 - aggregate into readable tables",
    "retro": "stage 7 - retrospective series, to split model from forecast",
    "report": "stage 8 - read a finished run back in plain language",
    "gauge-map": "stage 9 - one row per gauge, for the map",
    "serve-map": "serve that map at http://localhost:8766",
}


def main() -> None:
    if len(sys.argv) < 2 or sys.argv[1] in ("-h", "--help"):
        print(__doc__)
        print("stages:")
        for k, v in STAGES.items():
            print(f"  {k:<10} {v}")
        return

    stage = sys.argv[1]
    sys.argv = [sys.argv[0]] + sys.argv[2:]

    if stage == "discover":
        import forecast as F

        C.ensure_out()
        a = F.discover_archive()
        (C.OUT / "archive.json").write_text(json.dumps(a))
        print(f"{a['n_runs']:,} runs, {a['start']} -> {a['end']}")
        if a["gaps"]:
            print(f"  {len(a['gaps'])} missing day(s): {a['gaps'][:10]}"
                  f"{' ...' if len(a['gaps']) > 10 else ''}")
        else:
            print("  no gaps")
        print(f"wrote {C.OUT / 'archive.json'}")
        return

    if stage == "serve-map":
        import serve_map
        serve_map.main()
        return

    if stage == "climatology":
        C.ensure_out()
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import s4_extract
        s4_extract.write_climatology()
        return

    mod = {
        "inventory": "s1_inventory", "index": "s2_index", "sim-rp": "s2b_sim_rp",
        "plan": "s3_plan", "plan-all": "s3b_plan_all",
        "grid-inputs": "s4b_grid_inputs", "score-grid": "s5c_score_grid", "extract": "s4_extract", "assemble": "s5_assemble",
        "score": "s5_score", "rollup": "s6_rollup", "retro": "s7_retro",
        "report": "s8_report", "gauge-map": "s9_gauge_map",
    }.get(stage)
    if mod is None:
        raise SystemExit(f"unknown stage {stage!r}; try --help")

    __import__(mod).main()


if __name__ == "__main__":
    main()
