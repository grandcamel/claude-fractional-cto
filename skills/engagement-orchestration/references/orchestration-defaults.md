# Orchestration defaults — model tiers, lenses, verification, determinism

The defaults that made multi-stage agent pipelines reproducible and cheap.
Deviate deliberately, not accidentally.

## Model-tier / lens defaults

- **Cheap scouts, one distinct angle each.** Mechanical sweeps
  (inventories, catalogs, per-partition evidence collection) go to the
  cheapest capable tier — and each scout gets a DISTINCT angle or disjoint
  partition. N clones of the same prompt buy correlated blind spots, not
  redundancy.
- **Synthesis writers inherit the session tier.** Agents that weigh
  evidence and write canonical artifacts (mergers, section writers, single
  estimators) run at the orchestrating session's own model tier.
- **Review lenses are mid-tier and DIVERSE.** Each review lens is a
  different failure theory (evidence audit, consistency/calibration,
  domain-specific contamination), not N copies of "review this".
- **Exactly ONE top-tier adversarial verifier per stage — and it verifies
  by EXECUTING.** It re-runs the validators itself, byte-diffs two cold
  runs of every deterministic engine, hand-re-derives sample rows from raw
  inputs, and adversarially samples the rows other lenses were least likely
  to check. Reading the diff and nodding is not verification. One strong
  executing verifier beats three reading ones.
- **Single-estimator rule.** Calibrated judgment numbers (efforts, scores)
  come from ONE agent applying one published calibration uniformly across
  all rows. Parallel producers inventing their own numbers is a known
  failure mode: leave estimate columns empty at production time; a single
  later agent fills them all.
- **Fix loops are bounded at 2.** After round 2, remaining findings ship as
  NAMED unresolved findings in the gate summary (id + severity + one line).
  Unbounded loops converge on the reviewer's taste, not on correctness —
  and silence about leftovers is the real defect.

## Determinism checklist (every stage-built tool/engine)

Verification is byte-identical output, so determinism is binary. Every
stage-built validator or engine must satisfy all of:

1. **Fixed seed in code** (or fixture) — not a CLI default that can drift.
2. **A single RNG instance, consumed in a fixed order.** No module-global
   randomness sprinkled across call sites.
3. **`sorted()` around EVERY dict/set iteration** that affects output
   (rows, keys, file listings via sorted glob).
4. **`json.dump(..., sort_keys=True)`** for every JSON artifact.
5. **No wall-clock in outputs** — no timestamps, no "generated at".
6. **Verification = two cold runs, byte-identical** (`cmp` the outputs).
   This is what the adversarial verifier executes; if the double run
   differs, the tool is broken even when both outputs "look right".

## Validator-first rule

Phase 1 of any stage that produces a canonical register builds, in order:

1. **The validator**: nonzero exit + a printed violation list covering every
   violation class the schema contract names (column schema, FK integrity,
   exactly-once coverage, escaping rules, on-disk path existence, ordinal
   sanity, dependency-graph acyclicity — whichever apply).
2. **A planted-violation fixture**: a small clean row set PLUS one
   deliberate instance of EACH violation class.
3. **A `--self-test` mode** asserting every planted violation is caught and
   the clean set passes.

No producer runs before the self-test exits 0, and the workflow THROWS on a
nonzero validator exit at merge time. Rationale: a validator written after
the producers inherits their blind spots and quietly blesses their defects;
a validator that was never shown a violation it must catch cannot be
trusted to catch it. Budget one defect class the validator itself gets
wrong — self-testing against planted violations is what finds it before 90
rows of production data do.
