---
name: schema-drift-audit
description: Audit code-vs-database schema drift in AI-generated codebases. Use when asked about schema drift, dead tables, code referencing missing tables, phantom tables/functions, a stale types.ts or generated types file, migration sprawl, or a database schema audit. Replays migration DDL to the final schema, extracts .from()/.rpc() call sites from TS/JS, and reports phantom references, dead-schema candidates, types-file drift and sprawl stats with a per-repo resolution rate.
---

# schema-drift-audit

AI-generated codebases accumulate a specific rot: code keeps calling tables
and functions that no migration ever created (or that a later migration
dropped), hand-maintained "generated" types files go stale so the phantom
calls still compile, and the migrations directory sprawls. A real engagement
turned up ~250 serverless functions referencing 50+ nonexistent tables. This
skill makes that finding a repeatable, read-only audit.

One script, config-driven, stdlib-only, deterministic:

```
scripts/schema_drift.py --config engagement.toml \
    [--repos a,b] [--types-file GLOB] [--migrations-dir PATH] [--out DIR]
```

Outputs under `<engagement root>/schema-audit/`: `drift.json` (machine,
sorted keys) and `schema-drift.md` (human report). Migrations dir defaults
to the first existing of `supabase/migrations`, `migrations`, `db/migrate`;
the generated-types file is auto-detected at common Supabase paths or pinned
with `--types-file`.

## When to run

After startup-recon has mapped the repos and the engagement config exists —
this audit assumes you already know which repos are products and where their
migrations live. Run it before any refactor or "clean up the database"
conversation: the phantom list is the concrete evidence for "the code and
the schema have diverged", and the resolution rate tells you how much to
trust it.

## Interpreting each finding class

- **Phantom references** (the headline): call sites naming objects absent
  from the final replayed schema. Every one is either dead code, a latent
  runtime error, or evidence of schema applied outside migrations. Do NOT
  forward the raw count to a client — spot-check per
  `references/method.md` first (read N sites, check for out-of-band schema
  sources, report the verified subset).
- **Dead schema**: final-schema objects no call site references. Candidates
  only — external consumers (other services, BI, cron SQL) are invisible to
  a single-repo scan. Entries touched by a still-called RPC are annotated
  (`touched_by_functions`) and are usually not dead.
- **Types-file drift**: objects in the schema missing from generated types
  (untyped access) and stale types entries with no backing object (these
  make phantom references compile — the mechanism behind the rot). The
  staleness flag (types file older than latest migration, git commit dates
  when available, mtime otherwise) is the cheap early warning.
- **Migration sprawl**: file/line counts, destructive ops
  (DROP/DELETE/TRUNCATE), rename chains, duplicate CREATEs for the same
  object, out-of-order numeric filename prefixes (mixed-width prefixes that
  lie about application order). High sprawl + low resolution rate = budget
  for a schema-consolidation pass before feature work.
- **Resolution rate** (`resolved literal call sites / literal call sites`):
  the extractor-quality metric. Dynamic call sites (`.from(expr)`) are
  counted separately and excluded from the denominator. Publish the rate
  next to every finding; a low rate means the lists above are less complete.

## Relation to semantic code-search tooling

If a semantic code index (e.g. a codeintel-style search/impact tool) is
available for the engagement repos, use it to *verify* findings, not to
generate them: look up who calls a phantom table before reporting it, and
check what actually touches a dead-schema candidate. The audit's regex
extraction stays the deterministic, reproducible source of the numbers; the
search tooling is the fast way to do the spot-check pass that
`references/method.md` requires.

## Files

| path | role |
|---|---|
| `scripts/schema_drift.py` | extract, replay, diff, report (single entry point) |
| `references/method.md` | extraction approach, limits, client-facing verification protocol |
