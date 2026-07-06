# Evolution fan-out recipe

How to turn the spine into a grounded, week-by-week codebase-evolution
narrative using a bounded agent fan-out. Read this before launching any
history-analysis agents; the traps at the bottom are all ones that have
actually fired.

## Pipeline

```
gen_commit_stats.py            # canonical spine (run/refresh first)
weeks.py                       # evolution_manifest.json — one entry per shard
  -> one agent per shard       # deep-diff the shard's commits
  -> per-repo synthesis        # barrier: waits for all of that repo's shards
  -> cross-repo overview       # barrier: waits for all repo syntheses
assemble_evolution.py results.json   # merge into the evolution doc
```

## 1. Shard agents (one per manifest entry)

`weeks.py` emits shards of at most `--max-commits-per-shard` commits (default
120), each carrying the top-N highest-churn SHAs (`--top`, default 6). Launch
one agent per shard, in parallel, with:

- the shard record (repo, week, shard/n_shards, commits, ins, dels,
  top_commits)
- the repo's clone path from engagement.toml

Each agent must:

1. `git log` the shard's week (bounded by the shard's commit range) for
   orientation, then `git show` the top_commits **and read the diffs** —
   classification must be grounded in code, never in commit messages alone.
   Messages lie: "fix typo" commits that rewrite a subsystem, "wip" commits
   that ship features.
2. Classify what happened that week into: **features added**, **bugs fixed**,
   **refactors**, **dropped / reverted** (things built then deleted — check
   whether later commits in the same week remove earlier work).
3. Return a compact week object: `{week, summary, features_added[],
   bugs_fixed[], refactors[], dropped[], notable_commits[{sha, desc}]}`.
   For a multi-shard week, each agent covers only its slice; merge the slices
   into one week object before synthesis (union the lists, concatenate the
   summaries, dedupe).

## 2. Per-repo synthesis barrier

Only after **all** shards of a repo have returned, run one synthesis agent
per repo over the merged week objects. It produces:

- `narrative` — the arc of the repo's development in prose
- `phases[]` — **named** development phases with `{title, span, summary}`
  (e.g. "Prototype sprint", "Hardening", "Multi-tenant rewrite")
- `major_themes[]` — recurring threads across weeks
- `key_inflections[]` — the moments the trajectory changed (architecture
  swaps, mass deletions, pivots), each tied to a week or commit

## 3. Cross-repo overview

After every repo synthesis, one final agent writes the executive `overview`:
how the repos relate, where effort moved over time, what the portfolio-level
story is. Feed it the syntheses, not the raw weeks.

## 4. Assemble

Collect everything into one results JSON (shape documented at the top of
`assemble_evolution.py`) and run the assembler. Stat figures are re-derived
from the spine; the agents' numbers are never trusted.

## Feature-catalog status rubric

When the engagement also needs a feature catalog, give every discovered
feature exactly one status, grounded in what the code says **today**:

| Status | Meaning | Evidence required |
|---|---|---|
| shipped | on the default branch, still present | code exists at HEAD |
| reworked | shipped, then substantially rewritten | old + new implementations in history |
| removed | shipped, later deleted from HEAD | deletion commit identified |
| UNMERGED | exists only on a non-default branch | branch name + tip commit |
| ABANDONED | branch work with no path to merge (stale, superseded) | last activity date + what superseded it |

For every UNMERGED/ABANDONED branch, record a per-branch verdict:
**cherry-pick** (salvageable commits worth extracting — name them) or
**discard** (superseded or valueless — say why). This is the list a new CTO
acts on in week one.

## Operational traps (all observed in practice)

- **Structured output size**: keep any structured/JSON return from an agent
  **≤ 2 KB**. Long narrative goes to a **fixed, pre-agreed file path** (e.g.
  `<tools>/evolution/<repo>_<week>.json`), and the structured return carries
  only the path plus a one-line status. Oversized structured returns get
  truncated mid-JSON and poison the whole barrier.
- **Leaked XML tags**: agent-produced prose occasionally contains fragments
  of tool-call XML. `assemble_evolution.py` sanitizes the final doc, but
  strip them at collection time too, before anything is parsed as JSON.
- **Oversized weeks**: if a week's diff is too large for one agent even
  after sharding (giant vendored drops, generated churn), re-run that shard
  alone with instructions to write its week object straight to the fixed
  file path (file-written JSON backfill), then merge it in by hand. Never
  retry the same oversized payload through structured output.
- **Merging multi-shard weeks**: a `n_shards > 1` week is incomplete until
  every shard returns. Enforce the barrier per (repo, week), not just per
  repo.
