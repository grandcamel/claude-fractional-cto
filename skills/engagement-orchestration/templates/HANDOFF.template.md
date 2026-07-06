# HANDOFF — {{CLIENT}} staged pipeline

*Authored {{SCAFFOLD_DATE}} by the planning session. This package is executed
by a FRESH session with zero shared context. The workflow scripts under
`workflows/` are the SOURCE OF TRUTH for the run design — keep no parallel
prose copies to drift.*

## Mission

{{MISSION}}

<!-- OVERLAY SLOT (MISSION): what the engagement chain produces, for whom,
     and the stage-by-stage output directories. Client-specific content —
     it lives in the private per-engagement overlay (this instantiated file
     inside the private analysis repo), never in the public plugin. -->

## Budget

{{BUDGET}}

<!-- OVERLAY SLOT (BUDGET): rough agent-count / token / wall-clock budget
     across the stages. Note that gate latency is the user's, not the
     machine's. Private per-engagement overlay. -->

## Stage list

{{STAGE_LIST}}

<!-- OVERLAY SLOT (STAGE_LIST): one row per stage — number, workflow script
     filename under workflows/, output directory, gate type (hard/soft).
     Private per-engagement overlay. -->

## Locked decisions (user-approved {{APPROVAL_DATE}} — do not relitigate)

{{LOCKED_DECISIONS}}

<!-- OVERLAY SLOT (APPROVAL_DATE, LOCKED_DECISIONS): the decisions the user
     explicitly approved in the planning session, each stated precisely
     enough that an executor session cannot reopen it. Client decisions are
     engagement-confidential — private per-engagement overlay only. -->

## Known-trap corrections (verbatim — repeated because they are the top contamination risk)

{{KNOWN_TRAPS}}

<!-- OVERLAY SLOT (KNOWN_TRAPS): corrections to stale docs / folk knowledge
     that agents must never contradict, quoted VERBATIM (paraphrase drifts).
     Inline the same text into every evidence-collecting agent prompt in the
     workflow scripts — subagents start with zero context. Client-specific
     content — private per-engagement overlay only. -->

## COPY-PASTE KICKOFF PROMPT (user: paste this into the fresh session)

```
Read {{ORCHESTRATION_DIR}}/HANDOFF.md and follow its protocol
exactly. After the preconditions checklist passes, run the workflow at
{{KICKOFF_SCRIPT_ABS_PATH}}
(Workflow tool, scriptPath). When it completes: commit per the file contract,
update RUN-LOG.md, present the Gate-1 decision summary, and END YOUR TURN —
do not start the next stage until I approve. The same workflow-run
authorization applies to the later stage scripts when I approve their gates.
```

(The explicit "run the workflow at \<absolute path\>" wording is the
Workflow-tool opt-in for that session and must come from the user's own
message — this document only records the authorization context. The absolute
path matters: the fresh session's working directory is not guaranteed.)

## Fresh-session protocol

**First actions, in order:**

1. Read this file fully. Read `file-contract.md` and `schemas.md` (you
   enforce their conventions at commit time).
2. **Preconditions checklist** (machine-checkable; abort and report if any
   check fails — never proceed past a failed check on "probably fine"):
   - `git -C {{ENGAGEMENT_ROOT}} status` → clean tree, branch `{{BRANCH}}`.
   - Every required input artifact exists on disk at its fixed path:
     {{PRECONDITIONS_EXTRA}}

<!-- OVERLAY SLOT (BRANCH, PRECONDITIONS_EXTRA): the deliverable branch name
     (suggested: deliverable/<pipeline-name>) and the engagement-specific
     precondition checks — required input files, index/tool availability,
     regeneration commands if inputs are missing. Each check must be a
     command or file-existence test, not a judgment call. Private
     per-engagement overlay. -->

3. Launch stage 1: `Workflow({scriptPath: "{{KICKOFF_SCRIPT_ABS_PATH}}"})`.
   Record the runId in `RUN-LOG.md` immediately.
4. Workflows run in the background — you regain control at stage completion,
   not per-phase (per-phase logging is not an obligation). On completion
   follow the stage's returned `next` instruction.

**After every stage run and every gate:** update `RUN-LOG.md` (stage, runId,
status, gate outcome, commit sha). Commits: explicit paths + message prefixes
per `file-contract.md`, on branch `{{BRANCH}}` only.

## Gate mechanism (operational, not a label)

After committing stage N's outputs:

- **Hard gate:** present a one-page DECISION-SHAPED summary (the specific
  calls the user must accept or reject, with the numbers behind them — not a
  narrative), then **END YOUR TURN**. Do not launch the next stage until the
  user replies with approval. If the user requests changes: apply them
  (small edits directly; larger ones by re-running the stage with
  `args: {startAtPhase: N}` after fixing), re-commit, re-present.
- **Soft gate:** normal deliverable review — summary plus any unresolved
  review findings, named. No hard stop.

{{GATE_TABLE}}

<!-- OVERLAY SLOT (GATE_TABLE): per-gate specifics — what each decision
     summary contains, the PRE-DESIGNED CONTINGENT DECISIONS ("if metric X
     exceeds threshold Y, the user chooses A or B"), and the cheap re-run
     levers available at the gate (parameter-only tool re-runs that cost no
     agent work). Private per-engagement overlay. -->

Approval must be explicit ("approved", "proceed", or equivalent). Silence or
an unrelated question is not approval.

## Interruption recovery (two distinct cases)

- **(a) Same-session pause/stop:** resume with `Workflow({scriptPath: <same
  script>, resumeFromRunId: <runId from RUN-LOG.md>})` — completed agent
  calls replay from cache. Stop the prior run first (TaskStop) if it is
  still listed. CAVEAT: the cache replays FAILURES too — if the run failed
  because a tool or prompt was defective, fix it and re-run with
  `args: {startAtPhase: N}` instead of resuming.
- **(b) Session death:** a successor session CANNOT resume a logged runId
  (resume is same-session only). The cross-session mechanism is re-running
  the stage script with `args: {startAtPhase: N}` set past the phases whose
  fixed-path outputs already exist on disk (each script's header comment
  documents its phase numbers; the idempotent file contract makes
  re-executed phases overwrite cleanly). Check which fixed-path outputs
  exist, pick the first incomplete phase, run from there.
- **Last resort:** inter-stage inputs are committed, so a full stage re-run
  from phase 1 is always safe.

## Non-negotiable invariants (already encoded in the scripts; you enforce them at the seams)

- StructuredOutput ≤ 2KB everywhere; artifact content goes to the fixed file
  paths in `file-contract.md` (schemas.md rule 1).
- IDs are minted ONCE by a single designated agent and never renumbered;
  later exclusions leave holes.
- Validator-first: no producer runs before its validator exists and its
  planted-violation self-test passes.
- Fix loops are bounded at 2 — findings that remain after round 2 ship in
  the gate summary as NAMED unresolved findings, never silently dropped.
- Path-scoped commits only (never `git add -A`); branch `{{BRANCH}}` only.
