# vendor/evax-lib

The metric code, copied verbatim from **geoglows-evax** (`src/lib`). 17 files,
2,943 lines. `.synced-from` holds the commit it was taken at.

## Why a copy

`score.ts` exists so that a batch run and the single-event app compute a metric
the *same way* — "nothing here reimplements a metric" is the rule it is built
on. When this pipeline lived inside geoglows-evax it imported `../../src/lib`
directly and the rule held for free.

It no longer lives there, so the rule now needs maintenance instead. The
alternatives were considered and rejected:

| | why not |
|---|---|
| npm package | correct long-term, but five of the modules exist only on an unmerged branch of the app, so there is nothing to publish yet |
| git submodule | pulls the whole app repo in to use 2,943 lines of it, and submodules are a standing tax on every clone |
| sibling checkout | no copy, but then this repository does not stand alone — clone it and nothing runs |

A copy plus a drift check is the honest version: it is still a copy and not a
reimplementation, and `sync.sh` makes the difference visible rather than
letting it rot silently. **The app is the source of truth. Never edit a file
under `evax-lib/` here — fix it in geoglows-evax and re-sync.**

## Checking and re-syncing

```bash
./vendor/sync.sh --check /path/to/geoglows-evax   # report drift, change nothing
./vendor/sync.sh /path/to/geoglows-evax           # re-copy and stamp
```

`--check` exits non-zero when a file differs, so it can gate CI. If it reports
drift, read the diff before syncing: a metric changing is a result changing,
and every number already in `docs/04-gauge-derived-results.md` was computed
with the copy recorded in `.synced-from`.
