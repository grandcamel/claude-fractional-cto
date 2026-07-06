# Schemas — registry, register, claims, weekly records, engine output

Machine contracts for the spec→gap→invest pipeline. When instantiating the
templates, copy the relevant sections into the engagement's own
`schemas.md` (engagement-orchestration package) and fill the overlay slots.

## Component registry (Stage-1 output)

`component-registry.json` — the FK universe for everything downstream:

```json
{
  "version": 1,
  "components": [
    {
      "id": "L3-GRA-01",
      "name": "short human name",
      "layer": 3,
      "platform": "core-api",
      "variant": "A|B|both",
      "status": "specced|descoped",
      "sizing_choice": "what gets built at the locked target scale",
      "aspirational_counterpart": "what the source diagram shows",
      "spec_anchor": "sections/S2-core-domain.md#heading-slug",
      "descope_rationale": "REQUIRED iff status=descoped",
      "scale_trigger": "REQUIRED iff sizing_choice is not the platform-native default"
    }
  ]
}
```

- Sorted by `id`; IDs `L<layer>-<AREA>-<nn>`, minted once by the reconciler,
  never renumbered (exclusions leave holes).
- Optional top-level keys drive the validator's data-driven enums:
  - `"variants"`: allowed variant tags (default `["A", "B", "both"]`)
  - `"phase_hints"`: allowed phase hints (default `["p1", "p2", "p3"]`)
  - `"maturity_item_range"`: `[lo, hi]` for `maturity_items` (default `[1, 20]`)
- Valid `platform` values are exactly the platform tags present in
  `components` (nothing hardcoded in the validator).

### Component-manifest block

Each spec section file ends with a fenced code block tagged
`component-manifest` containing the JSON **array** of the entries above for
the components that section owns. The assembler concatenates these into the
registry. Prose without a manifest entry does not exist.

## gap-register.tsv (Stage-2 canonical; JSON twin is derived)

Tab-separated, header row, one row per registry component (exactly-once
coverage, descoped included). Cells contain no tabs/newlines.

| # | column | rule |
|---|---|---|
| 1 | `gap_id` | `GAP-<component_id>` |
| 2 | `component_id` | FK → registry id (validator-enforced) |
| 3 | `layer` | integer, must match registry |
| 4 | `platform` | must match registry |
| 5 | `variant` | allowed variant tag, must match registry |
| 6 | `status` | `met\|partial\|absent\|descoped` (descoped iff registry status=descoped) |
| 7 | `spec_ref` | spec anchor, e.g. `sections/S2-core-domain.md#graph` |
| 8 | `evidence` | see escaping rule below |
| 9 | `evidence_note` | ≤200 chars, plain prose |
| 10 | `scope_class` | `XS\|S\|M\|L\|XL`; blank until the estimator phase; REQUIRED once the row is priced |
| 11 | `effort_wk_p50` | number; blank until estimator; blank forever iff status=met/descoped |
| 12 | `effort_wk_p90` | number ≥ p50; blank iff p50 blank |
| 13 | `basis` | named analogy, e.g. `analog:<reference-subsystem>@0.6x` (estimator only) |
| 14 | `deps` | comma-separated gap_ids; must form a DAG (validator-enforced) |
| 15 | `maturity_items` | comma-separated integers within `maturity_item_range` |
| 16 | `phase_hint` | allowed phase hint (build-order) |
| 17 | `commercial_weight` | 1–5 (5 = directly blocks the phase-1 commercial anchor) |

**Evidence-cell escaping rule (validator-enforced):** the cell is a
`;`-separated list of entries. Each entry is `repo:path[:symbol]` (repo must
be a `[[repos]]` name in engagement.toml; the path must exist on disk under
that repo's configured root) or, for absent capability,
`absent:<search terms used>`. `;` is forbidden inside an entry. Empty
evidence is allowed only on descoped rows.

**Validator:** `scripts/gap_register_check.py <register.tsv> --registry
<registry.json> [--config engagement.toml]`; `--self-test` runs against the
planted-violation fixture in `fixtures/` (one deliberate instance of every
violation class + a clean subset). Violation classes: `schema`, `fk`,
`coverage`, `evidence-path`, `escaping`, `deps-cycle`, `effort-p90-lt-p50`,
`maturity-range`.

## Effect-size claims (Stage-3 Track A output)

Schema = the velocity-baseline skill's refuted-claims registry:
`skills/velocity-baseline/templates/refuted-claims-schema.json`
(`{"claims": [{claim, source_chain, status: admitted|refuted|placeholder,
votes: {for, against, abstain}, verified_where, effect_interval: {low, high,
unit}, notes}]}`). The registry INSTANCE is engagement content — private
overlay only.

Engine consumption rules:

- Only `status="admitted"` claims can drive magnitudes; refuted claims are
  excluded entirely; placeholder claims may only drive placeholder-labeled
  fallbacks.
- A magnitude is read ONLY from `effect_interval.low/high` and only when
  `effect_interval.unit` is registered in the engine's `ENGINE_INTERVALS`
  registry (unit → channel: churn | slowdown | speedup). Prose is never
  scraped. Admitted claims with unregistered units are direction-only and
  surface in `confidence.unregistered_admitted_units`.

## maturity-items.json (Stage-3 Track B output)

```json
{
  "version": 1,
  "items": [
    {
      "id": 1,
      "name": "short item name",
      "phase": "P1|P2|P3|P4|X",
      "lever": "architecture|devops-sre|agentic-workflow|...",
      "scope_class": "S",
      "effort_wk_p50": 1.0,
      "effort_wk_p90": 2.0,
      "basis": "analog:<reference>@1x",
      "affected_gaps": ["GAP-..."],
      "w_reduction_channel": "how this item reclaims churn-waste"
    }
  ]
}
```

The engine requires `id`, and uses `phase`, `lever`, `effort_wk_p50/p90`;
items missing efforts run at the placeholder band (1.0/2.0 wk) and taint the
base case's placeholder flag.

## Weekly records (engine input; produced by the velocity-baseline skill)

`tier1_weekly.json` shape — a JSON list of per-repo ISO-week records:

```json
[
  {"repo": "acme-app", "week": "2026-W01", "ins": 1234, "dels": 210,
   "commits": 9}
]
```

Required: `repo`, `week` (`YYYY-Www`), `ins`. Optional: `dels` (enables the
churn-waste proxy for repos without measured waste), `commits`. Extra keys
are ignored. Optionally pass `--waste waste.json` (`{repo: churn_waste}`,
e.g. copied from velocity-baseline `results.json` `churn_waste_share`) to
pin measured waste; other repos fall back to the clamped dels/ins proxy.

## scenario-fan.json (engine output)

Top-level keys: `version`, `generated_by`, `seed`, `params`, `baseline`
(per-repo waste + basis, mean weekly ins, portfolio mean weekly durable LOC,
start week/date), `confidence` (claims_mode, all_placeholder, per-channel
source + magnitude basis, unregistered units, refuted count, the placeholder
label), `scenarios` (`no-investment` and `maturity-investment` per variant,
the latter with a nested `bull` block; each block: confidence_label,
placeholder flag, gaps_scheduled, `cumulative_durable_loc` p10/p50/p90 fan
arrays, `gap_closure` quantiles + dates, maturity_complete_wk), `extension`
(long-horizon crossover week, steady-state run-rates, uplift), `warnings`.
Serialized `sort_keys`, rounded floats, no wall-clock — byte-identical
across runs.

## Public engine API (frozen)

`scripts/investment_model.py` exposes, for import-by-path by downstream
skills (product decomposition / TTFD):

```python
toposort_check(tasks)
schedule(tasks, efforts, rate_fn, start_week, streams=2, cap=260)
```

`tasks`: list of `{id, deps: set, priority: tuple}`; `efforts`: `{id:
effort_weeks}`; `rate_fn(week) -> progress per stream`. Returns
`(completed: {id: fractional_week}, makespan_or_None)`. Do not change these
signatures; extend with new functions. `SCOPE_FALLBACK[""] == (2.0, 4.0)` is
the published blank-scope effort band downstream tools may quote.
