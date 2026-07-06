---
name: spec-gap-invest
description: Three-stage gated pipeline turning aspirational architecture into a costed, forecastable plan. Use when asked to build a target spec from architecture diagrams, run a gap analysis against a spec, produce a gap register, build an investment model or maturity investment forecast, or run the spec-to-gap-to-invest pipeline. Ships the gap-register validator, the deterministic scenario engine, and stage workflow templates.
---

# spec-gap-invest

Encodes a proven three-stage engagement pipeline:

1. **Stage 1 — target spec.** Dual independent transcribers over the
   aspirational source material (diagrams, decks) + a reconciler mint the
   canonical component registry (IDs minted once, never renumbered). Section
   writers end every file with a fenced `component-manifest` JSON block —
   prose is for humans, manifests are for machines; a component missing from
   the manifest does not exist. Assembler + review lenses + one executing
   verifier. **Hard Gate 1.**
2. **Stage 2 — gap register.** Validator-first: `gap_register_check.py
   --self-test` passes before any producer runs. Mechanical inventory
   scouts, then evidence agents under code-evidence primacy (docs may
   suggest search targets, never serve as evidence) and the
   DO-NOT-ESTIMATE-EFFORT rule. A single registrar merges shards with
   exactly-once coverage over the registry; a single calibrated estimator
   prices all rows by analogy with a published holdout error (error > 2× ⇒
   p50 unchanged, p90 = p50 × error ceiling). **Hard Gate 2** with a
   pre-designed contingent decision.
3. **Stage 3 — investment model.** A research track (one evidence family per
   researcher; the refuted-claims registry preloaded verbatim so refuted
   claims cannot re-enter; an N-verifier panel votes on ALL claims, ≥ 2/3
   admit) runs in parallel with a build track (the engine is wired against a
   synthetic effect-sizes fixture, so build never waits on research; a
   missing claims file ⇒ all-placeholder mode — degraded, labeled, never
   blocking). Base-case gains only via waste-reduction
   (`W' = floor + (W − floor)(1 − f)`), speed-ups bull-only, magnitudes only
   from the explicit ENGINE_INTERVALS registry, block-bootstrap over weekly
   records. **Soft Gate 3.**

Full mechanics and rationale: [references/stage-mechanics.md](references/stage-mechanics.md).
Machine contracts: [references/schemas.md](references/schemas.md).

## Prerequisites

- **engagement.toml** at the analysis-repo root (client-workspace skill):
  `seed` pins the engine RNG; `[[repos]]` names/paths anchor evidence
  existence checks.
- **velocity-baseline skill outputs** before Stage 2's estimator and
  Stage 3's engine: `tier1_weekly.json` (the engine's bootstrap spine),
  `calibration.json` + holdout (the estimator's unit and bands), and
  optionally `results.json` waste shares (`--waste`).
- An **engagement-orchestration handoff package** (HANDOFF.md,
  file-contract.md, schemas.md, RUN-LOG.md) — the stage templates assume its
  conventions.

## Wiring the templates

The three templates in `templates/` follow the engagement-orchestration
`workflow-skeleton.js` conventions (defensive args parse, `startAtPhase`
recovery over fixed paths, validator-first, bounded fix loops, gate-ending
returns). To instantiate:

1. Scaffold the handoff package
   (`engagement-orchestration/scripts/scaffold_handoff.py`), then copy each
   `templates/stageN-*.template.js` into the package's `workflows/` dir as
   `stageN-*.js`.
2. Fill the `{{...}}` slots: `{{ENGAGEMENT_ROOT}}`, `{{ORCHESTRATION_DIR}}`,
   `{{PLUGIN_ROOT}}` (this plugin's checkout, so workflows can invoke the
   shipped scripts), `{{REGISTRY_PATH}}`, `{{WEEKLY_RECORDS_PATH}}`, repo
   names/paths, aspirational sources, `{{APPROVAL_DATE}}` +
   `{{LOCKED_DECISIONS}}` and `{{KNOWN_TRAPS}}` (verbatim — paraphrase
   drifts), `{{REFUTED_CLAIMS_VERBATIM}}`, `{{GATE2_CONTINGENT_DECISION}}`.
   Section lists, evidence slices, evidence families and lens prompts ship
   with generic defaults — EDIT them to the engagement.
3. Lint (`handoff_lint.py`), commit the package, hand the user the kickoff
   prompt. Stages run in fresh sessions, one per stage, each ending at its
   gate; run order 1 → 2 → 3, later stages only after explicit approval of
   the earlier gate.
4. Interrupted run? Re-run with `args: {startAtPhase: N}` — phases read only
   fixed-path outputs.

## Stage order and gates

| stage | template | gate | gate content |
|---|---|---|---|
| 1 spec | `stage1-spec.template.js` | **hard** | one-page decision summary from DECISIONS.md; registry frozen on approval |
| 2 gap | `stage2-gap.template.js` | **hard** | gaps by layer/status, agent-weeks by variant, holdout error, pre-designed contingent decision |
| 3 invest | `stage3-invest.template.js` | soft | scenario summary, admitted-vs-placeholder table, named unresolved findings |

## Shipped tools

| path | role |
|---|---|
| `scripts/gap_register_check.py` | register validator: 17-column schema, FK + exactly-once coverage, on-disk evidence checks, `;`-escaping, deps DAG, effort/band guards; `--self-test` vs the planted-violation fixture |
| `scripts/investment_model.py` | deterministic scenario engine: block-bootstrap, W-reduction base case, dip from admitted slowdown, bull-only speed-ups, placeholder discipline; exposes the frozen `schedule`/`toposort_check` API downstream skills import by path; `--self-test` asserts byte-identical double runs |
| `fixtures/` | synthetic planted-violation fixture (register + registry + mini repo trees + engagement.toml) |
| `templates/stage{1,2,3}-*.template.js` | stage workflows to instantiate |
| `references/stage-mechanics.md` | agent shapes, rules, gate designs, rationale |
| `references/schemas.md` | registry/register/claims/weekly/engine contracts |

Both scripts are stdlib-only, deterministic, and take `--config PATH`
(engagement.toml; nearest one walking upward when omitted) plus explicit
input-file arguments.
