---
name: client-workspace
description: Scaffold and police a per-engagement analysis workspace for fractional-CTO work. Use when starting a new engagement, setting up an analysis workspace, scaffolding engagement.toml, wrapping client repos, or checking client-repo hygiene ("new engagement", "set up analysis workspace", "client repo hygiene", "byte-clean", "engagement scaffold", "wrap client repos").
---

# client-workspace

Every fractional-cto tool reads one `engagement.toml` at the root of a
dedicated **analysis repo**. This skill creates that workspace on day 0 and
enforces the one non-negotiable rule for the rest of the engagement:

> **Client repos stay byte-clean.** Consultants never commit to client
> repos. Every artifact — configs, dashboards, intermediates, notes — lives
> in the analysis repo. Repo-local scratch that must not travel goes in the
> client clone's `.git/info/exclude`, never its `.gitignore`.

## Day 0 — scaffold the workspace

```bash
python3 scripts/scaffold_workspace.py \
  --root ~/engagements/acme-analysis \
  --client acme \
  --repo acme-app=acme-app:acme/acme-app \
  --repo acme-worker=acme-worker:acme/acme-worker
```

This git-initializes the analysis repo and creates:

- `engagement.toml` — derived from the plugin's `engagement.toml.example`
  with the client and repos substituted; all methodology knobs
  (`[canonical]`, `[churn]`, `[dirs]`) keep their documented defaults.
  Re-runs never clobber an existing `engagement.toml`.
- `.gitignore` — ignores the product-repo clone dirs, `*.db`,
  `docs/tools/velocity/` intermediates, and `recon/raw/`.
- `docs/tools/` and `docs/orchestration/` (kept with `.gitkeep`).
- `RECONCILIATION.md` — methodology stub: canonical selector, placeholder
  cutoff to verify, and the "reproduce old numbers before replacing them"
  rule.

Then **clone each client repo INTO the workspace** at the path named in
`engagement.toml` (the scaffold's `.gitignore` already covers them):

```bash
cd ~/engagements/acme-analysis
git clone https://github.com/acme/acme-app.git acme-app
git clone https://github.com/acme/acme-worker.git acme-worker
```

Review `engagement.toml` before running any tool — especially
`[canonical].placeholder_cutoff` — and record the locked methodology in
`RECONCILIATION.md`.

## Byte-clean audit

```bash
python3 scripts/byte_clean_audit.py            # nearest engagement.toml
python3 scripts/byte_clean_audit.py --config path/to/engagement.toml
```

For every repo in `engagement.toml` it verifies (1) `git status
--porcelain` is empty and (2) there are no local-only commits ahead of
`origin/<default_branch>`. Prints PASS/VIOLATION per repo with details and
exits nonzero on any violation.

Run it:

- **routinely** (end of each working session), and
- **always before any sync with the client** (pushing deliverables,
  screen-sharing, granting repo access back).

## Workspace discipline

- **Generators are versioned, never scratch.** Any script that produces a
  published number or dashboard lives in `docs/tools/` inside the analysis
  repo — not in a temp dir, not in the client clone.
- **Commit after each verified workstream.** When a stage's outputs are
  verified (tests/validators green, numbers reconciled), commit the analysis
  repo so every published figure has a reproducible commit behind it.
- **Reconcile before republishing.** If a rerun disagrees with a published
  number, reproduce the old number first, then log the delta and its cause
  in `RECONCILIATION.md`.

## Client-facing deliverables

Raw work-product never goes to the client directly. Curate into a separate
private client-docs repo using the scrub checklist and update procedure in
[references/client-docs-repo.md](references/client-docs-repo.md).
