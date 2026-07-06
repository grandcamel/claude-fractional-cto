# Runtime traps — harness failure modes and their fixes

Each of these cost real compute before it was learned. They are encoded in
the templates; this reference is the checklist for anyone authoring or
debugging a stage script.

1. **Workflow args may arrive as a JSON string.** Depending on the harness,
   `args` is sometimes the parsed object and sometimes its JSON string — an
   unparsed string makes `args.startAtPhase` silently undefined and re-runs
   every phase.
   **Fix:** parse defensively at the top of every script:
   `const ARGS = (typeof args === 'string') ? JSON.parse(args) : args`.

2. **Agents can die after writing files but before returning
   StructuredOutput.** The work exists on disk; the orchestrator sees a
   failed call.
   **Fix:** treat disk as the source of truth. All substantive output goes
   to fixed paths, so a re-run (or the merger) can detect completed work by
   listing files — never rely on the structured reply to know whether an
   artifact exists.

3. **Session/usage limits kill mid-run agents.** A workflow can lose half a
   parallel fan-out with no warning.
   **Fix:** per-producer fixed-path shards survive the kill. Recovery is
   re-running with `args: {startAtPhase: N}` at the first phase whose
   outputs are missing — the completed shards are never recomputed.

4. **`node --check` rejects workflow scripts.** Workflow scripts are
   async-function BODIES (top-level `return` and `await` are legal), not
   modules — raw `node --check` fails on the `return`.
   **Fix:** validate by stripping the `export ` prefix and wrapping in
   `(async () => { ... })` before `node --check`. `handoff_lint.py` does
   exactly this.

5. **Skills may be unavailable inside workflow subagents.** A prompt that
   says "use skill X for the fetch procedure" can land on an agent that has
   no skills at all.
   **Fix:** inline every critical procedure verbatim into the prompt string
   — escaping rules, fetch-fallback ladders, known-trap corrections. The
   GROUNDING block in the skeleton exists for this.

6. **StructuredOutput caps void otherwise-good runs.** An agent that stuffs
   a document body into its structured reply gets truncated or rejected,
   and the orchestrator loses the run even though the artifact was fine.
   **Fix:** the ≤2KB rule — replies carry counts, paths, IDs, and at most a
   handful of short findings; ALL artifact content goes to the fixed file
   paths. State the rule in every prompt; enforce it with reply schemas
   that cap array sizes and string lengths.

7. **`resumeFromRunId` replays cached FAILURES too.** Same-session resume
   replays completed agent calls from cache — including the failed ones. If
   the failure cause was a defective tool or prompt, resuming reproduces it
   exactly.
   **Fix:** resume only when the interruption was external (pause, stop,
   transient). After fixing a tool or prompt, re-run with
   `args: {startAtPhase: N}` so the fixed code actually executes.

8. **Fresh sessions have no guaranteed cwd.** Relative paths in a kickoff
   prompt or stage script resolve against wherever the new session happens
   to start.
   **Fix:** every path in the kickoff prompt and in workflow scripts is
   absolute. The lint enforces this for the kickoff script path.

9. **Workflow opt-in must be in the user's own words.** A handoff document
   saying "the session is authorized to run workflows" does not authorize
   anything — the executing session needs the instruction from its user.
   **Fix:** the HANDOFF carries a COPY-PASTE KICKOFF PROMPT containing the
   explicit "run the workflow at <absolute path>" wording; the user pastes
   it as their own message. The document records the authorization context;
   the pasted prompt IS the authorization.
