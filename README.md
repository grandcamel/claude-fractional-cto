# claude-fractional-cto

[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

Engagement-analysis skills for [Claude Code](https://claude.com/claude-code),
built for fractional CTOs and technical cofounders walking into startups with
large, fast-moving, often AI-generated codebases. In the first week you need
defensible answers: what actually exists, when it was really built, how much
of it survived, and what to ask the founders. These skills produce those
answers with deterministic, dependency-free tools driven by one
`engagement.toml` — so every number you publish is reproducible.

## Install

Inside Claude Code:

```
/plugin marketplace add grandcamel/claude-fractional-cto
/plugin install fractional-cto@claude-fractional-cto
```

### Prerequisites

- `git`
- `gh` CLI, authenticated (`gh auth status`) — used by the day-1 recon ladder
- Python 3.11+ (stdlib only; the tools install nothing)

## Quickstart

A typical first engagement week:

1. **Scaffold** (client-workspace) — create the analysis workspace:

   ```bash
   python3 skills/client-workspace/scripts/scaffold_workspace.py \
     --root ~/engagements/acme-analysis --client acme \
     --repo acme-app=acme-app:acme/acme-app
   ```

   Then clone the client repos *into* the workspace (they are gitignored
   there) and review `engagement.toml`.

2. **Probes** (startup-recon) — run the offline maturity probe battery
   against the clones for a maturity scorecard: tests, CI, migrations,
   secrets handling, deploy story.

3. **Recon** (startup-recon) — run the day-1 `gh` recon ladder for the recon
   brief and the founder-questions list.

4. **Spine** (git-forensics) — build the canonical commit spine
   (`origin/<default_branch> --no-merges`, author dates, placeholder cutoff)
   and lock the methodology in `RECONCILIATION.md`.

5. **Dashboard** (git-forensics) — generate the activity dashboard,
   evolution fan-out manifests, and the feature catalog.

6. **Velocity** (velocity-baseline) — compute the Durable Delivery Rate and
   churn-waste baseline from blame-at-HEAD survival, with calibrated efforts
   and the mandatory honesty caveats.

Throughout: run `byte_clean_audit.py` before every sync with the client, and
commit the analysis repo after each verified workstream.

## Skills

| Skill | What it does |
|---|---|
| `client-workspace` | Scaffolds the per-engagement analysis workspace + `engagement.toml`; enforces client-repo byte-cleanliness with an auditable PASS/VIOLATION gate |
| `startup-recon` | Day-1 `gh` recon ladder + offline maturity probe battery → recon brief, maturity scorecard, founder questions |
| `git-forensics` | Canonical commit spine + reconciliation discipline; activity dashboard, evolution fan-out manifests, feature-catalog rubric |
| `velocity-baseline` | Durable Delivery Rate / churn-waste from blame-at-HEAD survival, effort calibration with holdout widening, DDR dashboard with mandatory honesty caveats |
| `engagement-orchestration` | Handoff-package templates (HANDOFF, file-contract, schemas, RUN-LOG, workflow skeleton) for gated multi-session pipelines, with scaffold + lint tools |
| `plan-adversarial-review` | Three-round second-session plan review: premise verification against disk, design-gap catalog, fix-propagation checks, reconciled sign-off |
| `spec-gap-invest` | Target-spec extraction → validator-first gap register → deterministic investment model (block-bootstrap, panel-admitted effect sizes, PLACEHOLDER discipline) |
| `product-rank` | Product decomposition with deterministic time-to-first-dollar, verified competitive scans, and anchored composite ranking |
| `security-triage` | Day-1 defensive sweep: secrets, RLS/policy lint, auth-surface inventory, CI hygiene, dependency posture — scale-pinned findings |
| `schema-drift-audit` | Phantom table/function references, dead schema, generated-types drift, migration sprawl stats |
| `cost-forensics` | Delta-based storage/cost attribution: bounded-ingest measurements → unit economics → sensitivity-ranged projections |
| `delta-rebaseline` | Retainer mode: snapshot spine+velocity on a cadence, report honest deltas (matched-age caveats, config-digest discipline) |

## engagement.toml

One config at the analysis-repo root drives every tool (nearest one walking
upward from cwd, or `--config PATH`). Annotated reference — see
[engagement.toml.example](engagement.toml.example) for the full file:

```toml
client = "acme"          # short client slug; used in report headers
seed = 20260101          # RNG seed for any stochastic engine — pin it once

[[repos]]                # one entry per product repo under analysis
name = "acme-app"
path = "acme-app"        # relative to this file; the clone is gitignored
remote = "acme/acme-app" # owner/repo on the hosting service
default_branch = "main"
# color = "#58a6ff"      # optional dashboard override

[canonical]              # commit-spine methodology — lock on day 1
no_merges = true         # count origin/<default_branch> --no-merges
date_field = "author"    # bucket by author date (ISO weeks)
placeholder_cutoff = "2020-01-01"  # exclude scaffolding commits stamped
                                   # before this date

[churn]                  # which files are machine output (excluded from
generated_globs = [      # source-line metrics)
  "**/*.lock", "**/package-lock.json", "**/vendor/**",
]

[dirs]                   # where analysis artifacts live
tools = "docs/tools"
orchestration = "docs/orchestration"
```

## Design principles

- **Deterministic tools.** Stdlib-only Python, pinned seeds, canonical git
  selectors. Two runs on the same clone produce the same numbers.
- **Reconciliation before publication.** Methodology is locked in
  `RECONCILIATION.md` on day 1; when a rerun disagrees with a published
  figure, the old number is reproduced first so the delta has a named cause.
- **Gross-vs-organic honesty.** Velocity outputs carry mandatory caveats:
  gross output is not organic durable delivery, and unverified forecasts are
  labeled as such. No silently flattering numbers.
- **Client-repo byte-cleanliness.** Consultants never commit to client
  repos — enforced by an audit that fails loudly, not by convention.
- **Private overlays hold client facts.** Per-engagement data (names, repos,
  numbers, calibration) lives in private per-engagement overlays. This
  public repo never contains client facts; CI greps to keep it that way.

## License

[MIT](LICENSE) © 2026 grandcamel
