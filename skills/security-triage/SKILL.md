---
name: security-triage
description: >-
  Day-1 defensive security sweep of a client codebase -- authorized,
  read-only assessment producing findings for remediation. Use when asked
  for a security review of a client codebase, a day-1 security sweep, a
  secrets scan, an RLS audit, "is this codebase safe?", or a security
  posture assessment. Five probe groups (secrets, RLS/policy lint,
  auth-surface inventory, CI/workflow hygiene, dependency posture) emit
  masked findings.json + security-triage.md with severity, likelihood and
  concrete-scale proximity per finding.
---

# security-triage

Day-1 security sweep for a consulting engagement over a client's (often
AI-generated) codebase. Strictly defensive: everything is read-only over
the configured clones, every finding carries a remediation, and every
secret match is masked -- raw values never leave the scanner.

**Run AFTER startup-recon.** This skill DEEPENS the recon security probes:
the maturity scorecard counts `USING (true)` / bare `auth.uid()`
occurrences per repo; this skill turns those counts into file:line
findings and adds policy-, surface-, workflow- and dependency-level lint.
Do not re-run or re-implement the recon probes -- read
`recon/probes.json` first to know which repos deserve the deeper pass.

## Prerequisites

- An `engagement.toml` at the analysis-repo root (see
  `engagement.toml.example`; the `client-workspace` skill scaffolds one).
  Only `[[repos]]` `name` + `path` are needed -- no network, no gh.
- Python 3.11+ (stdlib only).

## Run

```sh
scripts/security_triage.py --config engagement.toml
```

Outputs (default `<engagement root>/security/`, override with `--out`):

- `findings.json` -- machine-readable findings + auth-surface inventory +
  dependency posture (deterministic ids and ordering; byte-identical
  across reruns on an unchanged tree)
- `security-triage.md` -- the human triage report (masked evidence only)

Exit 0 always -- it is a report, not a gate. Add `--fail-on high` (or
`med`/`low`) to exit 2 when findings at/above that severity exist, e.g.
for a CI ratchet after remediation starts.

## Probe groups (`--groups`, default all)

| Group | What it needs | Cost |
|---|---|---|
| `secrets` | working tree | fast; add `--history` for `git log -p` over the last `--history-cap` commits (default 200) -- **O(history), can be slow and noisy on big repos; raise the cap deliberately, not by default** |
| `rls` | tracked `.sql` (migrations + schema dumps) | fast |
| `auth` | serverless/edge function dirs + API route files | fast |
| `ci` | `.github/workflows/*.yml` | fast |
| `deps` | manifests + lockfiles | fast; `--run-audits` shells out to `npm audit` / `pip-audit` when installed (network; best-effort, counts only -- otherwise reported "not run") |

What each group flags:

- **secrets** -- pattern registry (AWS keys, generic api_key/token/password
  assignments, JWTs with Supabase service-role detection, private key
  blocks, credentialed connection strings) plus a Shannon-entropy
  heuristic for long opaque strings. Known-fake values and fixture/
  `.example` paths are allowlisted. Workflow files are left to the `ci`
  group so nothing is double-reported.
- **rls** -- permissive `USING (true)` / `WITH CHECK (true)` policies,
  bare `auth.uid()` (vs `(select auth.uid())` -- performance-critical at
  row counts past ~10k), tables no policy references, `GRANT ALL` to
  anon/authenticated, `SECURITY DEFINER` functions without
  `SET search_path`.
- **auth** -- inventories Supabase edge functions, Next.js/Vercel API
  routes and netlify/functions entries, classifying each as auth-checked
  (auth middleware / JWT verification / getUser / auth.uid references) vs
  unverified. Unverified surfaces become findings; the full inventory
  lands in `findings.json`.
- **ci** -- plaintext credentials in workflows (literal values on
  TOKEN/SECRET/PASSWORD-ish keys that are not secrets expressions),
  `pull_request_target` usage, third-party actions not pinned to a
  commit SHA.
- **deps** -- lockfile presence and staleness (manifest committed >30
  days after the lockfile), dependency counts, audit-tooling presence
  (Dependabot/Renovate/audit-ci/osv-scanner).

## Reading the output

Every finding is `{id, repo, file, line?, class, severity, likelihood,
proximity, evidence, remediation}`. Severity/likelihood definitions and
the proximity rule -- pin each finding to the concrete scale where it
bites ("bites at tenant #2", never "at scale") -- live in
`references/finding-rubric.md`, together with the triage-report structure
and the scrub rule (`findings.json` is consultant-only work product; the
client gets a curated, masked subset).

Depth caveat (also in the report footer): this is a triage pass. For
exhaustive secret hunting run `gitleaks`/`trufflehog` over full history;
for CVE depth run `npm audit` / `pip-audit` / `osv-scanner` with network.

## How findings feed the maturity plan

- **High findings** become week-1 remediation items in the engagement
  plan -- each already carries a remediation and a concrete proximity, so
  they drop straight into the backlog without re-triage.
- **Gap register**: security findings become candidate rows for the
  spec-gap-invest Stage 2 register (the finding is the evidence; efforts
  still go through the calibrated estimator -- never estimate here).
- **Founder questions**: cite finding ids the way startup-recon cites PR
  counts ("SECRET-xxxxxxxx says the service-role key is in the repo --
  who else has clones?").
- **Re-run after remediation** with `--fail-on high` to show the delta
  and hold the ratchet.

## Guarantees

Read-only over client repos: the only git commands issued are `ls-files`
and `log` (no fetch, no checkout, no mutation). Idempotent: reruns
rebuild both outputs from scratch; per-repo failures are recorded under
`repo_errors` and never fatal.
