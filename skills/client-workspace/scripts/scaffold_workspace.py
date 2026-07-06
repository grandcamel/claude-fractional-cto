#!/usr/bin/env python3
"""Scaffold a per-engagement analysis workspace.

Unlike every other fractional-cto tool this script takes no --config: it is
the tool that CREATES the workspace (and its engagement.toml) in the first
place.

    python3 scaffold_workspace.py --root PATH --client NAME \
        [--repo name=path[:owner/repo] ...]

What it creates under --root:
  - a git-initialized analysis repo
  - engagement.toml derived from the plugin's engagement.toml.example with
    the client slug and [[repos]] entries substituted (never clobbered on
    re-run)
  - .gitignore covering the product-repo clone dirs, *.db, velocity
    intermediates, and recon/raw/
  - docs/tools/ and docs/orchestration/ (kept with .gitkeep)
  - a RECONCILIATION.md methodology stub

Safe to re-run: existing files are left alone; missing pieces are filled in.
Stdlib only.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
import tomllib
from pathlib import Path

# scripts/ -> client-workspace/ -> skills/ -> plugin root
PLUGIN_ROOT = Path(__file__).resolve().parents[3]
EXAMPLE = PLUGIN_ROOT / "engagement.toml.example"

GITIGNORE_STATIC = [
    "*.db",
    "docs/tools/velocity/",
    "recon/raw/",
]

RECONCILIATION_STUB = """\
# RECONCILIATION — {client}

Methodology lock for this engagement. Every number published to the client
must be reproducible from the commands and constants recorded here.

## Canonical commit selector

- Spine: `git log origin/<default_branch> --no-merges` for each repo listed
  in `engagement.toml` (never local HEAD, never merge-inclusive counts).
- Dates: **author** date, bucketed by ISO week.
- Placeholder cutoff: `{cutoff}` — commits stamped before this date are
  treated as scaffolding noise and excluded. TODO: verify against the oldest
  real commit in each repo and adjust `[canonical].placeholder_cutoff`.

## Rules

1. **Reproduce old numbers before replacing them.** When a rerun disagrees
   with a previously published figure, first re-derive the old figure
   (same selector, same config) so the delta has a named cause. Only then
   publish the new number, with the cause logged below.
2. Every published count cites the git selector and the `engagement.toml`
   revision that produced it.
3. Methodology changes (cutoff, merge policy, generated-file globs) get a
   log entry — never a silent edit.

## Log

| date | metric | old | new | cause | resolution |
|------|--------|-----|-----|-------|------------|
"""


def parse_repo_spec(spec: str) -> tuple[str, str, str]:
    """Parse ``name=path[:owner/repo]`` into (name, path, remote)."""
    if "=" not in spec:
        raise SystemExit(f"--repo expects name=path[:owner/repo], got {spec!r}")
    name, rest = spec.split("=", 1)
    remote = ""
    if ":" in rest:
        path, remote = rest.rsplit(":", 1)
    else:
        path = rest
    name, path = name.strip(), path.strip()
    if not name:
        raise SystemExit(f"--repo has an empty name: {spec!r}")
    return name, path or name, remote.strip()


def render_repo_block(name: str, path: str, remote: str) -> str:
    lines = ["[[repos]]", f'name = "{name}"', f'path = "{path}"']
    if remote:
        lines.append(f'remote = "{remote}"')
    lines.append('default_branch = "main"')
    return "\n".join(lines) + "\n"


def render_engagement_toml(client: str,
                           repos: list[tuple[str, str, str]]) -> str:
    """Derive engagement.toml from the shipped example: swap the client slug
    and replace the example [[repos]] entries, keeping every explanatory
    comment and the [canonical]/[churn]/[dirs] defaults intact."""
    text = EXAMPLE.read_text()
    lines = text.splitlines(keepends=True)

    first_repos = next(i for i, l in enumerate(lines)
                       if l.startswith("[[repos]]"))
    canonical = next(i for i, l in enumerate(lines)
                     if l.startswith("[canonical]"))
    # keep the comment block that sits directly above [canonical]
    tail_start = canonical
    while tail_start > first_repos and lines[tail_start - 1].lstrip().startswith("#"):
        tail_start -= 1

    head = "".join(lines[:first_repos])
    head = re.sub(r'^(client\s*=\s*)"[^"]*"', rf'\g<1>"{client}"',
                  head, count=1, flags=re.M)
    tail = "".join(lines[tail_start:])

    blocks = "\n".join(render_repo_block(*r) for r in repos)
    return head + blocks + "\n" + tail


def ensure_gitignore(root: Path, repos: list[tuple[str, str, str]]) -> bool:
    """Merge required ignore lines into <root>/.gitignore (idempotent).
    Returns True when anything was added."""
    wanted: list[str] = []
    for _, path, _ in repos:
        p = Path(path)
        if not p.is_absolute() and ".." not in p.parts:
            wanted.append(f"/{p.as_posix().rstrip('/')}/")
    wanted += GITIGNORE_STATIC

    gi = root / ".gitignore"
    existing = gi.read_text().splitlines() if gi.exists() else []
    missing = [w for w in wanted if w not in existing]
    if not missing:
        return False
    header = [] if existing else ["# product-repo clones and tool "
                                  "intermediates — never committed"]
    body = existing + header + missing
    gi.write_text("\n".join(body) + "\n")
    return True


def git_init(root: Path) -> bool:
    if (root / ".git").exists():
        return False
    r = subprocess.run(["git", "init", "--quiet", "-b", "main"],
                       cwd=root, capture_output=True, text=True)
    if r.returncode != 0:  # older git without -b
        r = subprocess.run(["git", "init", "--quiet"],
                           cwd=root, capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit(f"git init failed in {root}: {r.stderr.strip()}")
    return True


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", required=True,
                    help="analysis-workspace directory to create")
    ap.add_argument("--client", required=True,
                    help="short client slug (report headers, config)")
    ap.add_argument("--repo", action="append", default=[],
                    metavar="NAME=PATH[:OWNER/REPO]",
                    help="product repo under analysis; PATH is where its "
                         "clone will live relative to --root (repeatable)")
    args = ap.parse_args(argv)

    if not EXAMPLE.is_file():
        raise SystemExit(f"engagement.toml.example not found at {EXAMPLE}")

    repos = [parse_repo_spec(s) for s in args.repo]
    if not repos:
        # config must stay loadable (>=1 [[repos]] entry) — emit a
        # placeholder the consultant edits on day 0
        repos = [(f"{args.client}-app", f"{args.client}-app", "")]
        print("note: no --repo given; wrote a placeholder [[repos]] entry — "
              "edit engagement.toml before running any tool")
    names = [n for n, _, _ in repos]
    if len(set(names)) != len(names):
        raise SystemExit(f"duplicate repo names: {names}")

    root = Path(args.root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    done: list[str] = []

    if git_init(root):
        done.append("git init")

    cfg = root / "engagement.toml"
    if cfg.exists():
        print(f"engagement.toml already exists — left untouched: {cfg}")
    else:
        cfg.write_text(render_engagement_toml(args.client, repos))
        done.append("engagement.toml")
        # sanity: the file we just wrote must parse
        with open(cfg, "rb") as fh:
            tomllib.load(fh)

    if ensure_gitignore(root, repos):
        done.append(".gitignore")

    for sub in ("docs/tools", "docs/orchestration"):
        d = root / sub
        d.mkdir(parents=True, exist_ok=True)
        keep = d / ".gitkeep"
        if not keep.exists():
            keep.touch()
            done.append(f"{sub}/.gitkeep")

    recon = root / "RECONCILIATION.md"
    if not recon.exists():
        with open(EXAMPLE, "rb") as fh:
            cutoff = (tomllib.load(fh).get("canonical", {})
                      .get("placeholder_cutoff", "2020-01-01"))
        recon.write_text(RECONCILIATION_STUB.format(client=args.client,
                                                    cutoff=cutoff))
        done.append("RECONCILIATION.md")

    print(f"workspace ready: {root}")
    print("created: " + (", ".join(done) if done else
                         "nothing (already scaffolded)"))
    print("\nnext steps:")
    step = 1
    for name, path, remote in repos:
        src = f"https://github.com/{remote}.git" if remote else "<clone-url>"
        print(f"  {step}. git clone {src} {path}   "
              f"# stays gitignored inside the workspace")
        step += 1
    print(f"  {step}. review engagement.toml — especially "
          f"[canonical].placeholder_cutoff — and RECONCILIATION.md")
    print(f"  {step + 1}. run byte_clean_audit.py to confirm the client "
          f"repos start byte-clean")
    print(f"  {step + 2}. day 1: run the startup-recon skill for the recon "
          f"brief and maturity scorecard")
    return 0


if __name__ == "__main__":
    sys.exit(main())
