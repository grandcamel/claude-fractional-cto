#!/usr/bin/env python3
"""Canonical commit spine — the single source of truth for every artifact.

Methodology (locked in engagement.toml [canonical]; read
references/reconciliation.md before publishing any count):
  - Branch: origin/<default_branch> of each configured repo
  - --no-merges when canonical.no_merges is true (the default)
  - canonical.date_field (author|committer) date, in the recorded timezone
  - ISO weeks (Mon-Sun)
  - Commits dated before canonical.placeholder_cutoff are EXCLUDED from the
    spine and logged to commit_stats_excluded.tsv for audit (scaffolding
    tools sometimes stamp placeholder/epoch-ish dates)
  - Churn via `git log --numstat`; binary files ("-") count as 0

Outputs (default under <root>/<dirs.tools>/, override with --out):
  commit_stats.tsv              repo, hash, date_iso, week, ins, dels, files,
                                author, subject
  commit_stats_excluded.tsv     same columns; the pre-cutoff placeholder rows
  manifests/<repo>_weekly.json  [{week, end, commits, ins, dels}, ...]
  summary.json                  per-repo {commits, ins, dels, net, first,
                                last, excluded_pre_cutoff}
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "lib"))
from engagement_config import load_config

HEADER = "repo\thash\tdate_iso\tweek\tins\tdels\tfiles\tauthor\tsubject\n"


def iso_week(d: date) -> str:
    y, w, _ = d.isocalendar()
    return f"{y}-W{w:02d}"


def week_end(d: date) -> str:
    """Sunday of d's ISO week."""
    return (d + timedelta(days=7 - d.isoweekday())).isoformat()


def commits_for(cfg, repo):
    """Yield one dict per canonical-selector commit, oldest last (git order),
    with churn accumulated from --numstat."""
    date_ph = "%ad" if cfg.date_field == "author" else "%cd"
    cmd = ["git", "-C", str(repo.path), "log", *cfg.log_range_args(repo),
           "--date=iso-strict", f"--pretty=format:@%H|{date_ph}|%an|%s",
           "--numstat"]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        sys.exit(f"git log failed for repo {repo.name!r} at {repo.path}: "
                 f"{proc.stderr.strip()}")
    cur = None
    for line in proc.stdout.splitlines():
        if line.startswith("@"):
            if cur:
                yield cur
            h, iso, an, subj = line[1:].split("|", 3)
            cur = {"hash": h, "iso": iso, "author": an,
                   "subject": subj.replace("\t", " "),
                   "ins": 0, "dels": 0, "files": 0}
        elif line.strip() and cur is not None:
            parts = line.split("\t")
            if len(parts) == 3:
                a, d, _ = parts
                cur["ins"] += int(a) if a != "-" else 0
                cur["dels"] += int(d) if d != "-" else 0
                cur["files"] += 1
    if cur:
        yield cur


def main():
    ap = argparse.ArgumentParser(
        description="Generate the canonical commit spine from engagement.toml")
    ap.add_argument("--config", type=Path, default=None,
                    help="engagement.toml path (default: walk up from cwd)")
    ap.add_argument("--out", type=Path, default=None,
                    help="output directory (default: <root>/<dirs.tools>)")
    args = ap.parse_args()

    cfg = load_config(args.config)
    out = args.out or (cfg.root / cfg.dirs.get("tools", "docs/tools"))
    out.mkdir(parents=True, exist_ok=True)
    (out / "manifests").mkdir(exist_ok=True)

    spine, excluded = [], []
    summary = {}
    for repo in cfg.repos:
        weekly = {}
        tot = {"commits": 0, "ins": 0, "dels": 0, "first": None, "last": None}
        n_excl = 0
        for c in commits_for(cfg, repo):
            day = datetime.fromisoformat(c["iso"]).date()
            row = (repo.name, c["hash"], c["iso"], iso_week(day),
                   c["ins"], c["dels"], c["files"], c["author"], c["subject"])
            if cfg.is_placeholder(day.isoformat()):
                excluded.append(row)
                n_excl += 1
                continue
            spine.append(row)
            w = iso_week(day)
            wk = weekly.setdefault(w, {"week": w, "end": week_end(day),
                                       "commits": 0, "ins": 0, "dels": 0})
            wk["commits"] += 1
            wk["ins"] += c["ins"]
            wk["dels"] += c["dels"]
            tot["commits"] += 1
            tot["ins"] += c["ins"]
            tot["dels"] += c["dels"]
            iso_day = day.isoformat()
            if tot["first"] is None or iso_day < tot["first"]:
                tot["first"] = iso_day
            if tot["last"] is None or iso_day > tot["last"]:
                tot["last"] = iso_day
        tot["net"] = tot["ins"] - tot["dels"]
        tot["excluded_pre_cutoff"] = n_excl
        summary[repo.name] = tot
        manifest = sorted(weekly.values(), key=lambda x: x["week"])
        (out / "manifests" / f"{repo.name}_weekly.json").write_text(
            json.dumps(manifest, indent=1, sort_keys=True) + "\n")

    spine.sort(key=lambda r: (r[0], r[2], r[1]))
    excluded.sort(key=lambda r: (r[0], r[2], r[1]))
    with open(out / "commit_stats.tsv", "w") as f:
        f.write(HEADER)
        f.writelines("\t".join(map(str, r)) + "\n" for r in spine)
    with open(out / "commit_stats_excluded.tsv", "w") as f:
        f.write(HEADER)
        f.writelines("\t".join(map(str, r)) + "\n" for r in excluded)
    (out / "summary.json").write_text(
        json.dumps(summary, indent=1, sort_keys=True) + "\n")
    json.dump(summary, sys.stdout, indent=1, sort_keys=True)
    print()


if __name__ == "__main__":
    main()
