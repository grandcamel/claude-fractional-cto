#!/usr/bin/env bash
# gh_recon.sh -- day-1 GitHub reconnaissance ladder for a client engagement.
#
# Read-only and idempotent: every gh call is a query, nothing is mutated on
# the remote, and everything under --out is rebuilt from scratch each run.
# Per-repo API failures are logged and the script continues with the next
# repo (a dead repo never kills the whole recon).
#
# Outputs (default --out ./recon):
#   raw/<owner_repo>_repo.json            gh repo view metadata
#   raw/<owner_repo>_counts.json          PR/issue/release volume counts
#   raw/<owner_repo>_prs.json             per-PR dump (array, sorted)
#   raw/<owner_repo>_comment_counts.json  comment sweep per PR
#   raw/<owner_repo>_runs.json            last 30 CI runs
#   raw/<owner_repo>_workflows.json       .github/workflows listing
#   raw/<owner_repo>_bridge.tsv           local<->remote divergence facts
#   recon-report.md                       human summary + interpretation
#   github_pr_history.md                  rendered PR history tables
set -euo pipefail

PROG="gh_recon.sh"

usage() {
  cat <<'USAGE'
usage: gh_recon.sh [options]

Day-1 GitHub recon ladder (read-only, idempotent). For every repo it pulls
repo metadata, PR/issue/release volume, a per-PR dump, CI runs + workflow
files, a review-comment sweep, direct-push detection, and (when a local
clone is configured) a local<->remote divergence bridge. Raw JSON goes to
<out>/raw/, human summaries to <out>/recon-report.md and
<out>/github_pr_history.md.

options:
  --config PATH     engagement.toml (default: nearest one walking upward)
  --out DIR         output directory (default: ./recon)
  --repos LIST      comma-separated owner/repo list; overrides the config
  --limit-prs N     cap for PR/issue listings and the PR dump (default: 200)
  --skip-pr-dump    skip the per-PR dump + comment sweep (fast first pass)
  --print-repos     print the resolved repo list and exit (no gh calls)
  -h, --help        show this help

interpretation notes (also printed into the report):
  * "closed" PRs INCLUDE merged ones -- always disambiguate merged vs
    closed-without-merge before claiming PRs were rejected.
  * the hosting service's repo "created" date is NOT the history start:
    pushed history predates it. Check `git log --reverse` in a local clone.
USAGE
}

log()  { printf '%s\n' "[$PROG] $*" >&2; }
warn() { printf '%s\n' "[$PROG] WARN: $*" >&2; }
die()  { printf '%s\n' "[$PROG] ERROR: $*" >&2; exit 1; }

# coerce possibly-empty / garbage command output to a non-negative integer
num() { case "${1:-}" in ('' | *[!0-9]*) echo 0 ;; (*) echo "$1" ;; esac; }

CONFIG=""
OUT="./recon"
REPOS_OVERRIDE=""
LIMIT_PRS=200
SKIP_PR_DUMP=0
PRINT_REPOS=0

while [ $# -gt 0 ]; do
  case "$1" in
    --config)       CONFIG="${2:?--config needs a path}"; shift 2 ;;
    --out)          OUT="${2:?--out needs a dir}"; shift 2 ;;
    --repos)        REPOS_OVERRIDE="${2:?--repos needs owner/r1,owner/r2}"; shift 2 ;;
    --limit-prs)    LIMIT_PRS="${2:?--limit-prs needs N}"; shift 2 ;;
    --skip-pr-dump) SKIP_PR_DUMP=1; shift ;;
    --print-repos)  PRINT_REPOS=1; shift ;;
    -h|--help)      usage; exit 0 ;;
    *)              die "unknown flag: $1 (see --help)" ;;
  esac
done

case "$LIMIT_PRS" in ('' | *[!0-9]* | 0) die "--limit-prs must be a positive integer" ;; esac

find_config_upward() {
  local d
  d="$(pwd)"
  while :; do
    if [ -f "$d/engagement.toml" ]; then printf '%s\n' "$d/engagement.toml"; return 0; fi
    [ "$d" = "/" ] && return 1
    d="$(dirname "$d")"
  done
}

# ---------------------------------------------------------------- repo list
REPOS=()
REPO_PATHS=()
REPO_BRANCHES=()

if [ -n "$REPOS_OVERRIDE" ]; then
  OLDIFS=$IFS
  IFS=','
  for r in $REPOS_OVERRIDE; do
    r="${r// /}"
    [ -n "$r" ] || continue
    REPOS+=("$r")
    REPO_PATHS+=("")
    REPO_BRANCHES+=("main")
  done
  IFS=$OLDIFS
else
  if [ -z "$CONFIG" ]; then
    CONFIG="$(find_config_upward)" \
      || die "no engagement.toml found upward from $(pwd); pass --config PATH or --repos owner/r1,..."
  fi
  [ -f "$CONFIG" ] || die "config not found: $CONFIG"
  command -v python3 >/dev/null 2>&1 || die "python3 (>=3.11 for tomllib) is required to parse engagement.toml"
  # one line per [[repos]] entry, unit-separator delimited (a non-whitespace
  # IFS so empty fields survive `read`): remote / abs_path / branch / name
  parsed="$(python3 - "$CONFIG" <<'PYCONF'
import sys, tomllib
from pathlib import Path

cfg = Path(sys.argv[1]).resolve()
with open(cfg, "rb") as fh:
    raw = tomllib.load(fh)
root = cfg.parent
for r in raw.get("repos") or []:
    p = str(r.get("path") or "")
    path = ""
    if p:
        pp = Path(p)
        path = str(pp if pp.is_absolute() else (root / pp))
    print("\x1f".join([str(r.get("remote") or ""), path,
                       str(r.get("default_branch") or "main"),
                       str(r.get("name") or "")]))
PYCONF
)" || die "failed to parse $CONFIG"
  while IFS=$'\x1f' read -r remote rpath rbranch rname; do
    [ -n "${remote}${rpath}${rname}" ] || continue
    if [ -z "$remote" ]; then
      warn "repo '${rname:-?}' has no remote in $CONFIG -- skipped (gh recon needs owner/repo)"
      continue
    fi
    REPOS+=("$remote")
    REPO_PATHS+=("$rpath")
    REPO_BRANCHES+=("${rbranch:-main}")
  done <<<"$parsed"
fi

[ "${#REPOS[@]}" -gt 0 ] || die "no repos with remotes to recon (add remote = \"owner/repo\" to engagement.toml or use --repos)"

if [ "$PRINT_REPOS" -eq 1 ]; then
  for r in "${REPOS[@]}"; do printf '%s\n' "$r"; done
  exit 0
fi

# ---------------------------------------------------------------- preflight
command -v gh >/dev/null 2>&1 || die "GitHub CLI (gh) not found on PATH -- https://cli.github.com"
log "gh: $(gh --version 2>/dev/null | head -n1)"
if ! gh auth status >/dev/null 2>&1; then
  die "gh is not authenticated. Run 'gh auth login' first (a read-only token is enough -- this script never writes to the remote)."
fi
AUTH_ACCOUNT="$(gh api user --jq .login 2>/dev/null || echo unknown)"
log "authenticated as: $AUTH_ACCOUNT"

mkdir -p "$OUT/raw"
REPORT="$OUT/recon-report.md"
PR_HISTORY="$OUT/github_pr_history.md"
RUN_STAMP="$(date -u '+%Y-%m-%dT%H:%M:%SZ')"

{
  printf '# GitHub recon report\n\n'
  printf -- '- Generated: %s (UTC)\n' "$RUN_STAMP"
  printf -- '- Auth account: `%s`\n' "$AUTH_ACCOUNT"
  if [ -n "$REPOS_OVERRIDE" ]; then
    printf -- '- Repo source: `--repos` override\n'
  else
    printf -- '- Repo source: %s\n' "$CONFIG"
  fi
  printf -- '- PR/issue listing cap: %s (values at the cap mean "at least")\n' "$LIMIT_PRS"
  cat <<'HDR'

## How to read this report

- **`closed` includes merged.** The hosting service counts every merged PR
  as closed. Split merged vs closed-without-merge before claiming PRs were
  rejected or abandoned -- and eyeball each closed-without-merge PR too.
- **The repo "created" date is NOT the history start.** Pushed history
  predates repo creation on the hosting service (imports, transfers,
  local-first work). Verify with `git log --reverse` in a local clone
  before dating the project.
- **Zero review threads + templated PR bodies + agent branch prefixes**
  (cursor/, codex/, devin/, lovable) together are a strong AI-authorship
  signal. Treat it as a maturity finding to discuss, not an accusation.
- **Direct pushes**: CI runs on the default branch whose title matches no
  PR are work pushed straight to the default branch -- no review gate.
- Open-issue/PR totals come from `issues.totalCount` /
  `pullRequests.totalCount` (`openIssues` is not a valid repo-view field).
HDR
} > "$REPORT"

{
  printf '# GitHub PR history\n\n'
  printf 'Generated: %s (UTC) -- rendered from raw/<repo>_prs.json\n' "$RUN_STAMP"
} > "$PR_HISTORY"

# ---------------------------------------------------------------- per repo
recon_repo() {
  # Called from an `if ! ...` context, so errexit is suspended in here;
  # every fallible call handles its own failure explicitly.
  local repo="$1" rpath="$2" branch="$3"
  local slug owner
  slug="$(printf '%s' "$repo" | tr '/' '_')"
  owner="${repo%%/*}"

  log "== $repo =="

  # (a) repo metadata -- hard gate: no read access => skip this repo
  if ! gh repo view "$repo" \
      --json nameWithOwner,visibility,description,defaultBranchRef,pushedAt,stargazerCount,issues,pullRequests,primaryLanguage,isPrivate,isFork \
      > "$OUT/raw/${slug}_repo.json" 2>"$OUT/raw/${slug}_repo.err"; then
    warn "cannot read $repo: $(head -n1 "$OUT/raw/${slug}_repo.err" 2>/dev/null || true)"
    rm -f "$OUT/raw/${slug}_repo.json" "$OUT/raw/${slug}_repo.err"
    return 1
  fi
  rm -f "$OUT/raw/${slug}_repo.err"

  local owner_differs=false
  if [ "$AUTH_ACCOUNT" != "unknown" ] && [ "$owner" != "$AUTH_ACCOUNT" ]; then
    owner_differs=true
    log "note: auth account ($AUTH_ACCOUNT) != repo owner ($owner), but read access works"
  fi

  # (b) volume counts. NB: --state closed INCLUDES merged PRs.
  local pr_all pr_open pr_merged pr_closed issues_all releases
  pr_all="$(num "$(gh pr list -R "$repo" --state all --limit "$LIMIT_PRS" --json number --jq length 2>/dev/null)")"
  pr_open="$(num "$(gh pr list -R "$repo" --state open --limit "$LIMIT_PRS" --json number --jq length 2>/dev/null)")"
  pr_merged="$(num "$(gh pr list -R "$repo" --state merged --limit "$LIMIT_PRS" --json number --jq length 2>/dev/null)")"
  pr_closed="$(num "$(gh pr list -R "$repo" --state closed --limit "$LIMIT_PRS" --json number --jq length 2>/dev/null)")"
  issues_all="$(num "$(gh issue list -R "$repo" --state all --limit "$LIMIT_PRS" --json number --jq length 2>/dev/null)")"
  releases="$(num "$(gh release list -R "$repo" --limit 100 2>/dev/null | wc -l | tr -d '[:space:]')")"

  local skip_json=false
  [ "$SKIP_PR_DUMP" -eq 1 ] && skip_json=true
  printf '{"pr_all": %s, "pr_open": %s, "pr_merged": %s, "pr_closed": %s, "issues_all": %s, "releases": %s, "limit": %s, "auth_account": "%s", "owner_differs": %s, "skip_pr_dump": %s}\n' \
    "$pr_all" "$pr_open" "$pr_merged" "$pr_closed" "$issues_all" "$releases" \
    "$LIMIT_PRS" "$AUTH_ACCOUNT" "$owner_differs" "$skip_json" \
    > "$OUT/raw/${slug}_counts.json"

  # (c) per-PR dump + (f) comment sweep
  local tmpdir="$OUT/raw/.${slug}_pr_tmp"
  rm -rf "$tmpdir"
  mkdir -p "$tmpdir"
  : > "$tmpdir/comments.tsv"
  if [ "$SKIP_PR_DUMP" -eq 0 ]; then
    local numbers n rc ic
    numbers="$(gh pr list -R "$repo" --state all --limit "$LIMIT_PRS" --json number --jq '.[].number' 2>/dev/null || true)"
    # shellcheck disable=SC2086  # numbers is a newline-separated int list
    for n in $numbers; do
      if ! gh pr view "$n" -R "$repo" \
          --json number,title,state,createdAt,mergedAt,mergeCommit,body,comments,reviews,baseRefName,headRefName \
          > "$tmpdir/$n.json" 2>/dev/null; then
        warn "$repo#$n: pr view failed -- skipped"
        rm -f "$tmpdir/$n.json"
        continue
      fi
      # review comments live under pulls/, conversation comments under issues/
      rc="$(num "$(gh api "repos/$repo/pulls/$n/comments" --jq length 2>/dev/null)")"
      ic="$(num "$(gh api "repos/$repo/issues/$n/comments" --jq length 2>/dev/null)")"
      printf '%s\t%s\t%s\n' "$n" "$rc" "$ic" >> "$tmpdir/comments.tsv"
    done
  fi

  # (d) CI runs + workflow files
  gh run list -R "$repo" --limit 30 \
    --json databaseId,name,displayTitle,headBranch,event,status,conclusion,createdAt \
    > "$OUT/raw/${slug}_runs.json" 2>/dev/null \
    || printf '[]\n' > "$OUT/raw/${slug}_runs.json"
  gh api "repos/$repo/contents/.github/workflows" \
    > "$OUT/raw/${slug}_workflows.json" 2>/dev/null \
    || printf '[]\n' > "$OUT/raw/${slug}_workflows.json"

  # (g) local<->remote bridge (only when a local clone is configured)
  local bridge="$OUT/raw/${slug}_bridge.tsv"
  : > "$bridge"
  if [ -n "$rpath" ] && git -C "$rpath" rev-parse --git-dir >/dev/null 2>&1; then
    if GIT_TERMINAL_PROMPT=0 git -C "$rpath" fetch --quiet 2>/dev/null; then
      printf 'fetch\tok\n' >> "$bridge"
    else
      printf 'fetch\tfailed\n' >> "$bridge"
    fi
    local lr
    lr="$(git -C "$rpath" rev-list --left-right --count "origin/$branch...HEAD" 2>/dev/null || true)"
    if [ -n "$lr" ]; then
      printf 'divergence\t%s\n' "$lr" >> "$bridge"  # "L<TAB>R" from rev-list
    fi
    if [ "$SKIP_PR_DUMP" -eq 0 ]; then
      local open_nums oid st n
      open_nums="$(gh pr list -R "$repo" --state open --limit "$LIMIT_PRS" --json number --jq '.[].number' 2>/dev/null || true)"
      # shellcheck disable=SC2086
      for n in $open_nums; do
        oid="$(gh pr view "$n" -R "$repo" --json headRefOid --jq .headRefOid 2>/dev/null || true)"
        if [ -z "$oid" ]; then
          printf 'pr_ancestry\t%s\t?\tunknown\n' "$n" >> "$bridge"
          continue
        fi
        if ! git -C "$rpath" cat-file -e "$oid" 2>/dev/null; then
          st="oid-not-in-local-clone (fetch the PR ref to compare)"
        elif git -C "$rpath" merge-base --is-ancestor "$oid" HEAD 2>/dev/null; then
          st="already-in-local-history"
        else
          st="not-in-local-history"
        fi
        printf 'pr_ancestry\t%s\t%s\t%s\n' "$n" "$oid" "$st" >> "$bridge"
      done
    fi
  else
    printf 'no_local_clone\t%s\n' "${rpath:-(none configured)}" >> "$bridge"
  fi

  # analysis + report/PR-history rendering
  if ! python3 - "$OUT" "$repo" "$slug" "$tmpdir" "$branch" <<'PYANALYZE'
import json
import re
import sys
from pathlib import Path

out = Path(sys.argv[1])
repo = sys.argv[2]
slug = sys.argv[3]
tmp = Path(sys.argv[4])
cfg_branch = sys.argv[5] if len(sys.argv) > 5 else "main"
raw = out / "raw"

AGENT_BRANCH = re.compile(r"^(cursor/|codex/|devin/|lovable|gpt-engineer|copilot/|ai/)", re.I)
AGENT_LABEL = "cursor/, codex/, devin/, lovable, gpt-engineer, copilot/, ai/"


def jload(p, default):
    try:
        with open(p, "r") as fh:
            return json.load(fh)
    except Exception:
        return default


meta = jload(raw / (slug + "_repo.json"), {}) or {}
counts = jload(raw / (slug + "_counts.json"), {}) or {}
runs = jload(raw / (slug + "_runs.json"), [])
workflows = jload(raw / (slug + "_workflows.json"), [])
if not isinstance(runs, list):
    runs = []
if not isinstance(workflows, list):
    workflows = []

# ---- merge the per-PR dump into raw/<slug>_prs.json ----------------------
prs = []
if tmp.is_dir():
    for f in tmp.glob("*.json"):
        d = jload(f, None)
        if isinstance(d, dict) and "number" in d:
            prs.append(d)
prs.sort(key=lambda d: d.get("number") or 0)
(raw / (slug + "_prs.json")).write_text(json.dumps(prs, indent=2) + "\n")

comment_counts = {}
ctsv = tmp / "comments.tsv"
if ctsv.is_file():
    for line in ctsv.read_text().splitlines():
        parts = line.split("\t")
        if len(parts) == 3:
            try:
                comment_counts[parts[0]] = {"review_comments": int(parts[1]),
                                            "issue_comments": int(parts[2])}
            except ValueError:
                pass
(raw / (slug + "_comment_counts.json")).write_text(
    json.dumps(comment_counts, indent=2, sort_keys=True) + "\n")

bridge_lines = []
bt = raw / (slug + "_bridge.tsv")
if bt.is_file():
    bridge_lines = [l.split("\t") for l in bt.read_text().splitlines() if l.strip()]

default_branch = ((meta.get("defaultBranchRef") or {}).get("name")) or cfg_branch
skip_dump = bool(counts.get("skip_pr_dump"))


def fingerprint(body):
    b = re.sub(r"\s+", " ", (body or "").strip().lower())
    b = re.sub(r"\d+", "#", b)
    return b[:80]


clusters = {}
for p in prs:
    k = fingerprint(p.get("body"))
    if k:
        clusters.setdefault(k, []).append(p.get("number"))
templated = {k: v for k, v in clusters.items() if len(v) >= 3}
templated_nums = set()
for v in templated.values():
    templated_nums.update(v)

zero_review = [p for p in prs if not (p.get("reviews") or [])]
agent_prs = [p for p in prs if AGENT_BRANCH.search(p.get("headRefName") or "")]

# =========================== recon-report.md ==============================
L = [""]
L.append("## " + repo)
L.append("")
vis = str(meta.get("visibility") or ("PRIVATE" if meta.get("isPrivate") else "PUBLIC")).lower()
fork = " (fork)" if meta.get("isFork") else ""
lang = (meta.get("primaryLanguage") or {}).get("name") or "?"
L.append(f"- Visibility: {vis}{fork} | primary language: {lang} | default branch: `{default_branch}`")
L.append(f"- Last push: {meta.get('pushedAt') or '?'} | stars: {meta.get('stargazerCount', 0)}")
iss = (meta.get("issues") or {}).get("totalCount", "?")
prc = (meta.get("pullRequests") or {}).get("totalCount", "?")
L.append(f"- Open issues (`issues.totalCount`): {iss} | open PRs (`pullRequests.totalCount`): {prc}")
if counts.get("owner_differs"):
    acct = counts.get("auth_account", "?")
    L.append(f"- Note: auth account `{acct}` is not the repo owner -- read access confirmed via the API anyway.")
desc = (meta.get("description") or "").strip()
if desc:
    L.append("- Description: " + desc)
L.append("- Caveat: the hosting-service creation date is not the history start; run `git log --reverse` in a clone to date the real first commit.")

limit = counts.get("limit", 200)
pr_all = counts.get("pr_all", 0)
pr_open = counts.get("pr_open", 0)
pr_merged = counts.get("pr_merged", 0)
pr_closed = counts.get("pr_closed", 0)
closed_unmerged = max(pr_closed - pr_merged, 0)
L.append("")
L.append(f"### Volume (listing cap {limit})")
L.append("")
L.append("| PRs (all) | open | merged | closed (incl. merged) | closed w/o merge | issues (all) | releases |")
L.append("|---|---|---|---|---|---|---|")
L.append(f"| {pr_all} | {pr_open} | {pr_merged} | {pr_closed} | {closed_unmerged} "
         f"| {counts.get('issues_all', 0)} | {counts.get('releases', 0)} |")
L.append("")
L.append("`closed` INCLUDES merged: only the closed-w/o-merge column is candidate "
         "rejected/abandoned work, and each of those still needs a manual look.")

L.append("")
L.append("### Pull-request forensics")
L.append("")
if skip_dump:
    L.append("_PR dump skipped (`--skip-pr-dump`); rerun without it for authorship forensics._")
elif not prs:
    L.append("_No PRs found._")
else:
    n = len(prs)
    merged_n = sum(1 for p in prs if p.get("state") == "MERGED")
    zr_pct = 100.0 * len(zero_review) / n
    L.append(f"- PRs dumped: {n} (merged: {merged_n}). Table: `github_pr_history.md`; raw: `raw/{slug}_prs.json`.")
    L.append(f"- Zero review threads: {len(zero_review)}/{n} ({zr_pct:.0f}%).")
    if templated:
        tot = sum(len(v) for v in templated.values())
        L.append(f"- Templated bodies: {tot} PRs across {len(templated)} near-identical body fingerprint(s).")
    else:
        L.append("- Templated bodies: none detected (threshold: >=3 PRs sharing a fingerprint).")
    if agent_prs:
        prefixes = sorted({(p.get("headRefName") or "?").split("/")[0] for p in agent_prs})
        pref_s = ", ".join(prefixes)
        L.append(f"- Agent branch prefixes on {len(agent_prs)} PR(s): {pref_s}.")
    else:
        L.append(f"- Agent branch prefixes ({AGENT_LABEL}): none.")
    signals = []
    if zr_pct >= 80:
        signals.append(f"{zr_pct:.0f}% of PRs merged with zero review threads")
    if templated:
        signals.append("templated PR bodies")
    if agent_prs:
        signals.append("agent branch prefixes")
    if len(signals) >= 2:
        verdict = "STRONG AI-authorship signal"
    elif signals:
        verdict = "possible AI-authorship signal"
    else:
        verdict = "no strong AI-authorship signal"
    tail = " -- " + "; ".join(signals) + "." if signals else "."
    L.append(f"- Verdict: **{verdict}**{tail}")

L.append("")
L.append("### CI / deploy health (last 30 runs)")
L.append("")
if not runs:
    L.append("_No workflow runs found (no CI, or Actions disabled)._")
else:
    by_wf = {}
    for r in runs:
        by_wf.setdefault(r.get("name") or "?", []).append(r)
    L.append("| workflow | runs | success | failure | other | latest conclusion |")
    L.append("|---|---|---|---|---|---|")
    for wname in sorted(by_wf):
        rs = by_wf[wname]
        conc = [(r.get("conclusion") or r.get("status") or "?") for r in rs]
        ok = sum(1 for c in conc if c == "success")
        bad = sum(1 for c in conc if c == "failure")
        other = len(conc) - ok - bad
        latest = conc[0] if conc else "?"  # gh run list is newest-first
        L.append(f"| {wname} | {len(rs)} | {ok} | {bad} | {other} | {latest} |")
wf_names = sorted(w.get("name") for w in workflows
                  if isinstance(w, dict) and w.get("name"))
if wf_names:
    L.append("")
    L.append("Workflow files: " + ", ".join("`" + w + "`" for w in wf_names))

L.append("")
L.append(f"### Direct pushes to `{default_branch}`")
L.append("")
if not runs:
    L.append("_No CI runs to analyze (direct-push detection needs workflow runs)._")
else:
    pr_titles = [(p.get("title") or "").strip() for p in prs if (p.get("title") or "").strip()]
    pr_nums = {str(p.get("number")) for p in prs}

    def matches_pr(title):
        t = title.strip()
        if not t:
            return False
        if t.startswith("Merge pull request #"):
            return True
        m = re.search(r"\(#(\d+)\)\s*$", t)
        if m and (not pr_nums or m.group(1) in pr_nums):
            return True
        for pt in pr_titles:
            if pt in t or t in pt:
                return True
        return False

    push_runs = [r for r in runs
                 if r.get("event") == "push" and r.get("headBranch") == default_branch]
    direct = [r for r in push_runs if not matches_pr(r.get("displayTitle") or "")]
    if skip_dump:
        L.append("_PR titles unavailable (`--skip-pr-dump`): only obvious merge-commit "
                 "patterns are excluded, so treat this list as approximate._")
        L.append("")
    if direct:
        L.append(f"{len(direct)} of {len(push_runs)} push-event runs on `{default_branch}` "
                 "match no PR -- work pushed straight to the default branch (no review gate):")
        L.append("")
        for r in direct[:10]:
            day = (r.get("createdAt") or "")[:10]
            title = (r.get("displayTitle") or "?")[:80]
            L.append(f"- {day} `{title}`")
        if len(direct) > 10:
            L.append(f"- ... and {len(direct) - 10} more")
    else:
        L.append(f"None detected among {len(push_runs)} push-event runs on `{default_branch}`.")

L.append("")
L.append("### Human review activity (comment sweep)")
L.append("")
if skip_dump:
    L.append("_Skipped with `--skip-pr-dump`._")
elif not prs:
    L.append("_No PRs to sweep._")
else:
    tot_rc = sum(c["review_comments"] for c in comment_counts.values())
    tot_ic = sum(c["issue_comments"] for c in comment_counts.values())
    silent = []
    for p in prs:
        cc = comment_counts.get(str(p.get("number")),
                                {"review_comments": 0, "issue_comments": 0})
        if (not (p.get("reviews") or []) and cc["review_comments"] == 0
                and cc["issue_comments"] == 0):
            silent.append(p.get("number"))
    pct = 100.0 * len(silent) / len(prs)
    L.append(f"- Inline review comments across swept PRs: {tot_rc}; conversation comments: {tot_ic}.")
    L.append(f"- PRs with zero review threads AND zero comments of any kind: "
             f"{len(silent)}/{len(prs)} ({pct:.0f}%).")
    if pct >= 80:
        L.append("- Finding: effectively no human code review is happening -- a key "
                 "maturity gap to raise (gently) with the founder.")

L.append("")
L.append("### Local <-> remote bridge")
L.append("")
if not bridge_lines or bridge_lines[0][0] == "no_local_clone":
    L.append("_No local clone configured/found for this repo -- skipped. "
             "(Set `path` in engagement.toml to enable divergence checks.)_")
else:
    for parts in bridge_lines:
        tag = parts[0]
        if tag == "fetch" and len(parts) >= 2:
            L.append(f"- `git fetch`: {parts[1]}")
        elif tag == "divergence" and len(parts) >= 3:
            L.append(f"- `origin/{cfg_branch}...HEAD`: {parts[1]} commit(s) only on "
                     f"remote, {parts[2]} only in the local clone")
        elif tag == "pr_ancestry" and len(parts) >= 4:
            L.append(f"- open PR #{parts[1]} head `{parts[2][:12]}`: {parts[3]}")

with open(out / "recon-report.md", "a") as fh:
    fh.write("\n".join(L) + "\n")

# =========================== github_pr_history.md =========================
H = [""]
H.append("## " + repo)
H.append("")
if skip_dump:
    H.append("_skipped (`--skip-pr-dump`)_")
elif not prs:
    H.append("_no PRs found_")
else:
    H.append("| # | title | state | created | merged | head -> base | reviews | comments | flags |")
    H.append("|---|---|---|---|---|---|---|---|---|")
    for p in prs:
        pnum = p.get("number")
        cc = comment_counts.get(str(pnum))
        if cc:
            total_comments = cc["issue_comments"] + cc["review_comments"]
        else:
            total_comments = len(p.get("comments") or [])
        flags = []
        if not (p.get("reviews") or []):
            flags.append("ZR")
        if AGENT_BRANCH.search(p.get("headRefName") or ""):
            flags.append("AGENT")
        if pnum in templated_nums:
            flags.append("TPL")
        title = (p.get("title") or "").replace("|", "\\|")[:70]
        created = (p.get("createdAt") or "")[:10]
        merged = (p.get("mergedAt") or "")[:10] or "-"
        head = (p.get("headRefName") or "?").replace("|", "\\|")
        base = (p.get("baseRefName") or "?").replace("|", "\\|")
        H.append(f"| {pnum} | {title} | {p.get('state', '?')} | {created} | {merged} "
                 f"| {head} -> {base} | {len(p.get('reviews') or [])} "
                 f"| {total_comments} | {' '.join(flags) or '-'} |")
    H.append("")
    H.append("Flags: ZR = zero review threads, AGENT = agent branch prefix "
             "(" + AGENT_LABEL + "), TPL = templated body cluster (>=3 PRs).")

with open(out / "github_pr_history.md", "a") as fh:
    fh.write("\n".join(H) + "\n")
PYANALYZE
  then
    warn "$repo: analysis/rendering step failed"
    rm -rf "$tmpdir"
    return 1
  fi
  rm -rf "$tmpdir"
  return 0
}

FAILED=0
i=0
while [ "$i" -lt "${#REPOS[@]}" ]; do
  repo="${REPOS[$i]}"
  rpath="${REPO_PATHS[$i]}"
  rbranch="${REPO_BRANCHES[$i]}"
  if ! recon_repo "$repo" "$rpath" "$rbranch"; then
    warn "recon incomplete for $repo -- continuing with the next repo"
    FAILED=$((FAILED + 1))
    {
      printf '\n## %s\n\n' "$repo"
      printf '> Recon FAILED for this repo (no read access or API error) -- see stderr log.\n'
    } >> "$REPORT"
  fi
  i=$((i + 1))
done

log "done: ${#REPOS[@]} repo(s), $FAILED failure(s)"
log "report:     $REPORT"
log "PR history: $PR_HISTORY"
log "raw JSON:   $OUT/raw/"
