#!/usr/bin/env python3
"""Evolution fan-out manifest builder — bounded work units for diff agents.

Reads the canonical spine TSV (never git directly) and, for every active ISO
week of every repo, emits one or more shard records. Dense weeks (more than
--max-commits-per-shard commits) are segmented into several contiguous
shards so each downstream deep-diff agent gets a bounded slice; see
references/evolution-fanout.md for how the shards are consumed.

Each shard carries the top-N highest-churn commit SHAs of its slice
(churn = ins + dels from the spine rows) so agents know where to point
`git show` first.

Output (default under <root>/<dirs.tools>/, override with --out):
  evolution_manifest.json — sorted list of
    {repo, week, shard, n_shards, commits, ins, dels,
     top_commits: [{sha, churn, subject}, ...]}
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "lib"))
from engagement_config import load_config


def load_spine(path: Path) -> list[dict]:
    if not path.is_file():
        sys.exit(f"spine not found: {path} — run gen_commit_stats.py first")
    rows = []
    with open(path, newline="") as f:
        for r in csv.DictReader(f, delimiter="\t", quoting=csv.QUOTE_NONE):
            rows.append({"repo": r["repo"], "sha": r["hash"],
                         "iso": r["date_iso"], "week": r["week"],
                         "ins": int(r["ins"]), "dels": int(r["dels"]),
                         "subject": r["subject"]})
    return rows


def partition(n: int, max_per: int) -> list[int]:
    """Split n items into the fewest slices of at most max_per, sizes as
    even as possible (never empty)."""
    n_shards = max(1, -(-n // max_per))
    base, rem = divmod(n, n_shards)
    return [base + 1] * rem + [base] * (n_shards - rem)


def build(rows: list[dict], top_n: int, max_per: int) -> list[dict]:
    groups: dict[tuple[str, str], list[dict]] = {}
    for row in rows:
        groups.setdefault((row["repo"], row["week"]), []).append(row)

    shards = []
    for repo, week in sorted(groups):
        commits = sorted(groups[(repo, week)],
                         key=lambda r: (r["iso"], r["sha"]))
        sizes = partition(len(commits), max_per)
        pos = 0
        for i, size in enumerate(sizes):
            sl = commits[pos:pos + size]
            pos += size
            top = sorted(sl, key=lambda r: (-(r["ins"] + r["dels"]),
                                            r["iso"], r["sha"]))[:top_n]
            shards.append({
                "repo": repo,
                "week": week,
                "shard": i + 1,
                "n_shards": len(sizes),
                "commits": len(sl),
                "ins": sum(r["ins"] for r in sl),
                "dels": sum(r["dels"] for r in sl),
                "top_commits": [{"sha": r["sha"],
                                 "churn": r["ins"] + r["dels"],
                                 "subject": r["subject"]} for r in top],
            })
    return shards


def main():
    ap = argparse.ArgumentParser(
        description="Build evolution_manifest.json (fan-out shards) from the "
                    "canonical spine TSV")
    ap.add_argument("--config", type=Path, default=None,
                    help="engagement.toml path (default: walk up from cwd)")
    ap.add_argument("--out", type=Path, default=None,
                    help="output directory (default: <root>/<dirs.tools>)")
    ap.add_argument("--spine", type=Path, default=None,
                    help="spine TSV path (default: <out>/commit_stats.tsv)")
    ap.add_argument("--top", type=int, default=6,
                    help="highest-churn commits listed per shard (default 6)")
    ap.add_argument("--max-commits-per-shard", type=int, default=120,
                    help="segment weeks denser than this into multiple "
                         "shards (default 120)")
    args = ap.parse_args()
    if args.max_commits_per_shard < 1:
        sys.exit("--max-commits-per-shard must be >= 1")

    cfg = load_config(args.config)
    out = args.out or (cfg.root / cfg.dirs.get("tools", "docs/tools"))
    out.mkdir(parents=True, exist_ok=True)
    spine_path = args.spine or (out / "commit_stats.tsv")

    rows = load_spine(spine_path)
    known = {r.name for r in cfg.repos}
    strays = sorted({r["repo"] for r in rows} - known)
    if strays:
        print(f"warning: spine repos not in engagement.toml: {strays}",
              file=sys.stderr)

    shards = build(rows, args.top, args.max_commits_per_shard)
    (out / "evolution_manifest.json").write_text(
        json.dumps(shards, indent=1, sort_keys=True) + "\n")
    n_weeks = len({(s["repo"], s["week"]) for s in shards})
    n_split = len({(s["repo"], s["week"]) for s in shards
                   if s["n_shards"] > 1})
    print(f"wrote {out / 'evolution_manifest.json'}: {len(shards)} shards "
          f"across {n_weeks} repo-weeks ({n_split} weeks segmented)")


if __name__ == "__main__":
    main()
