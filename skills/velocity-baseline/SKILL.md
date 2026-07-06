---
name: velocity-baseline
description: Baseline engineering throughput from git history alone. Use when asked about feature velocity, durable delivery rate (DDR), churn waste, an engineering throughput baseline, how much AI-generated code survives, rework rate, or calibrating effort (durable LOC per week) from reference subsystems. Produces per-repo and portfolio DDR, an effort unit with XS-XL bands and a blind-priced holdout, and an offline HTML dashboard.
---

# velocity-baseline

Measures what a portfolio actually ships — not what it types. Two tiers:

- **Tier 1 (spine arithmetic):** weekly source vs generated insertions/deletions
  from `git log --numstat`, plus the Nagappan-Ball relative-churn family
  (M5 churn/net, M7 churned/deleted, churn intensity).
- **Tier 2 (blame at the blame ref):** every surviving source line is
  attributed to the week of the commit that last touched it. The ref comes
  from `[canonical].blame_ref` (default `HEAD` — the local analysis checkout;
  set `blame_ref = "origin/{default_branch}"` to pin survival to the fetched
  remote tip).
  **DDR = surviving source lines / written source lines**; churn-waste = 1 − DDR.
  Invariant enforced: durable ≤ written (the run fails loudly otherwise).

All scripts take `--config PATH` (engagement.toml; nearest one found walking
upward when omitted). Repos, canonical branch, date field, placeholder cutoff
and generated-file globs all come from the config — nothing is hardcoded.
Outputs default under `<engagement root>/<dirs.tools>/velocity/` (override
with `--out`). Everything is deterministic, stdlib-only.

## Run order

1. **Spine (optional):** run the git-forensics skill first if you want a
   shared commit-spine TSV; pass it with `--spine PATH` (columns: repo, week,
   ins, dels[, files]). Without it, `velocity_baseline.py` mines git directly
   — it never blocks on another skill's output.
2. `scripts/velocity_baseline.py all --config engagement.toml`
   → `tier1_weekly.json`, `numstat_<repo>.json`, `blame_<repo>.json`,
   `results.json` (+ `crossval.json` stub, or real crossval with `--labels`).
3. `scripts/calibrate_effort.py --config engagement.toml --references references.toml`
   → `calibration.json`, `reference-subsystems.md` (effort unit, XS-XL bands,
   holdout error, p90 widening decision). Start from
   `templates/references.toml.example`; the filled-in file is engagement
   content and stays in the private engagement repo.
4. `scripts/gen_velocity_dashboard.py --config engagement.toml`
   → `velocity_dashboard.html` (single offline file; Chart.js is reused from
   the git-forensics skill's vendored copy, override with `--chartjs PATH`).

## Honesty caveats (non-negotiable)

Any client-facing number produced by this skill MUST carry the mandatory
caveat block from `templates/methodology.md`:

- churn-waste is **gross** non-survival — an upper bound on true rework
  (refactor moves count as deaths; ~26% inflation in published research);
- young-repo DDR is age-confounded and right-censored;
- forecast effect-size multipliers are not presented until a dedicated
  verification pass admits them (registry schema:
  `templates/refuted-claims-schema.json`; the registry instance lives in the
  private engagement overlay, never in a public repo);
- every number cites the spine + methodology commit.

Present throughput Goodhart-paired: never show a volume series without its
waste series alongside (the dashboard does this by construction).

## Subset runs (big repos)

`git blame` is the slow step — minutes to hours on large repos. Use
`--repos name1,name2` on any command to run a subset; `assemble` includes only
repos whose `blame_*.json` + `numstat_*.json` exist, so you can blame repos
one at a time (even across sessions) and assemble at the end. Caveat: `tier1`
writes `tier1_weekly.json` for the repos of the current run only — run
`tier1` once over all repos first if you want M7/churn-intensity columns
everywhere, then do per-repo `blame` subset passes.

## Files

| path | role |
|---|---|
| `scripts/velocity_baseline.py` | tier1 / numstat / blame / assemble / crossval |
| `scripts/calibrate_effort.py` | effort unit + bands + holdout + widening rule |
| `scripts/gen_velocity_dashboard.py` | offline single-file HTML dashboard |
| `templates/methodology.md` | report skeleton with the mandatory caveat block |
| `templates/refuted-claims-schema.json` | JSON Schema for the claims registry |
| `templates/references.toml.example` | reference-subsystems file to copy + fill |
