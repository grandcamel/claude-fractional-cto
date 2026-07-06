# File Contract — directories, fixed names, ID conventions

*Binding for every agent in every stage. Fixed paths make phases idempotent:
a re-run of any phase overwrites its own outputs cleanly and never renames.
All paths are relative to `{{ENGAGEMENT_ROOT}}` unless written absolute.*

## Directory map

```
{{ORCHESTRATION_DIR}}
  handoff package (read-only during runs, except RUN-LOG.md)
  HANDOFF.md  RUN-LOG.md  file-contract.md  schemas.md
  workflows/<stage scripts>.js

{{DIRECTORY_MAP}}
```

<!-- OVERLAY SLOT (DIRECTORY_MAP): one line per stage-output path — fixed
     directory + fixed filenames only (shard dirs, canonical registers,
     derived twins, calibration/evidence subdirs, stage-built tools with the
     phase that builds each). Client-specific layout lives in the private
     per-engagement overlay. -->

## ID conventions

- **IDs are minted ONCE and never renumbered.** A single designated agent
  (the reconciler/merger of the stage that creates an ID family) assigns
  them in a documented, deterministic order; later exclusions leave holes.
  Every downstream artifact FK-joins on these IDs — renumbering breaks every
  join silently.
- Parallel producers never mint canonical IDs: shard files use temporary
  per-shard placeholders (e.g. `TMP-<shard>-<nn>`); only the merger mints.

{{ID_CONVENTIONS}}

<!-- OVERLAY SLOT (ID_CONVENTIONS): the concrete ID grammars for this
     engagement (component IDs, row IDs, item registries), the fixed shard
     names, and which agent mints each family. Private per-engagement
     overlay. -->

## Canonical-format rule

- Tabular registers are **TSV-canonical**: the TSV is the artifact humans
  and validators diff (one line per row in `git diff`); any JSON twin is
  DERIVED from the TSV mechanically and never hand-edited. A disagreement
  between the two is a validator failure, resolved in favor of the TSV.

## Idempotency & re-run rules

- Fixed paths only; never timestamp or suffix filenames. Overwrite in place.
- `args.startAtPhase = N` (each workflow script documents its phase numbers)
  skips phases whose fixed-path outputs already exist on disk. Later phases
  always READ inputs from these fixed paths, never from in-memory hand-offs,
  so skipping is safe.
- Validators/tools must be deterministic (seeded RNG only, seed in code or
  fixture; two cold runs byte-identical).

## Commit conventions (the session commits, not workflow agents)

- Explicit paths only, **never `git add -A`** — the workspace contains
  client-repo clones and tool intermediates that must never enter the
  analysis-repo history.

{{COMMIT_PATHS}}

<!-- OVERLAY SLOT (COMMIT_PATHS): per-stage `git add <explicit paths>` lines
     and commit-message prefixes (one short prefix per stage). Private
     per-engagement overlay. -->

- One commit per stage completion, plus at most one per fix-round if a gate
  requests changes.
- Branch: `{{BRANCH}}` only. Never commit to the default branch.
