# Scoring and ranking (stage 5, tier 2)

## One scorer per dimension — why

Each LLM-scored dimension (`revenue`, `moat`, `founder`, `synergy`) is
scored by **one agent across ALL products**, never one agent per product.
A per-product scorer produces scores that are only calibrated against that
product's own context; a per-dimension scorer sees the whole field and is
**cross-comparable by construction** — a 4 means the same thing on every
row because the same judge assigned every 4. This is the single cheapest
structural defense against calibration drift; keep it even when the catalog
is large (a slow scorer beats an incomparable one).

## Rubric-anchor rule (validator-enforced)

Every score row in `scores/<dim>.tsv` carries:

- `score` — integer 1–5,
- `rubric_anchor` — the **verbatim** anchor label for that dimension and
  score value (the validator string-compares; paraphrases fail),
- `rationale` — ≤ 200 chars,
- `evidence_refs` — **non-empty**, `;`-separated refs (scan-file anchors,
  catalog fields, repo paths).

Every catalog product appears exactly once per file. Default anchors ship
in `product_rank.py` (`DEFAULT_RUBRICS`); engagements override them with
`--rubrics <json>` — but whatever the anchors are, the invoked one must be
quoted verbatim. An unanchored or evidence-free row is a hard validator
failure: the run writes nothing.

## Tool-banded vs LLM-scored (the split is the point)

Two dimensions are **computed by the tool from facts, never LLM-scored**:

- **s_ttfd** from the catalog's `ttfd_wk_p50` (which is itself
  deterministic arithmetic over the gap register — see `product_ttfd.py`):
  ≤ 2 wk → 5; ≤ 6 → 4; ≤ 12 → 3; ≤ 26 → 2; > 26 → 1.
- **s_density** from the scan manifest (n = `named_competitors` count,
  band = `incumbency_band`):

  | n \ band | none / seed-indie | funded-gt5m | growth-gt50m | big-platform |
  |---|---|---|---|---|
  | < 3  | 5 | 4 | 3 | 2 |
  | 3–5  | 4 | 3 | 3 | 2 |
  | ≥ 6  | 3 | 2 | 2 | 1 |

Anything a tool can band from a verified fact should never be an LLM
judgment: it removes two whole dimensions from the calibration-drift
surface and makes them re-derivable by a reviewer with a calculator.

### Dimension-leakage trap

The classic contamination: **build-state reasoning inside revenue (or
moat) rationales** — "scored 2 because it isn't built yet" double-counts
what `s_ttfd` already measures; "crowded space" inside a revenue rationale
double-counts `s_density`. Scorer prompts must say so explicitly, and the
rubric-consistency review lens checks rationales for exactly this leak.
A leaked rationale is a finding even when the score happens to be right.

## Composite + ranking arithmetic (deterministic)

- Weights are **config-locked defaults, CLI-overridable** (`--weights
  key=val,...` or a weights JSON). They must be exact to 3 decimals and
  sum to exactly 1.000 — the tool converts to **integer millis** and all
  composite arithmetic is integer (`composite_milli = Σ w_milli[d] ×
  s[d]`); no float accumulation, so two runs are byte-identical.
- Rank ties break **composite desc, then product_id asc**.
- Default weights: revenue .25 · ttfd .25 · density .15 · moat .15 ·
  founder .10 · synergy .10.

## Anchor-override rule

The engagement's incumbent-anchor product (`--anchor PRD-nn`) is the
default #1 recommendation. A challenger displaces it **only if BOTH**:

1. `composite ≥ K × anchor composite` (K = `--override-factor`, default
   1.10; integer-milli comparison `c·1000 ≥ a·K_milli`), **and**
2. its `s_ttfd ≥ the anchor's s_ttfd` (a challenger that ships later than
   the anchor never overrides on composite alone).

The matrix marks the anchor row `anchor` and any qualifying challenger
`override`; the summary states `anchor-holds` / `overturned` explicitly
either way, and RANKING.md must show the arithmetic.

## Gate P2 levers (cheap by design)

- **Weight sensitivity:** re-run `product_rank.py --weights ...` — seconds,
  no re-research, byte-identical determinism means diffs are meaningful.
- **approved_rank:** a user-writable matrix column. The user may pin 1–5 at
  the gate to fix the deep-dive set; tool re-runs **carry existing values
  over and never clobber them**. The deep-dive reader prefers
  `approved_rank` over computed rank when any cell is filled.
- **Deep-dive is post-approval only:** it runs via a fresh workflow call
  with `{startAtPhase: 5}` after Gate P2 — never in the same run that
  produced the ranking. Gate P3 (after the deep-dive deliverable) is soft:
  normal review, no hard stop.
