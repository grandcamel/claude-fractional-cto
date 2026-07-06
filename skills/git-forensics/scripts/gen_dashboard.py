#!/usr/bin/env python3
"""Render a self-contained git activity dashboard from the canonical spine.

Reads commit_stats.tsv (produced by gen_commit_stats.py — canonical
methodology: origin/<default_branch>, merge/date/placeholder policy from
engagement.toml [canonical]) and renders a fully offline Chart.js dashboard:
the vendored assets/chart.umd.min.js is inlined, so the output is one HTML
file with zero network dependencies.

Conventions:
  - repos and their colors come from engagement.toml (cfg.repo_color) —
    any number of repos, no hardcoded count
  - daily buckets, the heatmap "local" view, and hour-of-day local charts use
    --tz (IANA name, default UTC, DST-correct); hour-of-day shows both zones
  - per-repo first/last stay in the recorded (canonical) timezone so they
    match summary.json
  - EXTRA.dels are negative (drawn downward); DATA/summary dels are positive
  - hod *_ch churn series = insertions + deletions per hour
  - every chart canvas sits in a fixed-height .chartbox wrapper — this is the
    fix for the Chart.js responsive resize-growth loop; keep it

Internal invariants (run on every build; `--check` runs them and exits):
  - repo set in the data == repos in engagement.toml
  - heat-matrix cell sums (both zones) == weekly totals == total commits
  - cumulative commit series monotonic non-decreasing; cumulative net-LOC
    series consistent with the daily net series
  - per-repo totals match the spine; series lengths match the day axis
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "lib"))
from engagement_config import load_config

ASSETS = Path(__file__).resolve().parents[1] / "assets"


def load_spine(path: Path, tz: ZoneInfo) -> list[dict]:
    if not path.is_file():
        sys.exit(f"spine not found: {path} — run gen_commit_stats.py first")
    rows = []
    with open(path, newline="") as f:
        for r in csv.DictReader(f, delimiter="\t", quoting=csv.QUOTE_NONE):
            d = datetime.fromisoformat(r["date_iso"])
            rows.append({
                "repo": r["repo"],
                "aday": d.date().isoformat(),   # recorded tz (canonical)
                "week": r["week"],
                "utc": d.astimezone(timezone.utc),
                "loc": d.astimezone(tz),
                "ins": int(r["ins"]),
                "dels": int(r["dels"]),
            })
    if not rows:
        sys.exit(f"spine is empty: {path}")
    return rows


def day_range(rows: list[dict]) -> list[str]:
    days = sorted({c["loc"].date() for c in rows})
    d, out = days[0], []
    while d <= days[-1]:
        out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def build(rows: list[dict], repos: list[str]):
    days = day_range(rows)
    idx = {d: i for i, d in enumerate(days)}
    n = len(days)

    per_repo = {r: {"commits": 0, "ins": 0, "dels": 0, "net": 0,
                    "first": None, "last": None} for r in repos}
    by_repo = {r: [0] * n for r in repos}
    day_net = [0] * n
    day_ins = [0] * n
    day_dels = [0] * n
    utc_c, loc_c = [0] * 24, [0] * 24
    utc_ch, loc_ch = [0] * 24, [0] * 24
    heat_loc = [[0] * 24 for _ in range(7)]
    heat_utc = [[0] * 24 for _ in range(7)]
    hod_loc = {r: [0] * 24 for r in repos}
    hod_utc = {r: [0] * 24 for r in repos}

    for c in rows:
        r = c["repo"]
        if r not in per_repo:
            sys.exit(f"spine repo {r!r} not in engagement.toml — regenerate "
                     f"the spine or fix the config")
        i = idx[c["loc"].date().isoformat()]
        p = per_repo[r]
        p["commits"] += 1
        p["ins"] += c["ins"]
        p["dels"] += c["dels"]
        # first/last in the recorded tz so they match summary.json; the day
        # buckets below use --tz (charts are labeled with the zone name)
        a = c["aday"]
        p["first"] = a if p["first"] is None or a < p["first"] else p["first"]
        p["last"] = a if p["last"] is None or a > p["last"] else p["last"]
        by_repo[r][i] += 1
        day_net[i] += c["ins"] - c["dels"]
        day_ins[i] += c["ins"]
        day_dels[i] -= c["dels"]
        hu, hl = c["utc"].hour, c["loc"].hour
        ch = c["ins"] + c["dels"]
        utc_c[hu] += 1
        loc_c[hl] += 1
        utc_ch[hu] += ch
        loc_ch[hl] += ch
        heat_utc[c["utc"].weekday()][hu] += 1
        heat_loc[c["loc"].weekday()][hl] += 1
        hod_loc[r][hl] += 1
        hod_utc[r][hu] += 1

    for p in per_repo.values():
        p["net"] = p["ins"] - p["dels"]
    cum, s = [], 0
    for v in day_net:
        s += v
        cum.append(s)

    data = {"repos": repos, "per_repo": per_repo,
            "hod": {"hours": list(range(24)), "utc_c": utc_c, "loc_c": loc_c,
                    "utc_ch": utc_ch, "loc_ch": loc_ch},
            "daily": {"days": days, "by_repo": by_repo, "net": day_net,
                      "cum": cum},
            "totals": {"commits": sum(p["commits"] for p in per_repo.values()),
                       "ins": sum(p["ins"] for p in per_repo.values()),
                       "dels": sum(p["dels"] for p in per_repo.values())}}
    heat = {"days": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
            "hours": list(range(24)), "loc": heat_loc, "utc": heat_utc,
            "locmax": max(v for row in heat_loc for v in row),
            "utcmax": max(v for row in heat_utc for v in row),
            "loctot": sum(v for row in heat_loc for v in row)}
    extra = {"days": days, "ins": day_ins, "dels": day_dels,
             "hod_loc": hod_loc, "hod_utc": hod_utc}
    return data, heat, extra


def check(data, heat, extra, rows, cfg) -> list[str]:
    """Independent internal invariants — no fixtures, everything is
    cross-checked against itself, the spine rows, and the config."""
    errs = []
    repos = data["repos"]
    total = data["totals"]["commits"]

    # 1. repo set in data == config repos
    cfg_names = sorted(r.name for r in cfg.repos)
    if sorted(repos) != cfg_names:
        errs.append(f"data repos {sorted(repos)} != config repos {cfg_names}")

    # 2. totals cross-checks against the spine rows
    if total != len(rows):
        errs.append(f"totals.commits {total} != spine rows {len(rows)}")
    if data["totals"]["ins"] != sum(r["ins"] for r in rows):
        errs.append("totals.ins != spine ins sum")
    if data["totals"]["dels"] != sum(r["dels"] for r in rows):
        errs.append("totals.dels != spine dels sum")

    # 3. heat-matrix sums equal weekly totals (and therefore total commits)
    weekly = {}
    for r in rows:
        weekly[r["week"]] = weekly.get(r["week"], 0) + 1
    if sum(weekly.values()) != total:
        errs.append("weekly totals != total commits")
    for z in ("loc", "utc"):
        if len(heat[z]) != 7 or any(len(row) != 24 for row in heat[z]):
            errs.append(f"HEAT.{z} not 7x24")
        if sum(v for row in heat[z] for v in row) != sum(weekly.values()):
            errs.append(f"HEAT.{z} cell sum != weekly totals")
    if heat["loctot"] != total:
        errs.append("HEAT.loctot != total commits")

    # 4. daily series: lengths, sums, cumulative consistency/monotonicity
    nd = len(data["daily"]["days"])
    for k in ("net", "cum"):
        if len(data["daily"][k]) != nd:
            errs.append(f"daily.{k} length != days")
    if sorted(data["daily"]["by_repo"]) != sorted(repos):
        errs.append("daily.by_repo keys != repos")
    if any(len(v) != nd for v in data["daily"]["by_repo"].values()):
        errs.append("by_repo series length != days")
    if sum(sum(v) for v in data["daily"]["by_repo"].values()) != total:
        errs.append("daily by_repo sum != total commits")
    day_commits = [sum(data["daily"]["by_repo"][r][i] for r in repos)
                   for i in range(nd)]
    if any(v < 0 for v in day_commits):
        errs.append("negative daily commit count")
    cum_c, s = [], 0
    for v in day_commits:
        s += v
        cum_c.append(s)
    if any(b < a for a, b in zip(cum_c, cum_c[1:])):
        errs.append("cumulative commit series not monotonic non-decreasing")
    s = 0
    for i, v in enumerate(data["daily"]["net"]):
        s += v
        if data["daily"]["cum"][i] != s:
            errs.append(f"daily.cum[{i}] inconsistent with daily.net")
            break

    # 5. per-repo totals internally consistent
    for r in repos:
        p = data["per_repo"][r]
        if p["net"] != p["ins"] - p["dels"]:
            errs.append(f"per_repo[{r}].net != ins - dels")
        if sum(data["daily"]["by_repo"][r]) != p["commits"]:
            errs.append(f"per_repo[{r}].commits != daily series sum")

    # 6. hour-of-day sums and EXTRA sign convention
    for k in ("utc_c", "loc_c", "utc_ch", "loc_ch"):
        if len(data["hod"][k]) != 24:
            errs.append(f"hod.{k} length != 24")
    for k in ("utc_c", "loc_c"):
        if sum(data["hod"][k]) != total:
            errs.append(f"hod.{k} sum != total commits")
    if any(v > 0 for v in extra["dels"]):
        errs.append("EXTRA.dels must be <= 0 (drawn downward)")
    for k in ("hod_loc", "hod_utc"):
        if sorted(extra[k]) != sorted(repos):
            errs.append(f"EXTRA.{k} keys != repos")
        if sum(sum(v) for v in extra[k].values()) != total:
            errs.append(f"EXTRA.{k} sum != total commits")
    return errs


def render(data, heat, extra, cfg, tzname: str, tz) -> str:
    tpl = (ASSETS / "dashboard_template.html").read_text()
    chartjs = (ASSETS / "chart.umd.min.js").read_text()
    repocol = {r.name: cfg.repo_color(r.name) for r in cfg.repos}
    span = f"{min(p['first'] for p in data['per_repo'].values())} → " \
           f"{max(p['last'] for p in data['per_repo'].values())}"
    branches = {f"origin/{r.default_branch}" for r in cfg.repos}
    method = (", ".join(sorted(branches))
              + (", no merges" if cfg.no_merges else ", merges included")
              + f", {cfg.date_field}-date based")
    out = (tpl
           .replace("__DATA__", json.dumps(data, separators=(",", ":"),
                                           sort_keys=True))
           .replace("__HEAT__", json.dumps(heat, separators=(",", ":"),
                                           sort_keys=True))
           .replace("__EXTRA__", json.dumps(extra, separators=(",", ":"),
                                            sort_keys=True))
           .replace("__REPOCOL__", json.dumps(repocol, sort_keys=True))
           .replace("__SPAN__", span)
           .replace("__CLIENT__", cfg.client)
           .replace("__NREPOS__", str(len(cfg.repos)))
           .replace("__METHOD__", method)
           .replace("__TZNAME__", tzname)
           .replace("__GENERATED__", datetime.now(tz).date().isoformat())
           .replace("__CHARTJS__", chartjs))
    for ph in ("__DATA__", "__HEAT__", "__EXTRA__", "__REPOCOL__"):
        assert ph not in out, f"unresolved template placeholder {ph}"
    return out


def main():
    ap = argparse.ArgumentParser(
        description="Render the git activity dashboard from the canonical "
                    "spine (single offline HTML file)")
    ap.add_argument("--config", type=Path, default=None,
                    help="engagement.toml path (default: walk up from cwd)")
    ap.add_argument("--out", type=Path, default=None,
                    help="output directory (default: <root>/<dirs.tools>)")
    ap.add_argument("--spine", type=Path, default=None,
                    help="spine TSV path (default: <out>/commit_stats.tsv)")
    ap.add_argument("--tz", default="UTC",
                    help="IANA timezone for the local views (default UTC)")
    ap.add_argument("--check", action="store_true",
                    help="run internal invariants only; write nothing")
    args = ap.parse_args()

    cfg = load_config(args.config)
    out = args.out or (cfg.root / cfg.dirs.get("tools", "docs/tools"))
    spine_path = args.spine or (out / "commit_stats.tsv")
    try:
        tz = ZoneInfo(args.tz)
    except Exception:
        sys.exit(f"unknown timezone: {args.tz!r}")

    rows = load_spine(spine_path, tz)
    repos = [r.name for r in cfg.repos]
    data, heat, extra = build(rows, repos)
    errs = check(data, heat, extra, rows, cfg)
    if errs:
        print("INVARIANT CHECK FAILED:", file=sys.stderr)
        for e in errs:
            print("  -", e, file=sys.stderr)
        sys.exit(1)
    if args.check:
        print(f"check passed: {data['totals']['commits']} commits across "
              f"{len(repos)} repos, {len(data['daily']['days'])} days")
        return

    out.mkdir(parents=True, exist_ok=True)
    html_path = out / "git_activity_dashboard.html"
    html_path.write_text(render(data, heat, extra, cfg, args.tz, tz))
    print(f"wrote {html_path} ({html_path.stat().st_size:,} bytes) — "
          f"invariants passed")
    print(f"{'repo':<28}{'commits':>10}{'+lines':>12}{'-lines':>12}")
    for r in repos:
        p = data["per_repo"][r]
        print(f"{r:<28}{p['commits']:>10}{p['ins']:>12}{p['dels']:>12}")
    t = data["totals"]
    print(f"{'TOTAL':<28}{t['commits']:>10}{t['ins']:>12}{t['dels']:>12}")


if __name__ == "__main__":
    main()
