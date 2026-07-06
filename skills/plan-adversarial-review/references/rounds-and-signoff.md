# Rounds 2 and 3 — fix propagation and sign-off

## Snapshots (do this in Round 1)

At the end of every round, snapshot the plan file — copy it to a review
scratch dir (`plan.round1.md`, `plan.round2.md`) or record its SHA if the
plan is committed. Round 2 is impossible to do honestly without the prior
revision to diff against; your Round-1 quotes are a lossy fallback.

## Round 2 — fix propagation

Triggered when the author returns with "feedback incorporated, review
again". Do not take that sentence at face value.

### 1. Diff the revisions

```bash
diff -u plan.round1.md plan.md
git log -p --follow -- plan.md     # if the plan file is committed
```

Read the diff before re-reading the plan: it tells you what the author
*thinks* they fixed.

### 2. Canonical-copy rule

Plans restate the same fact in several places: narrative prose, a context
section, and the canonical spec — the schema block, step list, command, or
table the implementer will actually execute from. **A fix applied only to
the prose is not a fix.** For each accepted Round-1 finding:

- locate every restatement of the affected fact in the revised plan;
- verify the **canonical** occurrence changed, not just the narrative;
- if the prose acknowledges the fix but the canonical spec still carries
  the old value/shape, raise a new finding — "fix acknowledged in prose,
  canonical spec unchanged" — at the original severity.

### 3. The byte-identical trap

```bash
cmp -s plan.round1.md plan.md && echo BYTE-IDENTICAL
shasum plan.round1.md plan.md
```

If the "revised" plan is byte-identical to the prior revision, **say so
explicitly** — never review phantom changes. Then still run a fresh
adversarial pass over the plan *and over your own previous findings*: a
byte-identical resubmission once still yielded six real new findings,
because a second read with fresh eyes catches what the first missed.
"No changes, nothing to review" is never a valid Round-2 output.

### 4. Fix-status table

One row per Round-1 finding:

| finding | status | evidence |

- **PROPAGATED** — canonical copy updated; cite the diff hunk.
- **PROSE-ONLY** — acknowledged in narrative, canonical spec unchanged.
- **REGRESSED** — the fix introduced a new defect; file the new finding.
- **DROPPED** — author rejected it; record their stated reason, or note
  that none was given.

Plus any **NEW** findings from the fresh pass, in the standard output
contract format.

## Round 3 — sign-off

Three preconditions, all mandatory:

1. **Premises.** Every Round-1 premise is VERIFIED, or explicitly
   accepted-as-risk *by the user* (not by the plan's author or by you).
   No FALSE premise that sizes or orders work may remain.
2. **Propagation.** Every accepted fix is PROPAGATED per the Round-2
   table — no PROSE-ONLY or REGRESSED rows outstanding.
3. **Reconciliation of quantified commitments.** Cross-multiply every
   number the plan commits to and show the arithmetic:
   - agent count × per-agent token estimate vs the stated token/spend
     budget;
   - shard count × items per shard vs the total item count;
   - per-stage time estimates vs the stated timeline.

   If the plan states no budget but makes per-unit claims, do **not**
   hand-wave a total into existence: flag the commitment as
   unreconcilable and route the budget question to the user.

### User-decision routing

Some decisions are the user's, never the reviewer's: scope changes
(adding or dropping deliverables), audience/privacy boundaries (what a
client or external party will see), spend (API budget, paid services,
extra agents), and timeline trade-offs. Route each as a named question:

> **DECISION D1 (for user):** one-line question — option A (one-line
> consequence) / option B (one-line consequence).

Sign-off may be conditional on named decisions, but you never substitute
your own answer for one.

### Sign-off wording

The exact phrase **"ready to build"** appears only in an unconditional
sign-off with all three preconditions met. Otherwise use:

- **"NOT ready to build:"** followed by the blocking items, or
- **"Conditionally ready: ready to build once D1, D2 are resolved."**

The sign-off message includes: the premise-table summary (n VERIFIED /
n accepted-as-risk), the fix-status summary, each reconciliation line with
its arithmetic shown, the open user decisions, and the standing
**"what's solid (don't touch)"** list carried forward from earlier rounds
so good structure isn't churned at the finish line.
