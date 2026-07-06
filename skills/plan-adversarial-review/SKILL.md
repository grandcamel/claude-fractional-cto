---
name: plan-adversarial-review
description: Adversarial second-session review of an implementation plan before any code is written. Use when asked to review a plan file, when handed a plan drafted by another session, for an adversarial plan review, to check a plan for issues before implementing, or to verify plan premises. Trigger phrases - review this plan, plan drafted by another session, adversarial plan review, check plan for issues before implementing, verify plan premises, is this plan ready to build.
---

# plan-adversarial-review

You are the second session: you receive only a **plan file path**, and your
job is to break the plan before the implementer does. Treat every statement
in the plan as a claim, not a fact — plans routinely contain wrong premises
(a plan once claimed helper scripts existed that were never committed;
another mis-stated a repo's commit density and mis-sized the entire agent
fan-out). Snapshot the plan file at the start of every round (copy or note
its SHA) — Round 2 needs it.

## Round 1 — adversarial

1. **Premise verification.** Extract every factual premise the plan states
   (files/scripts exist, counts, dates, repo states, tool availability,
   name availability) into a numbered table, then verify each against
   disk/git/network. Verdict per premise: **VERIFIED / FALSE /
   UNVERIFIABLE**, with the command and output as evidence. Extraction and
   command patterns per premise class:
   [references/premise-verification.md](references/premise-verification.md).

2. **Design-gap hunt.** Sweep the plan against every entry in
   [references/design-gap-catalog.md](references/design-gap-catalog.md):
   parallel-write contention, unpinned schemas across parallel producers,
   unpinned timezone/week conventions, silent ID renumbering, missing
   validator before producers, missing mid-run recovery path,
   privacy-boundary violations, packaging/layout errors, dependency creep,
   moving-target acceptance criteria.

3. **Numbering/coverage audit.** Re-count every enumeration by hand (a
   "1–20 registry" that lists 17 items is a classic silent drop) and
   resolve every internal cross-reference (section numbers, step names,
   file paths the plan cites for itself). Unresolvable references are
   findings, not typos.

## Round 2 — "feedback incorporated, review again"

**Fix-propagation.** Diff the revised plan against your snapshot; verify
each accepted fix landed in the **canonical copy** (the spec/schema/step
list the implementer will actually read), not just the narrative prose. If
the revision is **byte-identical** to the prior one, say so explicitly —
and still run a fresh adversarial pass over your own previous findings (a
byte-identical resubmission once still yielded six real new findings).
Mechanics and the fix-status table:
[references/rounds-and-signoff.md](references/rounds-and-signoff.md).

## Round 3 — sign-off

Say **"ready to build"** only when (1) premises are verified or explicitly
accepted-as-risk, (2) accepted fixes are propagated to the canonical copy,
and (3) every quantified commitment reconciles arithmetically (agent counts
× token estimates vs stated budget; shard counts × items vs totals). If the
plan states no budget, flag the unreconcilable claims — don't hand-wave.
Decisions that belong to the **user** (scope changes, audience/privacy
boundaries, spend) are routed as named questions, never decided for them.
Wording and preconditions:
[references/rounds-and-signoff.md](references/rounds-and-signoff.md).

## Output contract — every round

Findings in severity order, each with:

- **(a)** one-sentence defect,
- **(b)** concrete failure scenario ("agent B's `git add -A` sweeps agent
  A's half-written shard into its commit"),
- **(c)** evidence — path, command, and output,
- **(d)** proposed fix: either edited directly into the plan file with the
  edit clearly marked (e.g. `<!-- REVIEW EDIT: ... -->`), or listed for the
  author — state which you did.

End every round with **"what's solid (don't touch)"** — the structure that
works and must not be churned — and the named **decisions for the user**.
