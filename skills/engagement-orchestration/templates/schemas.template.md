# Schemas — StructuredOutput contracts, register columns, rubric anchors

*Binding for every agent in every stage. The workflow scripts embed matching
JSON Schemas; this file is the human-readable contract and the tie-breaker if
a script and an agent disagree.*

## Universal StructuredOutput rules

1. **≤ 2KB.** Every agent's StructuredOutput reply must be at most 2,000
   bytes: counts, file paths, IDs, and at most 5 short findings. Document
   bodies, tables, and evidence lists go to the artifact files named in the
   prompt — never into StructuredOutput. (Output-cap overruns are a known
   failure mode that has forced entire multi-agent fan-outs to be re-run.)
2. One valid JSON object, nothing else. No prose before/after the closing
   brace. No XML tool-call tags inside string values.
3. Build the full object first, then emit once. If rejected for a schema
   reason, fix the named property and resend ONCE.

## Per-stage StructuredOutput contracts

{{OUTPUT_CONTRACTS}}

<!-- OVERLAY SLOT (OUTPUT_CONTRACTS): one line per agent role — the reply
     shape `{field, field, ...}` with types and item caps, mirroring the
     JSON Schemas embedded in the workflow scripts. Reuse shapes across
     stages where roles repeat (reviewer/fixer especially). Private
     per-engagement overlay. -->

## Register column specs (canonical TSV artifacts)

{{REGISTER_COLUMN_SPEC}}

<!-- OVERLAY SLOT (REGISTER_COLUMN_SPEC): a numbered column table per
     canonical register: column name + validation rule. Keep these
     validator-enforceable patterns:
     - FK columns name their target file ("must exist in <registry>")
     - exactly-once coverage over the ID universe (descoped/excluded rows
       included, so absence is an audited state, not an oversight)
     - cell-escaping rules for list-valued cells (separator forbidden
       inside entries; every referenced path must exist on disk)
     - ordinal sanity (e.g. p90 >= p50), enums spelled out, length caps
     Private per-engagement overlay. -->

## Tool contracts

{{TOOL_CONTRACTS}}

<!-- OVERLAY SLOT (TOOL_CONTRACTS): one entry per stage-built validator or
     engine: exact usage line, EVERY violation class it must catch (nonzero
     exit + printed violation list), fixture location (one deliberate
     instance of each violation class + a clean set), and `--self-test`
     behavior (asserts every planted class is caught and the clean set
     passes). Private per-engagement overlay. -->

## Rubric anchors (LLM-scored dimensions only)

{{RUBRIC_ANCHORS}}

<!-- OVERLAY SLOT (RUBRIC_ANCHORS): for every LLM-scored dimension, a 1-5
     anchor table; every score row must cite one anchor label VERBATIM
     (validator-enforced) so scores stay cross-comparable. Dimensions
     computable from recorded facts are TOOL-computed from those facts and
     never LLM-scored. Private per-engagement overlay. -->
