# Gates & recovery — the operational protocol

The gate protocol and recovery matrix in full. The HANDOFF template carries
the executor-facing version; this reference is the rationale and the details
a planning session needs when designing gates.

## Hard gates

A hard gate is an operation, not a label. After a stage completes, the
executing session performs exactly this sequence:

1. **Commit** the stage outputs (explicit paths per the file contract).
2. **Present a decision-shaped summary** — the specific calls the user must
   accept or reject, with the numbers behind them. One page. A narrative of
   what happened is not decision-shaped; "here are the three calls embedded
   in this artifact, accept or change each" is.
3. **END THE TURN.** The next stage does not start until the user replies
   with approval.

**Approval must be explicit** ("approved", "proceed", or equivalent).
Silence, a tangent, or an unrelated question is NOT approval — the session
answers the question and re-presents the gate.

### Pre-designed contingent decisions

Design each gate's likely decision branches at planning time and write them
into the handoff, so the gate presents a choice instead of a surprise.
Pattern: "if metric X exceeds threshold Y, the user chooses: (a) accept the
degraded/widened variant, or (b) pay for the re-run that fixes it." A gate
whose failure modes were pre-agreed takes minutes; one that improvises takes
a meeting.

### Cheap re-run levers

Build gate-adjacent knobs as parameter-only tool re-runs so that gate-time
"what if" costs seconds, not agent-hours: CLI-overridable weights for
sensitivity re-runs, user-fillable pin columns in canonical TSVs (re-runs
carry existing values over, never clobber), small direct edits followed by a
validator re-run. Reserve agent re-runs (`args: {startAtPhase: N}`) for
structural changes.

### After a change request

Small edits: apply directly, re-run the stage validator, re-commit,
re-present. Structural changes: re-run the stage with
`args: {startAtPhase: N}` after fixing the inputs/tools, then re-commit and
re-present. Either way the gate is only passed by explicit approval of the
re-presented summary.

## Soft gates

Normal deliverable review: present the summary plus any unresolved review
findings, NAMED (id + severity + one line each). No hard stop; the user
reads on their own schedule.

## Recovery matrix

| situation | mechanism | caveats |
|---|---|---|
| Same-session pause/stop | `Workflow({scriptPath: <same script>, resumeFromRunId: <runId from RUN-LOG.md>})` | Stop the still-listed prior run first (TaskStop). The cache replays completed agent calls — INCLUDING FAILURES. If the run failed because a tool or prompt was defective, resuming replays the defect: fix it, then re-run with `args: {startAtPhase: N}` instead. |
| Session death | Re-run the stage script with `args: {startAtPhase: N}` | A successor session CANNOT resume a logged runId — resume is same-session only. Determine N by listing which fixed-path outputs exist on disk (the file contract enumerates them; each script's header documents its phase numbers); start at the first incomplete phase. Idempotent fixed paths make re-executed phases overwrite cleanly. |
| State unclear / corrupted | Full stage re-run from phase 1 | Always safe: inter-stage inputs are committed, and phases only read fixed paths. This is the last resort, not the default — it repays all the compute the shards already banked. |

## RUN-LOG discipline

The RUN-LOG is the append-only operational memory that survives session
death — treat it as evidence, not reporting.

- **5-column table, append-only:** `stage | runId | status | gate | commit`.
  Rows are never rewritten or deleted.
- **Record the runId immediately at launch**, before anything can go wrong —
  it is the same-session resume key.
- **Failures are recorded verbatim**: what failed, at which phase, and the
  root cause as diagnosed, all in the status cell. A failed run's row is the
  input to the recovery decision (which phase to restart at, what to fix
  first) and the institutional memory that stops the next stage from
  repeating the trap.
- **Unresolved findings ship named.** A run that completed with findings the
  bounded fix loop did not clear says so in its status cell (count +
  severity) and the findings appear by name in the gate summary. "Completed"
  never silently absorbs "completed with known defects".
- **The gate cell records the outcome**, the date, and what was accepted
  (including any accepted degradations), so a later reader can reconstruct
  why the pipeline proceeded.
