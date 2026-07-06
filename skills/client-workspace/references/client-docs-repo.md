# Client-docs repo: curated deliverables procedure

**Principle: raw work-product stays in consultant-only storage; clients
receive curated artifacts.** The analysis repo is the consultant's lab
notebook — it holds calibration constants, refuted hypotheses, internal
decision logs, and half-finished numbers. None of that ships. What ships is
a separate, curated repo.

## Setup

- Create a **separate private repo** (e.g. `<client>-docs`) shared with the
  client's stakeholders. It is not a fork, submodule, or subtree of the
  analysis repo — no shared history, so nothing internal can leak through
  `git log`.
- The analysis repo's `engagement.toml`, `RECONCILIATION.md`, and
  `docs/tools/` generators stay in the analysis repo only.
- Deliverables are **copied** into the client-docs repo after scrubbing —
  never symlinked, never `git mv`'d across repos.

## Scrub checklist (before every push)

Work through all of these on every candidate file; a single miss is a
confidentiality incident:

- [ ] **No internal rates or margins** — day rates, cost models, markup,
      internal effort estimates priced in currency.
- [ ] **No raw calibration constants** — holdout-widening factors, effort
      multipliers, seed values tied to internal experiments. Publish the
      calibrated *result* and its method, not the raw knobs.
- [ ] **No refuted-claims registry** — the internal ledger of claims that
      failed verification stays internal; deliverables state only verified
      findings.
- [ ] **No engagement-internal decision logs** — orchestration notes,
      agent transcripts, internal review threads.
- [ ] **No absolute local paths** — nothing matching `/Users/`, `/home/`,
      `C:\`; use repo-relative paths in all published docs.
- [ ] **No third-party-client names** — other engagements, other clients'
      repos, or anything cross-contaminating engagements.

## Update procedure

1. **Curate** — copy only the intended deliverables into the client-docs
   working tree; regenerate figures from committed generators so the
   numbers match the analysis repo's last verified state.
2. **Scrub-grep** — run a case-insensitive grep over the staging tree for
   your engagement's banned-token list (rates, internal codenames, other
   client names, `/Users/`, `/home/`). Keep the list in the *analysis* repo
   (it is itself confidential) and require an empty result:

   ```bash
   grep -riE -f ../analysis/scrub-tokens.txt . && echo "SCRUB FAIL" || echo "clean"
   ```

3. **Review the diff** — read `git diff --staged` in full before every
   push. Diffs are small if you curate per-deliverable; if the diff is too
   big to read, the batch is too big to ship.
4. **Push** — only after 2 and 3 pass. Tag deliverable milestones so the
   client can reference a stable version.

## What belongs where

| Artifact | Analysis repo | Client-docs repo |
|---|---|---|
| Generators / tools (`docs/tools/`) | yes | no |
| `engagement.toml`, `RECONCILIATION.md` | yes | no |
| Calibration constants, seeds, holdout data | yes | no |
| Refuted-claims registry, decision logs | yes | no |
| Final reports, dashboards (rendered) | yes (source of truth) | curated copy |
| Executive summaries, scorecards | yes (draft) | curated copy |
