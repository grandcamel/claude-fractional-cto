# Competitive scan contract (stage 5, tier 1)

The scan tier exists to gather **verifiable market facts** that the scoring
tier and the ranking tool can consume mechanically. Its two failure modes —
padded manifests full of unverifiable names, and scores smuggled in as
"facts" — are both validator- or checker-enforced away.

## Facts, not scores (binding)

Scan researchers **never assign 1–5 numbers**. They report who competes,
how those competitors price, how crowded and how funded the space is, and a
market-size proxy. Judgment happens later, in the scoring tier, against
rubrics; crowding and build-state are banded by the tool, not by anyone's
prose.

Per-product scan file: `competitive/<PRD-nn>.md` — prose sections
(competitors, pricing landscape, crowding, market proxy, search coverage)
ending with **one** fenced `scan-manifest` JSON block. Scan each product
independently; findings must not bleed between manifests.

## Hard rules (the ranking tool parses the manifest)

- **Named competitors:** credible and verifiably real (fetched page or
  equivalent), **capped at 10**. If you hit the cap, say so in prose — do
  not silently truncate or pad.
- **Top profiles:** at most **5**, each with pricing taken from the vendor
  page, or from a dated secondary source **≤ 12 months old**; anything else
  is `pricing_source: "not-public"`. Never launder an undated blog number
  into a price.
- **Incumbency band:** the highest credible band present among named
  competitors — `none | seed-indie | funded-gt5m | growth-gt50m |
  big-platform` (`none` when zero named).
- **Citations:** every fact carries a URL + accessed date.
- **Fetch failures:** recorded in the manifest's `fetch_failures`, never
  papered over. A placeholder-status claim beats a fabricated citation.

## scan-manifest block schema

~~~json
{
  "product_id": "PRD-07",
  "named_competitors": [
    {"name": "...", "url": "https://...", "accessed": "2026-07-05"}
  ],
  "top_profiles": [
    {"name": "...", "url": "...", "pricing": "$49/mo per seat (Pro)",
     "pricing_source": "vendor-page|secondary-dated|not-public",
     "funding": "...", "positioning": "...", "accessed": "2026-07-05"}
  ],
  "incumbency_band": "none|seed-indie|funded-gt5m|growth-gt50m|big-platform",
  "market_size_proxy": {"value": "...", "source_url": "...", "accessed": "..."},
  "search_coverage": ["queries actually run"],
  "fetch_failures": []
}
~~~

A malformed or missing manifest is a `product_rank.py` validator failure —
the ranking run refuses to write outputs.

## Claim verification (tier 1.5 — BEFORE any scoring)

An **independent claim-checker** (not the scan authors) re-fetches:

- **≥ 25 %** of the named-competitor and pricing claims overall,
- **stratified so every scan file gets at least 2 claims checked**,
- prioritizing (a) pricing figures, (b) the competitors that determine the
  `incumbency_band`, (c) market-size proxies — these are the claims that
  move the ranking.

A claim **fails** when the cited URL does not support it, the competitor is
not credibly real, pricing is misquoted or undated, or the manifest
misstates what the prose found. The checker writes
`competitive/verification.md` (what was checked, per-claim pass/fail,
per-file verdict).

## One bounded re-research round

Scans with failed claims get exactly **one** re-research round, and it
happens **before scoring** — never after, so scores are only ever assigned
against verified facts. The re-researcher fixes exactly the named defects,
re-verifies every claim it keeps, and **drops claims it cannot re-source**:

> A smaller honest manifest beats a padded one.

Anything still failing after the round is down-weighted by the scorers
(verification.md is required scorer reading) — it is never silently
laundered into a score.
