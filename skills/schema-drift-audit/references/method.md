# Schema drift audit — method and limits

## What the extractor does

Three inventories per repo, then set arithmetic:

1. **Call sites (TS/JS side).** Regex scan of `.ts/.tsx/.js/.jsx/.mjs/.cjs`
   files (skipping `node_modules`, `dist`, vendored/generated paths from the
   engagement config, and the generated-types file itself) for:
   - `.from('name')` / `.rpc('name')` with a string-literal argument —
     the high-confidence pattern. Schema qualifiers (`public.x`) are stripped.
   - raw `FROM x` / `JOIN x` / `INSERT INTO x` / `UPDATE x SET` inside
     template literals that look like SQL (contain SELECT/INSERT/UPDATE/
     DELETE) — **best-effort**: identifiers followed by `(` are skipped as
     set-returning functions, SQL keywords are filtered, and interpolated
     names (`from ${table}`) are simply invisible to the regex.
   - `.from(expr)` / `.rpc(expr)` with a non-literal argument is recorded as
     a **`dynamic` call site**: unresolvable by construction, counted
     separately, never in the resolution-rate denominator. `Array.from(...)`
     is excluded by a lookbehind so JS iteration noise does not inflate the
     dynamic bucket.

2. **Final schema (SQL side).** `CREATE [OR REPLACE] TABLE/VIEW/MATERIALIZED
   VIEW/FUNCTION`, `DROP <kind>`, and `ALTER TABLE ... RENAME TO` statements
   are replayed over the migrations directory **in filename order** — the
   same order migration runners apply them. A dropped object is not in the
   final set; a renamed table exists only under its final name. This is what
   distinguishes the audit from a naive grep: a call site against a table
   that WAS created but later dropped is still a phantom.

3. **Generated types file.** Top-level keys of the `Tables:` / `Views:` /
   `Functions:` blocks of a Supabase-style `types.ts` (brace-depth walk, not
   indentation-dependent), auto-detected at common paths or pinned with
   `--types-file GLOB`.

## Why regex, not AST

The `.from('x')` / `.rpc('x')` and `CREATE ...` patterns in
Supabase/Postgres-style codebases are highly regular, and the audit is a
triage instrument, not a compiler. Known blind spots, all deliberate:

- **Dynamic table names** (`.from(tableFor(kind))`, `from ${t}` in SQL
  strings) cannot be resolved. They are counted and listed under
  `dynamic_call_sites` so the report always states how much of the surface
  the extractor could not see.
- String literals inside comments or test fixtures count as call sites;
  multi-name `DROP TABLE a, b` only registers the first name; DDL generated
  at runtime (EXECUTE format(...)) is invisible.
- plpgsql function bodies are analyzed with statement regexes (INSERT
  INTO/UPDATE SET/DELETE FROM/FROM/JOIN, CTE names filtered) because
  AST-grade SQL parsers treat the dollar-quoted body as an opaque string —
  the regex path is the only single-code-path option, and it is used only to
  annotate dead-schema candidates, never to resolve call sites.

The **resolution rate** (resolved literal call sites / literal call sites)
is the extractor-quality metric: publish it next to every finding. A low
rate means the repo's access patterns are dynamic or unconventional and the
phantom/dead lists are correspondingly less complete.

## Why validating against generated types doubles as a stale-types detector

The generated-types file is supposed to be machine output: regenerate after
every migration. In AI-assisted repos it is frequently hand-edited or simply
never regenerated. Diffing it against the replayed final schema therefore
catches two distinct bugs with one comparison:

- **Schema objects missing from types** — the compiler cannot type-check
  access to those tables/functions; code touching them is effectively
  untyped (`any`) or blocked.
- **Types entries with no backing schema object** — stale entries that make
  code referencing dropped tables *compile cleanly*. This is how phantom
  references survive review: the types file said the table existed.

The mtime/commit-date staleness check is the cheap early-warning version of
the same finding: a types file last touched before the latest migration has
by definition not been regenerated since the schema changed.

## Verifying phantom findings before reporting to a client

Phantom references are the headline number, so they get the adversarial
pass before any client-facing use:

1. **Spot-check N sites by reading the code** (N ≥ 10 or all sites if
   fewer): open each `file:line`, confirm the call really executes against
   the primary database — not a test mock, a second Supabase project, a
   string that merely looks like a call, or dead code behind a feature flag.
2. **Check for out-of-band schema sources**: SQL applied via dashboard or
   seed scripts outside the migrations dir means the "final schema" replay
   is incomplete. Ask for a live-schema dump (`pg_dump --schema-only`) and
   diff against the replayed set before publishing.
3. **Report the verified subset and the sampling rate**, not the raw count:
   "of 250 flagged call sites we hand-verified 25; 24 were true phantoms"
   is defensible; a raw regex count is not.

Dead-schema findings carry the weaker "candidate" framing permanently:
external consumers (other services, BI dashboards, cron jobs, partner APIs)
are invisible to a single-repo scan, and a table touched only by a called
RPC is not dead — the report annotates that case (`touched_by_functions`).
