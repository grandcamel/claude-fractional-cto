---
name: delta-rebaseline
description: Retainer-mode re-baselining - re-run the canonical commit spine and velocity baseline on a cadence and report what changed against a frozen snapshot. Use when asked to re-baseline, compute a velocity delta, answer did churn improve, set up retainer monitoring, measure improvement since baseline, or track engineering velocity over time. Answers whether maturity investments actually reduced churn-waste before committing bigger tranches.
---

# delta-rebaseline

Everything else in this plugin is point-in-time. This skill is **retainer
mode**: after the initial engagement establishes a baseline, re-run the
measurement on a cadence and report what CHANGED. It orchestrates the two
existing tools — git-forensics' `gen_commit_stats.py` (canonical spine) and
velocity-baseline's `velocity_baseline.py` (DDR / churn-waste) — as
subprocesses with the same interpreter; it never reimplements their metrics.

All commands take `--config PATH` (engagement.toml; nearest found walking
upward when omitted). Outputs live under `<engagement root>/rebaseline/`
(override with `--out`). Deterministic, stdlib-only.

## Wiring

1. **Right after the initial baseline is published, freeze it:**
   `scripts/rebaseline.py snapshot --date <baseline-date>`
   → `rebaseline/snapshots/<date>/{snapshot.json, spine/, velocity/}`.
   `snapshot.json` records per-repo HEAD + origin shas, the sha256 digest of
   engagement.toml, tool paths, spine totals and the velocity summary.
   `--date` defaults to today but is always written into the metadata so
   paths stay explicit.
2. **On cadence** (details in `references/cadence.md`): fetch the clones,
   then `snapshot` again — weekly with `--skip-velocity` (spine-only, cheap),
   monthly/quarterly full. `--repos a,b` limits the expensive blame step to a
   subset; the spine always covers every configured repo.
3. **Report movement:**
   `scripts/rebaseline.py delta --from <baseline-date> --to latest`
   → `rebaseline/delta-<from>-to-<to>.md` + `.json` (sorted keys): new
   canonical commits per repo (count + weeks touched), spine totals movement,
   per-repo and portfolio DDR / churn-waste movement in absolute percentage
   points, new weeks' source-vs-generated shares, and a required-caveats
   block that is never optional.
4. `scripts/rebaseline.py list` — inventory of snapshots (dates, shas,
   totals, digests).

## Config-digest discipline (reconciliation rule)

Deltas are only meaningful under an identical methodology. `snapshot` hashes
the engagement.toml bytes and **refuses to run** when the digest differs from
the previous snapshot's — silently changing repos, placeholder cutoff,
generated globs, source extensions or blame_ref would invalidate every delta.
`--force` overrides for exploration only; the mismatch is recorded in
`snapshot.json` and flagged in every delta report that spans it. For a
deliberate methodology change: re-establish a baseline and restart the clock.

## Delta interpretation (non-negotiable)

Every delta report auto-includes the required caveats; keep them in any
client-facing copy:

- **Recent-code inflation / right-censoring** — the newest weeks' DDR always
  reads high because young lines have not had time to die. Compare
  matched-age windows; never celebrate an uptick driven purely by fresh code.
- **Blame-ref policy** — deltas across different `[canonical].blame_ref`
  values are not comparable; the report records the policy of both snapshots.
- **Gross waste** — churn-waste stays an upper bound on true rework.

The retainer decision hook — pre-commit "proceed with tranche N if waste
drops >= X pp over Y weeks on matched-age windows" before the measurement
period starts — is spelled out in `references/cadence.md`, together with the
recommended cadence (weekly spine, monthly/quarterly blame; the ~13-week
stabilization window) and cron / scheduled-agent wiring.

## Files

| path | role |
|---|---|
| `scripts/rebaseline.py` | snapshot / delta / list orchestrator |
| `references/cadence.md` | cadence, honest presentation, scheduler wiring, decision hook |
