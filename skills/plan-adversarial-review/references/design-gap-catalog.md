# Design-gap catalog

Sweep every plan against every entry below — these are the defect classes
that pass a casual read and fail in production. For each entry: what it
looks like in a plan, the failure it causes, the standard fix. When you
report one, instantiate the failure scenario with the plan's own step
names and file paths, not the generic wording here.

## 1. Parallel-write contention

**Looks like:** several agents run concurrently and each commits its own
output; steps contain `git add -A`, `git add .`, or `git commit -am`
inside a parallel phase; more than one producer writes the same shared
file (a registry, an index, a README section).

**Failure:** agent B's `git add -A` stages agent A's half-written files
into B's commit; commits interleave and the history is corrupted; shared
files end as last-writer-wins with silent data loss.

**Fix:** one committer — the orchestrator commits after a barrier, workers
never run git write commands; or every worker uses path-scoped staging
(`git add <only-its-own-paths>`); or per-worker branches/worktrees merged
at a barrier. `-A`/`-am` is banned from any step that can run in parallel.

## 2. Unpinned schemas across parallel producers

**Looks like:** "each agent outputs JSON with fields like id, score,
notes…" — the shape is described by prose or a single loose example, and
producers launch before any schema is frozen.

**Failure:** N producers each interpret the shape slightly differently
(field names, nesting, null vs missing, string vs number); the merge step
crashes or, worse, silently drops the nonconforming fields; the whole
fan-out is rework.

**Fix:** pin the exact schema as a plan artifact (a JSON Schema file or a
canonical checked example) *before* the fan-out step; every producer is
told to read it; a validator rejects nonconforming shards on landing.

## 3. Unpinned timezone / week conventions

**Looks like:** "bucket by week", "week 12", bare dates with no timezone,
or git-based bucketing that never says author vs committer date.

**Failure:** two producers bucket the same commit into different weeks;
totals don't reconcile across artifacts; commits near midnight or a
year-boundary week flip buckets depending on who computed them.

**Fix:** pin the convention once in the plan — week rule (e.g. ISO
Mon–Sun), date field, timezone — and make every script and agent read that
single definition rather than restating it.

## 4. Silent ID renumbering

**Looks like:** items referenced by position ("gap 7", "row 12"); a stage
that sorts, filters, or inserts entries between the stage that assigns
numbers and the stage that consumes them.

**Failure:** downstream references resolve to the wrong item after one
insertion or deletion; cross-stage joins are wrong with no error — an
analysis row silently attaches to the wrong register entry.

**Fix:** stable opaque IDs assigned once and never reused; deletions
retire the ID (tombstone) instead of compacting; validators check
referential integrity by ID, never by position; positional references in
prose are findings.

## 5. Missing validator before producers

**Looks like:** the fan-out step launches N producers, and validation — if
it appears at all — is a step *after* all outputs are collected; no pilot
shard is mentioned.

**Failure:** a systematic defect (schema drift, wrong convention, wrong
column order) is replicated N times and discovered only at merge; the
entire fan-out re-runs.

**Fix:** build the validator first; run one pilot shard end-to-end through
it; only then launch the fleet, with the validator gating each shard as it
lands rather than at the end.

## 6. Missing recovery path for mid-run death

**Looks like:** a long multi-agent run whose plan never says what happens
if the session dies at step k; progress tracked only in conversation
state; no manifest of completed units.

**Failure:** a crash forces a full restart; partially written outputs are
indistinguishable from complete ones; resume produces duplicates or holes.

**Fix:** a durable ledger on disk (one status row per unit of work,
updated as each unit completes); idempotent unit processing so re-running
a completed unit is a no-op; and an explicit stated resume procedure
("re-run the driver; it skips DONE rows"). The plan must name all three.

## 7. Privacy-boundary violations

**Looks like:** one output tree mixes client-shared and consultant-only
content; a publishing step says "push the docs directory" with no scrub
step; internal costs, candid assessments, or other-client names appear in
files scheduled for sharing.

**Failure:** consultant-only material lands in a client-visible repo —
an unrecoverable disclosure, not a bug you can patch.

**Fix:** physically separate trees/repos for the two audiences with an
explicit curation step between them; a scrub checklist run before every
publish; a hygiene grep (banned names/paths/terms) as a hard CI gate on
the shared tree. Where the boundary sits is a **user decision** — route
it, don't assume it.

## 8. Packaging / layout errors

**Looks like:** the plan asserts a target layout (plugin, package, or
extension structure) from memory; paths in the plan don't match the
consuming tool's documented discovery rules; new files are placed where
nothing will ever load them.

**Failure:** everything "builds" and lands green, but the consumer never
discovers the artifacts — found only at install or run time, after the
whole batch was produced against the wrong layout.

**Fix:** during premise verification, check the layout against the
consumer's actual docs or a known-working example in the same repo; push
one probe file through the real discovery mechanism before mass-producing
the rest.

## 9. Dependency creep

**Looks like:** an incidental choice smuggles in a dependency — a config
format whose parser isn't in the pinned runtime's standard library, a
"small" helper library in one script of a stdlib-only toolchain, a CLI the
target machine doesn't have.

**Failure:** install friction for every future environment; the toolchain
breaks on exactly the machine the plan claims to support; a stated
"no new dependencies" premise becomes FALSE.

**Fix:** the plan enumerates its full dependency set as an explicit
commitment; verify it with the import-union check (see
premise-verification.md); when a format or library genuinely forces a new
dependency, either change the choice or surface the dependency as a named
user decision — never let it ride in silently.

## 10. Moving-target acceptance criteria

**Looks like:** acceptance criteria phrased against *live* state —
"matches the current repo's commit count", "agrees with the live
dashboard" — instead of a recorded, pinned value.

**Failure:** the criterion flaps: it passes today and fails tomorrow with
no code change because someone pushed a commit; reviewer and implementer
check against different snapshots and both claim to be right.

**Fix:** pin the state the criteria aim at — a SHA, a fetch date, a
snapshot file recorded at run start — and phrase every criterion against
the pinned artifact. If live state must be consulted, the first step
records it to a file and everything downstream reads the file.
