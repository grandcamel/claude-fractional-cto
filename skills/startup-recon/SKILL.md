---
name: startup-recon
description: >-
  Day-1 reconnaissance of a client or startup codebase -- run BEFORE asking
  the founder anything. Use when onboarding a new client codebase, doing
  technical due diligence, taking a first look at a startup's repos,
  assessing engineering maturity ("how mature is this codebase?", "was this
  AI-generated?"), or preparing a day-1 recon brief. Produces a maturity
  scorecard, a GitHub recon report + PR history, and a grounded
  founder-question list.
---

# Startup recon

Day-1 due-diligence ladder for a new engagement. The point is to walk into
the first founder conversation already knowing what the repos say, so every
question you ask is grounded in evidence instead of generic checklists.

**Run this BEFORE asking the founder questions.** Recon output turns "do you
do code review?" into "your last 40 PRs merged with zero review threads --
who looks at code before it ships?"

## Prerequisites

- An `engagement.toml` at the analysis-repo root (see
  `engagement.toml.example`; the `client-workspace` skill scaffolds one).
  Each `[[repos]]` entry needs `path` (local clone) and, for the GitHub
  ladder, `remote = "owner/repo"`.
- For `gh_recon.sh` only: the GitHub CLI (`gh`), authenticated
  (`gh auth login`). A read-only token is enough -- both scripts are strictly
  read-only and idempotent. The auth account does not need to be the repo
  owner as long as it has read access; the report notes when they differ.

## Sequence

1. **Offline probes first** (no network, no gh -- works in the first five
   minutes, even on a plane):

   ```sh
   scripts/maturity_probes.sh --config engagement.toml --out recon
   ```

   Emits `recon/probes.json` + `recon/maturity-scorecard.md`: tracked LOC and
   language share, test/LOC ratio, CI workflow count, tsconfig strictness,
   typegen scripts, migrations, serverless/edge functions, permissive-RLS
   heuristics, observability deps, agent-guidance files, largest
   generated-types file, bot-authorship share, package manager.

2. **GitHub recon ladder second** (read-only API queries):

   ```sh
   scripts/gh_recon.sh --config engagement.toml --out recon
   ```

   Emits `recon/recon-report.md`, `recon/github_pr_history.md`, and raw JSON
   under `recon/raw/`. Useful flags: `--repos owner/r1,owner/r2` (override
   the config), `--limit-prs N` (default 200), `--skip-pr-dump` (fast first
   pass), `--print-repos` (dry-run: show the resolved repo list and exit).

3. **Synthesize** the recon brief (see "End product" below).

## Interpretation guide

- **Merged vs closed.** The hosting service counts every merged PR as
  closed, so `closed` INCLUDES merged. Only closed-without-merge PRs are
  candidates for "rejected/abandoned work", and each one still needs a
  manual look before you claim that.
- **Direct pushes.** CI runs on the default branch whose title matches no PR
  are work pushed straight to the default branch: there is no review gate,
  whatever the branch-protection story is. Common and often fine for a solo
  founder -- but it must be a conscious choice, not an accident.
- **Zero review.** PRs with zero review threads and zero comments mean no
  human code review is happening. Combined with templated PR bodies and
  agent branch prefixes (cursor/, codex/, devin/, lovable), that is a strong
  AI-authorship signal. Report it as a maturity finding, not an accusation.
- **The "created" date lies.** The hosting service's repo creation date is
  NOT the history start -- pushed history predates it (imports, transfers,
  local-first work). Date the project with `git log --reverse` in the clone.
- **Bot share.** A high bot-commit percentage with one or zero distinct
  human identities usually means a scaffolding platform built v1 and a
  single founder has been steering it since. That reframes every follow-up
  question about maintainability.
- **Permissive RLS.** `USING (true)` policies are effectively public
  tables; bare `auth.uid()` (instead of `(select auth.uid())`) is also
  re-evaluated per row. Both are day-1 security/perf flags in
  Supabase-style stacks.
- **Caps.** Volume counts are capped at `--limit-prs`; a value at the cap
  means "at least that many".

## End product

Assemble three artifacts from the outputs:

1. **Recon brief** -- one page: what the product is, stack, history shape,
   who actually wrote the code, how it ships, top 3 risks.
2. **Maturity scorecard** -- the generated
   `recon/maturity-scorecard.md` table, lightly annotated.
3. **Grounded founder-question list** -- 6-10 questions, each citing a
   specific finding. Typical examples (adapt numbers to the real findings):

   - "Your last 40 PRs merged with zero review threads -- who, if anyone,
     looks at code before it ships today?"
   - "About 85% of commits come from a code-generation platform identity.
     What's your workflow when the generated code is wrong?"
   - "There are 120 migrations, but 14 RLS policies use `USING (true)` --
     is tenant isolation enforced somewhere else, or is that open?"
   - "The deploy workflow failed on 9 of its last 12 runs -- how do you
     actually get code to production right now?"
   - "We count 23 pushes straight to main that never went through a PR --
     deliberate solo-founder shortcut, or a gap you want closed?"
   - "The repo was created in March but has no history before it -- did the
     project live somewhere else first, and is anything (issues, docs,
     credentials) still there?"
   - "There are 0 test files across ~48k lines -- what catches regressions
     before users do?"
   - "The generated Supabase types file is 6k lines and hand-edited -- do
     you regenerate types after schema changes, or patch them manually?"

## Guarantees

Both scripts are read-only (the only local mutation is `git fetch` in
configured clones for the divergence check) and idempotent: rerunning
rebuilds every output from scratch. Per-repo API failures are logged and
skipped, never fatal.
