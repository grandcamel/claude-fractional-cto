---
name: git-forensics
description: Reconstruct and audit the development history of a startup or client codebase from git. Use for git history analysis, building a canonical commit spine, measuring code churn and hotspots, generating an offline git activity dashboard, writing a codebase evolution narrative, week-by-week commit archaeology, or reconciling previously published commit counts. Trigger phrases - git history analysis, commit spine, code churn, hotspot, activity dashboard, codebase evolution, development history, how was this codebase built, commit counts don't match.
---

# git-forensics

Turn a client's git repos into auditable numbers and a grounded evolution
narrative. Everything hangs off one **canonical commit spine**; no artifact
may publish a number the spine can't reproduce.

Requires an `engagement.toml` at the analysis-repo root (see
`engagement.toml.example`; the client-workspace skill scaffolds it) with the
repo clones fetched. Every script takes `--config PATH` (default: walk up
from cwd) and `--out DIR` (default: `<root>/<dirs.tools>`).

## Pipeline

1. **Spine** — `scripts/gen_commit_stats.py`
   Canonical per-commit TSV (`commit_stats.tsv`), excluded placeholder rows
   (`commit_stats_excluded.tsv`), weekly manifests, `summary.json`.
   Selector: `origin/<default_branch>`, merge/date/placeholder policy from
   `[canonical]`. Re-run after every fetch; everything downstream reads the
   TSV, never git.

2. **Dashboard** — `scripts/gen_dashboard.py [--tz Zone]`
   One self-contained offline HTML file (Chart.js vendored in
   `assets/`). `--check` runs the internal invariants (heat sums == weekly
   totals, cumulative monotonicity, repo set == config) without writing.

3. **Fan-out manifest** — `scripts/weeks.py [--top N] [--max-commits-per-shard M]`
   `evolution_manifest.json`: one shard per repo-week (dense weeks
   segmented) with the top-churn SHAs, sized so one agent can deep-diff one
   shard. Then follow `references/evolution-fanout.md` to run the agents.

4. **Assemble** — `scripts/assemble_evolution.py results.json`
   Merges fan-out results into `CODEBASE_EVOLUTION.md` surgically via stable
   HTML-comment anchors; stat lines re-derived from the spine.

## When to read the references

- `references/reconciliation.md` — **before publishing any count**, and
  whenever new numbers disagree with previously published ones: reproduce
  old figures exactly, write the delta table, regenerate from the spine.
- `references/evolution-fanout.md` — before launching history-analysis
  agents: shard protocol, synthesis barriers, feature-status rubric
  (shipped/reworked/removed/UNMERGED/ABANDONED), and the structured-output
  size traps.
