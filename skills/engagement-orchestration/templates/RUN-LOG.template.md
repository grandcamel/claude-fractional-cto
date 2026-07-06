# Run Log — {{CLIENT}}

*Append-only: the executing session adds a row after every stage run and
updates the gate cell after every gate; rows are never rewritten or deleted.
Record the runId IMMEDIATELY at launch. Failures are recorded verbatim — a
failed run row is the input to the recovery decision, not an embarrassment
to clean up. Unresolved review findings ship NAMED in gate summaries, and a
"completed" status that carries unresolved findings must say so in its
status cell. runId enables same-session resume only; cross-session recovery
uses `args.startAtPhase` (see HANDOFF.md).*

| stage | runId | status | gate | commit |
|---|---|---|---|---|
