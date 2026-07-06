# Finding rubric -- severity x likelihood x proximity

Every finding published by this skill (script output or hand-written
follow-up) carries all three dimensions. Two findings with the same
severity are NOT the same priority -- likelihood and proximity order the
remediation backlog.

## Severity (impact if it goes wrong)

| Level | Definition | Examples |
|---|---|---|
| high | Cross-tenant data exposure, credential compromise, or unauthenticated write access | leaked service-role key; `USING (true)` on a shared table; unverified edge function that mutates data; plaintext CI credential |
| med | Single-user exposure, privilege confusion, or supply-chain foothold that needs a second step to matter | unpinned third-party action; `pull_request_target`; `SECURITY DEFINER` without `search_path`; missing lockfile |
| low | Performance/robustness erosion or missing guardrail with no direct exposure | bare `auth.uid()` per-row re-evaluation; stale lockfile; no audit tooling |

## Likelihood (how probable the bad path is, given current exposure)

| Level | Definition |
|---|---|
| high | Exploitable/triggerable today by an unprivileged party, or already automated in the wild (e.g. AKIA-key scanners) |
| med | Needs one enabling event that is plausible this quarter: a second tenant, an external PR, a fork, a shared clone |
| low | Needs an attacker with existing partial access, or an upstream compromise |

## Proximity (WHERE on the growth curve it bites)

The rule: **pin every finding to the concrete scale where it bites --
never write "at scale".** Name the actor, the trigger event, and the
count at which it fires:

- "bites at tenant #2 -- the first time two customers' rows share this
  table" (permissive RLS)
- "bites around 10k rows in the policed table" (bare `auth.uid()`)
- "bites at the first external PR" (`pull_request_target`)
- "bites at clone #1 / contributor #2" (committed secrets)
- "bites before user #1 -- key scanners beat your launch" (AWS keys)

If you cannot name the concrete scale, you have not understood the
finding yet -- go back to the evidence. Proximity is what turns a finding
list into a sequenced plan: a high-severity item that bites at tenant #2
outranks one that bites at 1M requests/day for a pre-launch product.

## Ordering the backlog

Sort by severity, then likelihood, then nearest proximity. Quick wins
(one-line policy fixes, secret rotations) go into week 1 regardless of
rank -- they are cheap trust-builders with the founder.

## Triage-report structure

`security-triage.md` (generated) and any hand-written summary follow the
same shape:

1. Header: client, groups run, repos, finding counts by severity.
2. Auth-surface inventory: total / auth-checked / unverified per repo,
   with the unverified surfaces listed.
3. Findings by severity (high, med, low), each with id, class,
   `repo file:line`, masked evidence, likelihood + proximity, fix.
4. Dependency posture table.
5. Depth + scrub footer: triage-pass caveat, gitleaks/trufflehog and
   npm audit/pip-audit/osv-scanner recommendations, masking statement.

## Scrub rule (non-negotiable)

- **Mask secrets in all outputs.** The scanner masks every match (first
  chars + length only); keep that property in anything you write by hand
  -- reports, chat, commit messages, issue trackers. If a raw value must
  be verified, do it locally and record only the finding id.
- **`findings.json` is engagement work product** -- consultant-only
  storage (the private engagement repo, never the client-shared repo and
  never a public one). It enumerates every weak point in one file;
  treat it like the vulnerability map it is.
- **The client gets a curated subset**: the markdown report (already
  masked) or a hand-picked selection of findings, reviewed for anything
  that would embarrass an individual rather than fix a system. Findings
  are for remediation, not attribution.
- Fixture/test secrets discovered in the client repo still get reported
  (class allowlists are for known-fake markers, not for silence) but
  marked as suspected fixtures in the narrative.
