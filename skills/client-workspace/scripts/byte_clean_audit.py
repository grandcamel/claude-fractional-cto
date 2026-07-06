#!/usr/bin/env python3
"""Byte-clean audit: prove that no client repo was touched.

Consultants NEVER commit to client repos. Tool artifacts belong in the
analysis repo (or, for repo-local scratch that must not travel, in the client
repo's `.git/info/exclude`). This audit enforces that rule for every repo in
engagement.toml:

  1. `git status --porcelain` must be empty (no modified, staged, or
     untracked files), and
  2. `git log origin/<default_branch>..HEAD --oneline` must be empty (no
     local-only commits ahead of the client's remote).

Usage:
    python3 byte_clean_audit.py [--config PATH]

Prints PASS/VIOLATION per repo with details; exits nonzero on any violation.
Run it routinely, and always before syncing anything with the client.
Stdlib only.
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

# scripts/ -> client-workspace/ -> skills/ -> plugin root
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "lib"))

from engagement_config import Config, Repo, load_config  # noqa: E402


def _git(repo: Path, *args: str) -> tuple[int, str]:
    r = subprocess.run(["git", "-C", str(repo), *args],
                       capture_output=True, text=True)
    return r.returncode, (r.stdout + r.stderr).strip()


def audit_repo(repo: Repo) -> list[str]:
    """Return a list of violation details; empty list means byte-clean."""
    if not (repo.path / ".git").exists():
        return [f"not a git clone: {repo.path} (clone it into the "
                f"workspace first)"]

    problems: list[str] = []

    rc, status = _git(repo.path, "status", "--porcelain")
    if rc != 0:
        problems.append(f"git status failed: {status}")
    elif status:
        entries = status.splitlines()
        shown = "\n".join(f"      {e}" for e in entries[:20])
        more = "" if len(entries) <= 20 else f"\n      … {len(entries) - 20} more"
        problems.append(f"dirty working tree ({len(entries)} path(s)):\n"
                        f"{shown}{more}")

    upstream = f"origin/{repo.default_branch}"
    rc, _ = _git(repo.path, "rev-parse", "--verify", "--quiet", upstream)
    if rc != 0:
        problems.append(f"{upstream} not found — fetch the remote before "
                        f"auditing (cannot verify local-only commits)")
    else:
        rc, ahead = _git(repo.path, "log", f"{upstream}..HEAD", "--oneline")
        if rc != 0:
            problems.append(f"git log {upstream}..HEAD failed: {ahead}")
        elif ahead:
            commits = ahead.splitlines()
            shown = "\n".join(f"      {c}" for c in commits[:20])
            problems.append(f"local-only commits ahead of {upstream} "
                            f"({len(commits)}):\n{shown}")

    return problems


def run_audit(cfg: Config) -> int:
    print(f"byte-clean audit — {len(cfg.repos)} repo(s), "
          f"config: {cfg.root / 'engagement.toml'}")
    violations = 0
    for repo in cfg.repos:
        problems = audit_repo(repo)
        if problems:
            violations += 1
            print(f"VIOLATION  {repo.name}  ({repo.path})")
            for p in problems:
                print(f"    - {p}")
        else:
            print(f"PASS       {repo.name}")
    if violations:
        print(f"\nresult: {violations} violation(s) in {len(cfg.repos)} "
              f"repo(s) — client repos must stay byte-clean; move artifacts "
              f"to the analysis repo or .git/info/exclude")
    else:
        print(f"\nresult: all {len(cfg.repos)} repo(s) byte-clean")
    return 1 if violations else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--config", type=Path, default=None,
                    help="path to engagement.toml (default: nearest one "
                         "walking upward from cwd)")
    args = ap.parse_args(argv)
    cfg = load_config(args.config)
    return run_audit(cfg)


if __name__ == "__main__":
    sys.exit(main())
