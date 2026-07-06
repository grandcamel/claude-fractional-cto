---
name: engagement-orchestration
description: Scaffold, fill, and lint the handoff package that lets a planning session hand a staged, human-gated, multi-agent pipeline to fresh executor sessions. Use when designing a multi-session pipeline, writing a handoff package, adding hard human gates to a staged workflow, or resuming an interrupted workflow ("multi-session pipeline", "handoff package", "human gates", "staged workflow with approvals", "resume interrupted workflow", "orchestrate analysis stages", "gate approval", "kickoff prompt").
---

# engagement-orchestration

Long engagements outlive single sessions. The proven pattern: a **planning
session** whose ONLY deliverable is a **handoff package**, executed later by
**fresh sessions** that share zero context with the planner — every
convention they must obey is written down, machine-checkable, and gated by
explicit human approval between stages.

The package (instantiated into the analysis repo's orchestration dir):

- `HANDOFF.md` — mission/budget → locked decisions ("user-approved \<date\>
  — do not relitigate") → verbatim known-trap corrections → COPY-PASTE
  KICKOFF PROMPT with absolute script paths → fresh-session protocol with
  machine-checkable preconditions and abort-and-report semantics → gate
  mechanism → interruption recovery → non-negotiable invariants.
- `file-contract.md` — fixed absolute artifact paths, "IDs minted ONCE,
  never renumbered", TSV-canonical/JSON-derived, path-scoped commits (never
  `git add -A`).
- `schemas.md` — the ≤2KB StructuredOutput rule (artifacts to files,
  replies carry status/pointers), register column specs, tool contracts,
  rubric-anchor pattern.
- `RUN-LOG.md` — append-only 5-column table (stage | runId | status | gate |
  commit); failures verbatim; unresolved findings named.
- `workflows/<stage>.js` — from the skeleton: meta/phases block,
  `startAtPhase` support, defensive args parse, validator-first phase 1,
  fixed-path outputs, bounded fix loop, gate-ending `next` instruction.

## Scaffold (planning session)

Once the pipeline design is user-approved — stages, gates, locked decisions
— and before the planning session ends:

```bash
python3 scripts/scaffold_handoff.py                 # nearest engagement.toml
python3 scripts/scaffold_handoff.py --config path/to/engagement.toml
python3 scripts/scaffold_handoff.py --stage-script stage2.js   # more skeletons
```

Instantiates the templates into `<root>/<dirs.orchestration or
docs/orchestration>/` with the client slug and absolute paths filled.
Idempotent: existing files are never clobbered.

**Overlay slots stay unfilled by design** — `{{LOCKED_DECISIONS}}`,
`{{KNOWN_TRAPS}}`, `{{STAGE_LIST}}`, column specs, commit paths. They hold
engagement-confidential content that lives ONLY in the private
per-engagement overlay (the instantiated package inside the private
analysis repo) — never in this public plugin. The planning session fills
them: locked decisions and trap corrections VERBATIM (paraphrase drifts),
gates with pre-designed contingent decisions, and one workflow script per
stage authored from the skeleton.

## Lint before handing off

```bash
python3 scripts/handoff_lint.py                     # nearest engagement.toml
python3 scripts/handoff_lint.py --dir path/to/orchestration
```

Exits nonzero listing every violation: kickoff prompt without an absolute
script path, missing explicit-approval sentence, missing recovery modes,
missing preconditions, malformed RUN-LOG header, unfilled non-overlay
placeholders, workflow scripts that don't parse as async-function bodies.
A package that fails lint burns a fresh session — always lint, then commit
the package, then hand the user the kickoff prompt.

## Executor session flow

1. The user pastes the KICKOFF PROMPT from HANDOFF.md into a fresh session
   (the "run the workflow at \<absolute path\>" wording in the user's own
   message is the workflow opt-in).
2. The session reads HANDOFF.md, file-contract.md, schemas.md; runs the
   preconditions checklist; aborts and reports if any check fails.
3. Runs the stage workflow; records the runId in RUN-LOG.md immediately.
4. On completion: commit (explicit paths), update RUN-LOG.md, present the
   gate's decision-shaped summary, END TURN. Approval must be explicit —
   silence or an unrelated question is not approval.
5. Interrupted? Same-session: `resumeFromRunId` (but the cache replays
   failures — after fixing tools use `startAtPhase`). Session death: re-run
   with `args: {startAtPhase: N}` over the fixed-path outputs.

## References

- [references/gates-and-recovery.md](references/gates-and-recovery.md) —
  gate protocol, pre-designed contingent decisions, cheap re-run levers,
  the recovery matrix, RUN-LOG discipline in full.
- [references/orchestration-defaults.md](references/orchestration-defaults.md)
  — model-tier/lens defaults, the single executing adversarial verifier,
  bounded fix loops, determinism checklist, validator-first rule.
- [references/runtime-traps.md](references/runtime-traps.md) — harness
  failure modes (args-as-string, mid-run agent death, resume-replays-
  failures, node --check, skill-less subagents) with fixes.
