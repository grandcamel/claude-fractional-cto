<!--
  Velocity-baseline report skeleton (velocity-baseline skill).
  Copy into the engagement analysis repo and fill in. Everything in
  {{double braces}} is a placeholder. The MANDATORY CAVEATS block below MUST
  be preserved, verbatim and un-buried, in ANY client-facing derivative of
  this report — a number without its caveat is a misquote.
-->

# Measuring Feature Complexity & Week-to-Week Velocity from Git History Alone

**Client:** {{client}} · **Date:** {{date}} · **Analysis ref:** origin/{{default_branch}} @ {{head_sha}}
**Spine commit:** {{spine_commit}} · **Methodology commit:** {{methodology_commit}}

## 1. Executive summary

- Portfolio Durable Delivery Rate (DDR): {{ddr}} — churn-waste share: {{waste}} (see mandatory caveats before quoting either).
- {{headline_finding_2}}
- {{headline_finding_3}}

## 2. Why standard velocity measurement fails on this portfolio

<!-- No story points, no consistent PR discipline, mixed human/AI authorship,
     bulk scaffolding commits, generated-file churn. Explain what breaks. -->

## 3. Family 1 — Churn-quality and provenance metrics

<!-- Tier-1 spine arithmetic: weekly ins/dels, net, churn intensity,
     Nagappan-Ball relative-churn family (M5 churn/net, M7 churned/deleted).
     What each signals; what it cannot claim on its own. -->

## 4. Family 2 — Survival-adjusted output (the durable-vs-churn separator)

<!-- Tier-2 blame-at-ref line survival -> DDR + churn-waste. Definition,
     provenance semantics (line attributed to the week of last touch),
     right-censoring. This is the headline metric family. -->

## 5. Family 3 — Retroactive formal sizing

<!-- Effort calibration from reference subsystems: durable-LOC/week unit,
     XS-XL bands, holdout blind pricing, widening rule. -->

## 6. Forecast evidence: what's solid, what's contested, what's missing

<!-- Every effect size used for forecasting must be admitted through a
     dedicated verification pass first (see mandatory caveat (c) and the
     refuted-claims registry schema shipped with this skill). -->

## 7. The baseline measurement plan

### Tier 0 — Per-week manifests (already computed)
### Tier 1 — Direct from the commit spine (hours of work)
### Tier 2 — Line-survival tracking (the headline metric)
### Tier 3 — Feature-level sizing
### Presentation frame (client-facing)

<!-- Goodhart-paired presentation: never show a throughput series without its
     waste series alongside. -->

## 8. Forecasting approach (baseline → effect sizes → scenarios)

<!-- Baseline first; multipliers only from admitted effect sizes; scenarios
     as intervals, widened per the calibration holdout rule. -->

---

## MANDATORY CAVEATS — preserve in any client-facing use

> **(a) Churn-waste is GROSS non-survival — an upper bound on true rework.**
> A line "dies" when any later commit touches it. Deliberate relocations and
> refactor moves are counted as deaths absent AST-level correction; published
> research puts that inflation at roughly 26%. Never present churn-waste as
> "wasted effort" without this qualifier.
>
> **(b) Young-repo DDR is age-confounded and right-censored.** Recent code
> has not had time to die, so young repositories (and recent weeks anywhere)
> look artificially durable. Cross-repo DDR comparisons must state repo age;
> recent-week DDR is a lower-bound-of-waste, not a quality score.
>
> **(c) Forecast effect-size multipliers must NOT be presented until a
> dedicated verification pass admits them.** Vendor-reported productivity
> multipliers, survey self-reports, and unreplicated single studies stay in
> the refuted-claims registry (status: placeholder or refuted) until
> independently verified. Quote only admitted intervals, with their votes.
>
> **(d) Every number must cite the spine + methodology commit.** A DDR or
> effort figure is only reproducible against a pinned commit spine and a
> pinned methodology version. Quote both hashes next to any headline number.

---

## Appendix A — Confirmed findings (with verification votes)

<!-- One row per admitted claim: claim, source chain, votes, where verified,
     effect interval. -->

## Appendix B — Refuted claims — do NOT cite

<!-- The registry itself lives in the PRIVATE engagement overlay and must
     never be committed to a public repository. It validates against
     templates/refuted-claims-schema.json in this skill. List here only the
     short labels of refuted claims so a reader knows what NOT to quote. -->

## Appendix C — Caveat clusters

<!-- Condensed caveats from synthesis, grouped: measurement validity,
     censoring/age effects, provenance ambiguity, forecast uncertainty. -->

## Appendix D — Open questions (next research increments)

## Sources

<!-- Numbered; only sources actually cited above. -->
