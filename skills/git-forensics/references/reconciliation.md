# Reconciliation discipline

Never publish a commit count, churn figure, or "active weeks" number that
cannot be reproduced from the canonical spine. When numbers about the same
codebase have been published before (by you, by the client, by a previous
consultant), reconcile before you overwrite.

## The canonical selector

Locked in `engagement.toml [canonical]` on day 1 and used by every tool:

- `origin/<default_branch>` — the *remote-tracking* ref, never a local
  branch that may be ahead/behind
- `--no-merges` (unless the engagement deliberately counts merges —
  then say so everywhere)
- `date_field` bucketing (author or committer date, in the recorded
  timezone), ISO weeks Mon–Sun
- `placeholder_cutoff` — scaffolding generators stamp epoch-ish or
  template dates; commits dated before the cutoff are excluded from the
  spine and logged to `commit_stats_excluded.tsv` so the exclusion is
  auditable, not silent

## Before publishing any count

1. **Reproduce the old numbers exactly.** For every previously published
   figure, find the flags + ref + fetch date that regenerate it *to the
   digit* (`git rev-list --count` with/without `--no-merges`, old head SHA,
   placeholder included/excluded). If you cannot reproduce a figure, you do
   not yet understand it — do not replace it.
2. **Write the old→new delta table** to `RECONCILIATION.md` in the analysis
   repo. One row per published figure: where it was published, the exact
   command that reproduces it, the new canonical number, and the delta
   explained term by term (merges counted, head advanced by N commits,
   placeholder excluded, different date field/timezone rendering).
3. **Regenerate everything from the new spine.** After the table is written,
   re-run `gen_commit_stats.py` and rebuild every downstream artifact
   (dashboard, evolution doc, catalogs) from it. Never hand-patch a number
   in one artifact.

## Total-match rule

Every downstream artifact must **total-match the spine**: the dashboard's
per-repo totals, the evolution doc's stat lines, any catalog's counts must
equal `summary.json` exactly. `gen_dashboard.py --check` enforces this for
the dashboard; `assemble_evolution.py` re-derives stat lines from
`summary.json` + manifests instead of trusting agent output. If an artifact
needs a number the spine doesn't have, extend the spine — don't compute it
ad hoc.

## Known traps

- **Hosting-service "created" date ≠ history start.** A repo pushed with
  existing history predates its creation date on the hosting service —
  never infer project age from the service UI; use the spine's `first`.
- **Same repo, three different counts** is the normal starting condition:
  with-merges vs no-merges, old head vs new head, placeholder included vs
  excluded multiply into many plausible-looking figures. The delta table is
  what turns that from an embarrassment into an audit trail.
- **Timezone rendering** shifts first/last dates across a midnight boundary
  (a commit recorded at 00:30 +0000 renders as the previous day in a
  western zone). The spine keeps the recorded timezone; dashboards label
  any re-zoned view explicitly.
- **Fetch drift**: counts move whenever clones are re-fetched. Record the
  fetch date and head SHAs alongside any published figure.
