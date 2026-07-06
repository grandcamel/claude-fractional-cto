---
name: cost-forensics
description: Investigate implausible cloud-cost and storage numbers with hypothesis enumeration, bounded-ingest delta measurements, and deterministic unit-economics extrapolation. Use for a cloud bill investigation, a storage growth mystery, "where is the data", cost attribution, unit economics of storage, or an unexplained database size ("we have petabytes in the database", "storage doubled", "what is driving the bill", "why is the database so big").
---

# cost-forensics

When a client reports an implausible resource number — "we have petabytes in
the database" — do not accept it and do not dismiss it. Run the five-step
method (full detail and mechanism catalog in
[references/method.md](references/method.md)):

1. **Enumerate mechanisms** that could produce the number — one analysis (or
   one subagent) per candidate mechanism.
2. **Bound each with schema/config math** — discard what arithmetic rules
   out before touching any system.
3. **Measure DELTAS, not absolutes** — snapshot sizes around ONE bounded
   ingest per source; derive bytes-per-unit. Never attribute from absolute
   sizes on a live system.
4. **Extrapolate via cardinality formulas** with explicit sensitivity knobs
   (retention, replication, growth) — `scripts/cost_model.py` does this
   deterministically.
5. **Verify where the bytes actually live** — often object storage or
   version retention, not the database the client named.

## Hypothesis-first framing

Never start by pulling sizes. Write the candidate-mechanism list *first*,
with a one-line "what would have to be true" per hypothesis, and bound each
one on paper (steps 1–2). The measurements you then request are chosen to
**discriminate between surviving hypotheses**, not to "go look at the
database" — that ordering is what keeps the investigation cheap and the
report defensible.

## Workflow: measurements file → cost_model.py → report

1. Enumerate + bound (method steps 1–2); keep the discarded bounds for the
   report.
2. For each surviving source, run the bounded-ingest delta protocol using
   the read-only queries in
   [references/measurement-snippets.md](references/measurement-snippets.md).
   Record every snapshot exactly: timestamp, query, raw output.
3. Transcribe the deltas into a measurements file — copy
   [templates/measurements.toml.example](templates/measurements.toml.example)
   and replace the synthetic numbers.
4. Run the calculator (deterministic, stdlib-only, **no network or database
   access** — measurements are inputs, never fetched):

   ```bash
   python3 scripts/cost_model.py --self-test        # verify arithmetic first
   python3 scripts/cost_model.py \
     --measurements measurements.toml \
     --config engagement.toml                        # optional: client slug in header
   # -> projection.json (machine-readable, sort_keys, rerun-byte-identical)
   # -> cost-forensics.md (MEASURED vs EXTRAPOLATED report tables)
   ```

   Knobs (`retention_versions`, `replication_factor`,
   `growth_rate_per_period`, `periods`) live in the measurements file;
   `--sens-pct` / `--sens-steps` control the sensitivity sweep.
5. Verify where the bytes live (method step 5 checklist) before publishing;
   the projection must reconcile with the observed locations.

## Hand-off runbook (consultant has no direct access)

When you cannot touch the client's systems, the measurement step becomes a
runbook the client's team executes:

1. **Assemble the runbook** from the snippets file: exact read-only
   commands with placeholders already substituted, ordered
   *before-snapshot → bounded ingest → after-snapshot* per source, each
   followed by an empty record-exactly block (timestamp / command /
   raw_output) for the operator to fill.
2. The client's team runs it during a quiet window and returns **raw
   outputs, not summaries** — pasted verbatim into the record blocks.
3. You transcribe the raw outputs into the measurements file yourself, and
   commit the returned record blocks to the analysis repo as the audit
   appendix — they are what makes every MEASURED number traceable.
4. If a returned delta is nonpositive or implausible for the unit count,
   request a re-run with a note about what to watch (concurrent vacuum,
   lifecycle rules). Never "fix" a measurement by hand — `cost_model.py`
   rejects nonpositive deltas by design.

## Reporting rules

State **measured vs extrapolated** explicitly, and quote every projection
with its sensitivity range — the generated `cost-forensics.md` already
separates the MEASURED table from the EXTRAPOLATED sections and prints the
range next to the headline; preserve that separation in anything you derive
from it. Full rules in [references/method.md](references/method.md).
