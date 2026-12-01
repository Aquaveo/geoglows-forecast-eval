"""Stage 5b driver -- bundle score.ts with rolldown, then run it on the bundles.

Kept as a thin wrapper so the whole pipeline is driven from one language even
though the scoring is Node. rolldown is already a dependency (vite 8 uses it)
and bundles src/lib in about 50 ms, which is what makes importing the app's
TypeScript directly practical: Node's own type stripping cannot resolve the
extensionless imports src/lib uses.
"""

from __future__ import annotations

import subprocess
import sys as _sys
from pathlib import Path as _Path

_sys.path.insert(0, str(_Path(__file__).resolve().parent))

import config as C

ENTRY = _Path(__file__).resolve().parent / "score.ts"
ROLLDOWN = C.ROOT / "node_modules" / ".bin" / "rolldown"


def main() -> None:
    C.ensure_out()
    bundle = C.OUT / "score.mjs"
    if not ROLLDOWN.exists():
        raise SystemExit(f"rolldown not found at {ROLLDOWN} -- run `npm install`")

    print("bundling score.ts ...")
    subprocess.run(
        [str(ROLLDOWN), str(ENTRY), "--format", "esm", "--file", str(bundle)],
        check=True, cwd=C.ROOT,
    )
    out = C.OUT / "scores.ndjson"
    print("scoring ...")
    subprocess.run(
        ["node", str(bundle), str(C.OUT / "bundles"), str(out)],
        check=True, cwd=C.ROOT,
    )
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
