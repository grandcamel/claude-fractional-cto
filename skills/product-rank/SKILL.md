---
name: product-rank
description: Decompose a portfolio into sellable product candidates and rank them competitively. Use when asked for product decomposition, a product catalog from a gap register, competitive ranking, time to first dollar (TTFD), which product to build first, a market scan, or a build-first recommendation grounded in a component registry and gap register.
---

# product-rank

Two gated stages that turn spec-gap-invest outputs into a defensible
"build this first" answer:

- **Stage 4 (product catalog):** parallel miners over-generate candidate
  rows (shard TSVs, `TMP-<shard>-<nn>` ids) under code-evidence primacy,
  including one **latent miner** for descoped/spec-only assets; a single
  registrar dedupes/merges/splits (every decision logged in
  `merge-decisions.md`), mints `PRD-<nn>` ids ONCE (holes are never
  renumbered), fills TTFD via tool, and must leave both validators at
  exit 0. Buyer must be a nameable persona — generic segments are a
  validator violation. Ends at **hard Gate P1**.
- **Stage 5 (competitive ranking):** scan researchers produce FACTS not
  scores (cited manifests); an independent claim-checker re-fetches ≥ 25 %
  of claims with one bounded re-research round BEFORE scoring; LLM-scored
  dimensions use one scorer per dimension across all products; ttfd/density
  are tool-banded, never LLM-scored; deterministic ranking with an
  anchor-override rule. Ends at **hard Gate P2**; the top-5 deep dive runs
  only via a `{startAtPhase: 5}` relaunch after approval, ending at **soft
  Gate P3**.

## Wiring / prerequisites

Requires the **spec-gap-invest** skill's outputs and code:

| input | produced by | consumed for |
|---|---|---|
| component registry JSON | spec-gap-invest | `component_ids` FK + `registry:` evidence |
| gap register TSV (calibrated efforts + deps DAG) | spec-gap-invest | TTFD closure + scheduling |
| `spec-gap-invest/scripts/investment_model.py` | spec-gap-invest | `schedule()` / `toposort_check()` imported by path |

`product_ttfd.py` loads the scheduling engine from the sibling skill by
path and exits with a clear error if it is absent — install/complete the
spec-gap-invest skill first. Repo names/paths for evidence-on-disk checks
come from the engagement's `engagement.toml` (`--config`).

## Tools (stdlib-only, deterministic; all have `--self-test`)

| script | role |
|---|---|
| `scripts/product_catalog_check.py <catalog.tsv> --registry <registry.json> --config <engagement.toml> [--schema <schema.json>] [--pre-ttfd] [--min 15] [--max 30]` | 16-column catalog validator: enums/token patterns (data-driven via `--schema`), unique PRD ids, component FK, evidence on-disk checks (`<repo>:`/`registry:`/`doc:`), buyer-persona denylist, row band, ttfd-column rules |
| `scripts/product_ttfd.py <catalog.tsv> <gap-register.tsv> (--fill\|--check\|--explain PRD-nn) [--streams 2] [--fallback-band 2.0,4.0]` | deterministic TTFD: closure of open gaps, descoped own-components at the fallback band (flagged), DAG schedule via the imported engine; empty closure = 0 = sellable today |
| `scripts/product_rank.py <catalog.tsv> <scores_dir> <competitive_dir> --anchor PRD-nn [--override-factor 1.10] [--weights ...] [--rubrics ...] [--self-check]` | validates score TSVs (verbatim rubric anchors + non-empty evidence_refs) and scan manifests BEFORE writing; tool-bands ttfd/density; integer-milli composite + rank + anchor-override; approved_rank carried over, never clobbered; writes `ranking-matrix.tsv` + `ranking-summary.json` |

Determinism discipline everywhere: integer-milli composite arithmetic,
sorted iteration, `sort_keys` JSON, no RNG/wall-clock — two cold runs are
byte-identical (`product_rank.py --self-check` proves it per run).

## Run order

1. Copy `templates/stage4-products.template.js` into the engagement's
   workflow dir, fill every `{{PLACEHOLDER}}` (paths, miner slices, known
   traps, monetization facts, schema JSON), run it. Present Gate P1, END
   TURN, wait for approval.
2. Copy `templates/stage5-market.template.js`, fill placeholders (anchor
   product name, override factor, scorer context slots, GTM variants), run
   it. Present Gate P2 (weight re-runs and user-pinned `approved_rank` are
   the cheap levers), END TURN.
3. After approval, relaunch the stage-5 workflow with
   `{startAtPhase: 5}` for the top-5 deep dive → soft Gate P3.

## References

- `references/scan-contract.md` — facts-not-scores rules, manifest schema,
  claim-verification quota, the one bounded re-research round.
- `references/scoring-and-ranking.md` — one-scorer-per-dimension rationale,
  rubric-anchor rule, tool-banded vs LLM-scored split, anchor-override
  arithmetic, gate levers, the dimension-leakage trap.
