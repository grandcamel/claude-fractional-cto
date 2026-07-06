# Premise verification

A plan's premises are the facts it treats as settled: this script exists,
that repo has N commits, this package name is free, that tool is
installed. Wrong premises are the cheapest defects to catch and the most
expensive to discover mid-implementation — a plan once claimed helper
scripts existed that were never committed; another mis-stated a repo's
commit density, and every downstream agent-shard size was wrong.

## Extraction

Read the whole plan once, listing every sentence that asserts a checkable
fact, before verifying anything. Build a numbered table first so no
premise is silently dropped:

| # | premise (quoted or tightly paraphrased) | class | verdict | evidence |

Verdicts:

- **VERIFIED** — you reproduced the claim; evidence is the command + output.
- **FALSE** — evidence contradicts the claim; show both the claimed and
  the actual value.
- **UNVERIFIABLE** — no access from here (auth-gated, offline, requires an
  action). Never mark UNVERIFIABLE without stating *what would* verify it.

Every FALSE premise becomes a Round-1 finding; severity follows what
depends on it (a wrong count that sizes a fan-out is high; a wrong date in
background prose is low).

## Premise classes and command patterns

### Files and scripts exist

```bash
ls -la path/to/script.py
git -C <repo> ls-files -- 'scripts/*.py'          # tracked?
git -C <repo> log --oneline -1 -- path/to/file    # ever committed?
```

Distinguish **on disk** from **committed**: a file can exist locally but
be untracked, so a fresh clone (or another machine) won't have it. If the
plan names several scripts, verify each one individually — do not spot-check.

### Counts (commits, files, rows, items)

```bash
git -C <repo> rev-list --count origin/<default-branch>
git -C <repo> rev-list --count --no-merges origin/<default-branch>
git -C <repo> log --since=<date> --until=<date> --oneline | wc -l
gh pr list -R <owner>/<repo> --state all --json number --jq length
wc -l data.tsv          # remember the header row
jq length items.json
```

Counts are selector-sensitive: with/without merges, local branch vs
`origin/`, and fetch date each shift the number. Try to find the exact
selector that reproduces the plan's figure; if none does, mark FALSE and
report both numbers plus the selectors you tried. Count errors propagate
into shard sizes, agent counts, and budgets — re-check everything sized
from a FALSE count.

### Dates and ranges

```bash
git -C <repo> log --reverse --format=%ad --date=iso | head -1   # first commit
git -C <repo> log -1 --format=%ad --date=iso                    # last commit
```

Verify **both endpoints** of any claimed range. Watch author vs committer
date and timezone rendering — a commit at 00:30 +0000 renders as the
previous day in a western zone, which moves it across week boundaries.

### Repo state

```bash
git -C <repo> status --porcelain                  # "clean" claim: empty output
git -C <repo> branch --show-current
git -C <repo> log --oneline -5                    # claimed HEAD / recent work
git -C <repo> rev-list --count origin/<branch>..HEAD   # unpushed commits
```

### Name availability (package / repo / domain)

Availability is a *negative* claim — verify it via a 404 (or equivalent
error), and treat a 200 as taken:

```bash
curl -s -o /dev/null -w '%{http_code}\n' https://pypi.org/pypi/<name>/json
curl -s -o /dev/null -w '%{http_code}\n' https://registry.npmjs.org/<name>
curl -s -o /dev/null -w '%{http_code}\n' https://crates.io/api/v1/crates/<name>
gh repo view <owner>/<name> >/dev/null 2>&1; echo $?   # nonzero = not found
```

Rate limits, redirects, and captive responses are **UNVERIFIABLE**, not
"available". Note that a 404 today doesn't reserve the name — flag the
race if registration is a later plan step.

### Tool / dependency availability

```bash
command -v <tool> && <tool> --version
python3 -c 'import <module>'
node -e 'require("<pkg>")'
```

Verify on (or against) the environment the plan targets, not just the one
you're reviewing from; if you can't reach the target environment, mark
UNVERIFIABLE and say so.

### Import unions for stdlib-only / no-new-dependency claims

When the plan claims its scripts need nothing beyond the standard library,
union every import across every script the plan names and subtract the
stdlib:

```bash
grep -hE '^[[:space:]]*(import|from)[[:space:]]' scripts/*.py \
  | awk '{print ($1=="from") ? $2 : $2}' | cut -d. -f1 | sort -u > /tmp/imports.txt

python3 - <<'EOF'
import sys
mods = {m.strip() for m in open('/tmp/imports.txt') if m.strip()}
extra = mods - set(sys.stdlib_module_names)
print(sorted(extra) or "stdlib-only: VERIFIED")
EOF
```

A non-empty remainder is a FALSE premise — and often a **dependency-creep**
finding too (see the design-gap catalog). Run the union over *all* scripts
the plan touches, not just the new ones: an existing helper the plan
reuses can carry the hidden import.

### Network / external claims

Docs URLs resolve, API endpoints exist, a service is reachable:

```bash
curl -sI <url> | head -1
```

Auth-gated or offline targets are UNVERIFIABLE — record what credential or
access would settle them, and route to the author or user rather than
assuming.

## Reporting

Emit the completed premise table in the Round-1 output, before the
design-gap findings. Quote evidence tersely (one command, one line of
output); the point is reproducibility, not transcript volume. Carry the
table forward: Round 3 sign-off requires every row VERIFIED or explicitly
accepted-as-risk by the user.
