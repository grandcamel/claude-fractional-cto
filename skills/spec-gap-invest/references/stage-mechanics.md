# Stage mechanics — spec → gap → invest

The agent shapes, hard rules and gate designs behind the three workflow
templates. Everything here was hardened on a real multi-session engagement;
the design decisions below exist because their absence produced a concrete
failure at least once.

## Stage 1 — target spec

**Agent shape:** repo scouts (one per product repo, cheap tier) + **two
independent transcribers** over the aspirational source material + one
reconciler → section writers (one per section, disjoint checklist slices) →
one assembler → review lenses + one executing invariant verifier.

### Dual-transcriber rationale

The component checklist becomes the **ID universe every later stage FK-joins
on** — the gap register enforces exactly-once coverage against it, the
investment model schedules its rows, product decomposition cites its IDs. A
component silently dropped during transcription is invisible *forever*: no
downstream check can flag the absence of an ID that was never minted.

One transcriber fails silently. Two independent transcribers cannot fail
*identically* silently: the reconciler diffs the two transcriptions, and
every omission or misreading in one copy surfaces as a visible discrepancy
that gets adjudicated against the source itself (the reconciler re-reads the
images/docs and records each adjudication). A dedicated review lens then
re-reads the sources against the FINAL registry as the catch for anything
both transcribers missed.

Transcribers transcribe — they do not right-size, editorialize, or assign
IDs. IDs are minted ONCE by the reconciler and never renumbered; later
exclusions leave holes.

### Manifest-carries-truth rule

Every section file ends with a fenced code block tagged `component-manifest`
containing the JSON entries for the components that section owns. **Prose is
for humans, manifests are for machines; a component missing from the manifest
does not exist**, no matter what the prose says. The assembler builds
`component-registry.json` purely from the manifest blocks and validates the
result against the checklist (every ID exactly once); anomalies are reported,
never silently fixed. This is what makes a 50-page spec machine-checkable.

### Gate 1 (hard)

The session commits, updates RUN-LOG.md, presents a one-page decision summary
built from DECISIONS.md (every right-sizing call, descope, and variant call —
plus unresolved review findings BY NAME), then **ends its turn**. Explicit
user approval is required before stage 2; silence or an unrelated question is
not approval. The registry is frozen at this gate — stage 2 FK-joins on it.

## Stage 2 — gap register

**Agent shape:** validator verification first → two mechanical inventory
scouts → evidence agents (one per registry section) → ONE registrar → one
calibrator run + ONE estimator → review lenses + one verifier that executes.

### Validator-first

`gap_register_check.py` (with its planted-violation fixture and `--self-test`)
must pass **before any producer runs**. A validator built or verified after
the producers inherits their blind spots. The workflow throws on a nonzero
self-test exit. Producers write fixed-path shards; the registrar merges and
must leave the validator at exit 0 with exactly-once coverage.

### Code-evidence primacy

Docs may suggest **where to search, never serve as evidence.** Every
met/partial claim cites `repo:path[:symbol]` entries the agent verified exist
(the validator existence-checks them on disk); every absent claim records the
actual search terms run (`absent:<terms>`), so a reviewer can judge whether
the search was broad enough to prove absence. Known-trap corrections (stale
docs that mislocate capability, "absent" features that are actually partial)
are inlined verbatim into every evidence prompt; contradicting them requires
code proof, not a doc citation.

### Evidence/estimation separation (DO-NOT-ESTIMATE-EFFORT)

Evidence agents leave `scope_class`, `effort_wk_p50/p90`, `basis` EMPTY.
N agents inventing week-counts produces N incompatible calibrations — the
exact failure this design prevents. A **single estimator** prices every row
by analogy against one published calibration (named reference subsystems with
measured durable-LOC/week, from the velocity-baseline skill), writing a named
basis like `analog:<reference>@0.6x` on every row. The validator enforces the
split mechanically: estimated rows must carry a scope band; met/descoped rows
must stay blank.

### Holdout publication rule

The calibration holds out reference subsystems that are excluded from band
fitting. The estimator blind-prices them from scope observables alone, then
compares against their measured values and **publishes the multiplicative
error** in `holdout.md`. If max error > 2×: every p50 stays UNCHANGED (no
silent recentering) and every assigned p90 is widened to p50 × the error
ceiling. The error is part of the Gate-2 roll-up — an estimate whose
demonstrated accuracy is hidden is not an estimate.

### Gate 2 (hard, with a pre-designed contingent decision)

Present: gaps by layer/status, agent-weeks by variant, the holdout error, and
unresolved findings by name. The gate carries a **contingent decision designed
before the run** (e.g. "if holdout error > 2×, accept widened p90s and
proceed" / "if total agent-weeks exceed budget, descope p3 rows first") so
approval is a choice between pre-agreed branches, not an improvised judgment.

## Stage 3 — investment model

**Agent shape:** research track (Track A) in **parallel** with build track
(Track B) → run → review.

### Track A: panel admission

One researcher per **evidence family** (distinct source families, never N
clones of one search). The engagement's **refuted-claims registry is preloaded
verbatim** into every research and panel prompt — that is what stops a refuted
claim from re-entering via a secondary source that still repeats it; any
source repeating a preloaded refuted claim is tainted for that claim.

A panel of N verifiers (default 3) each votes admit/refute/insufficient on
**ALL claims** (not N spawns per claim; an unvoted claim breaks the merge).
`status=admitted` requires ≥ 2/3 admit votes AND at least 2 verifiers
reporting; fewer than 2 reporting ⇒ everything placeholder. Only admitted
claims may be cited client-facing, and only with their interval and votes.

### Track B: build never waits on research

The engine ships with this skill and is wired against a **synthetic
effect-sizes fixture**, so Track B completes regardless of Track A's fate. At
run time a missing/empty/corrupt claims file means **all-placeholder mode:
degraded, labeled, never blocking** — the engine still runs, every derived
number carries `PLACEHOLDER — unverified effect size`, and confidence labels
degrade honestly.

### Engine discipline

- **Base case gains enter ONLY via waste-reduction:**
  `W' = floor + (W − floor) × (1 − f)`. Raw speed-up multipliers are
  bull-case-only. The base case carries a possible initial throughput dip
  during the maturity window; the dip multiplier comes from an admitted
  slowdown interval when one exists.
- **Magnitudes only via ENGINE_INTERVALS:** the engine reads magnitudes
  exclusively from `effect_interval.low/high` on claims whose `unit` string is
  registered in the in-code ENGINE_INTERVALS registry. Prose is never scraped
  for numbers (a naive float scrape once pulled repo counts and the "95" of
  "95% CI" as unit fractions, saturating W-reduction). Admitted claims with
  unregistered units count as direction evidence only and are listed so the
  registry can be extended deliberately.
- **Block bootstrap:** weekly records are resampled in contiguous blocks of
  ≥ 4 weeks, preserving autocorrelation — never shuffled week-by-week.
- **Determinism:** seed from engagement.toml; one `random.Random` consumed in
  fixed order; sorted iteration; `sort_keys` output; two cold runs must be
  byte-identical (the reproducibility verifier diffs them).

### Gate 3 (soft)

Scenario summary + admitted-vs-placeholder table + unresolved findings named.
Normal review, no hard stop — but placeholder-heavy results must say so in
the first sentence, and every number in the client deliverable traces to the
measured baseline, an admitted effect size, or a visible placeholder label.

## Cross-stage invariants

- Fixed absolute paths, never timestamped or renamed; later phases read only
  fixed-path outputs, which is what makes `startAtPhase` recovery safe.
- TSV is canonical; any JSON twin is derived mechanically.
- Every subagent starts with zero context: ground it in the contract files
  and inline critical procedures (escaping rules, fetch ladders, trap
  corrections) into the prompt — skills may be unavailable in subagents.
- StructuredOutput replies ≤ 2KB; artifacts go to files.
- Review = different lenses + exactly ONE top-tier adversarial verifier that
  verifies by EXECUTING (runs validators, byte-diffs double runs, re-derives
  samples). Fix loops bounded at 2; leftovers ship as named findings.
