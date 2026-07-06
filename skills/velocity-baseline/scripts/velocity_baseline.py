#!/usr/bin/env python3
"""Velocity baseline: Durable Delivery Rate (DDR) and churn waste from git alone.

Tier 1 (spine arithmetic): per repo x ISO-week gross churn — insertions,
deletions, net, churn intensity and the Nagappan-Ball relative-churn family
adapted to numstat-only inputs (M5 churn/net, M7 churned/deleted). The spine
comes either from a TSV produced by the git-forensics skill (--spine PATH,
columns: repo, week, ins, dels[, files]) or, when absent, is mined directly
from `git log --numstat` so this skill never blocks on another skill's output.

Tier 2 (blame at the analysis ref): every surviving source line is attributed
to the ISO week of the commit that LAST touched it (standard git-blame
provenance). DDR = surviving source lines / written source lines; churn-waste
share = 1 - DDR. Per repo and portfolio.

Method notes (defensible, documented):
  - "Source" excludes generated/vendored files via the engagement config
    (cfg.is_source / cfg.is_generated) so durable output is not inflated by
    lockfiles or codegen.
  - Commits dated before [canonical].placeholder_cutoff are excluded from
    every metric (both numerator and denominator).
  - Survival is measured to the blame ref, [canonical].blame_ref (default
    "HEAD" — the local analysis checkout, matching the original methodology;
    set blame_ref = "origin/{default_branch}" to pin survival to the fetched
    remote tip instead). Either way it is a right-censored LOWER BOUND on
    fixed-horizon survival for recent weeks — conservative for a client
    baseline. Report the caveat.
  - Invariant: durable (surviving) source lines <= written source lines, per
    repo and portfolio. `assemble` fails loudly (exit 2) when violated.

Usage:
  velocity_baseline.py all      --config engagement.toml [--repos a,b] [--out DIR]
  velocity_baseline.py tier1    --config ... [--spine spine.tsv]
  velocity_baseline.py numstat  --config ... [--repos a,b]
  velocity_baseline.py blame    --config ... [--repos a,b]   # slow on big repos
  velocity_baseline.py assemble --config ... [--repos a,b]
  velocity_baseline.py crossval --config ... --labels labels.json

Outputs (JSON family) under <root>/<dirs.tools>/velocity/ (or --out):
  tier1_weekly.json, numstat_<repo>.json, blame_<repo>.json, results.json,
  crossval.json

crossval labels format (JSON list; "repo" optional):
  [{"week": "2026-W07", "repo": "acme-app",
    "features": 4, "bugs": 1, "refactors": 2, "dropped": 0}, ...]
Validation logic: high-M7 weeks should be feature-heavy; high churn-intensity
weeks should carry more bugfix/refactor/dropped work (Spearman rank corr).
"""
from __future__ import annotations

import argparse
import csv
import json
import subprocess
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "lib"))
from engagement_config import SRC_EXT, Config, Repo, load_config  # noqa: E402


def iso_week(d: date) -> str:
    y, w, _ = d.isocalendar()
    return f"{y}-W{w:02d}"


def git(repo_path: Path, *args: str) -> str:
    out = subprocess.run(["git", "-C", str(repo_path), *args],
                         capture_output=True, text=True)
    if out.returncode != 0:
        raise RuntimeError(f"git {' '.join(args[:3])} ... failed in {repo_path}: "
                           f"{out.stderr.strip()}")
    return out.stdout


def has_src_ext(path: str) -> bool:
    dot = path.rfind(".")
    return dot != -1 and path[dot:].lower() in SRC_EXT


def numstat_path(p: str) -> str:
    """Normalize rename-style numstat paths ('dir/{old => new}/f.ts')."""
    if " => " not in p:
        return p
    if "{" in p and "}" in p:
        pre, rest = p.split("{", 1)
        mid, post = rest.split("}", 1)
        new = mid.split(" => ", 1)[1]
        return (pre + new + post).replace("//", "/")
    return p.split(" => ", 1)[1]


def check_invariant(durable: int, written: int, label: str) -> None:
    """Sanity gate: surviving source lines can never exceed written source
    lines for the same window. A violation means the blame numerator and the
    numstat denominator disagree (wrong ref, wrong cutoff, or a broken run) —
    never publish numbers past this error."""
    if durable > written:
        raise ValueError(f"invariant violated ({label}): "
                         f"durable={durable} > written={written}")


def commit_date(cfg: Config, author_iso: str, committer_iso: str) -> date:
    iso = author_iso if cfg.date_field == "author" else (committer_iso or author_iso)
    return datetime.fromisoformat(iso).date()


def walk_log_numstat(cfg: Config, repo: Repo):
    """Yield (week, [(ins, dels, path), ...]) per in-window commit on the
    canonical ref. Placeholder-dated commits are dropped."""
    out = git(repo.path, "log", *cfg.log_range_args(repo),
              "--pretty=@%aI%x09%cI", "--numstat")
    week, files = None, []
    started = False
    for line in out.splitlines():
        if line.startswith("@"):
            if started and week is not None:
                yield week, files
            started = True
            dates = line[1:].split("\t")
            d = commit_date(cfg, dates[0], dates[1] if len(dates) > 1 else "")
            week = None if cfg.is_placeholder(d.isoformat()) else iso_week(d)
            files = []
        elif week is not None and line.strip():
            parts = line.split("\t")
            if len(parts) != 3:
                continue
            a, dl, path = parts
            if a == "-" or dl == "-":
                continue
            files.append((int(a), int(dl), numstat_path(path)))
    if started and week is not None:
        yield week, files


# ---------------- spine ----------------

def mine_spine(cfg: Config, repos: list[Repo]) -> list[dict]:
    """Vendored minimal spine miner: one row per in-window commit."""
    rows = []
    for repo in repos:
        for week, files in walk_log_numstat(cfg, repo):
            rows.append({"repo": repo.name, "week": week,
                         "ins": sum(f[0] for f in files),
                         "dels": sum(f[1] for f in files),
                         "files": len(files)})
    return rows


def read_spine(path: Path, repo_names: set[str]) -> list[dict]:
    """Read a spine TSV (e.g. from the git-forensics skill). Required columns:
    repo, week, ins, dels; optional: files. Extra columns ignored."""
    rows = []
    with open(path, newline="") as fh:
        reader = csv.DictReader(fh, delimiter="\t")
        need = {"repo", "week", "ins", "dels"}
        have = set(reader.fieldnames or [])
        if not need <= have:
            raise ValueError(f"spine TSV {path} missing columns "
                             f"{sorted(need - have)}; omit --spine to mine git "
                             f"directly")
        for r in reader:
            if r["repo"] not in repo_names:
                continue
            rows.append({"repo": r["repo"], "week": r["week"],
                         "ins": int(r["ins"]), "dels": int(r["dels"]),
                         "files": int(r.get("files") or 0)})
    return rows


# ---------------- Tier 1 ----------------

def tier1(cfg: Config, repos: list[Repo], out: Path, spine_path: str | None):
    if spine_path:
        rows = read_spine(Path(spine_path), {r.name for r in repos})
        src = f"spine TSV {spine_path}"
    else:
        rows = mine_spine(cfg, repos)
        src = "git log --numstat (mined directly; no spine TSV supplied)"

    wk = defaultdict(lambda: {"ins": 0, "dels": 0, "commits": 0, "files": 0})
    for r in rows:
        k = (r["repo"], r["week"])
        wk[k]["ins"] += r["ins"]
        wk[k]["dels"] += r["dels"]
        wk[k]["commits"] += 1
        wk[k]["files"] += r["files"]

    weekly = []
    for (repo, week), v in sorted(wk.items()):
        ins, dels = v["ins"], v["dels"]
        churned = ins + dels
        net = ins - dels
        # Nagappan-Ball relative-churn family (ICSE 2005), adapted to the
        # numstat-only measures available retroactively:
        m5 = churned / max(net, 1) if net > 0 else None   # churn/net magnitude
        m7 = ins / max(dels, 1)                           # feature-vs-fix signal
        ci = churned / max(ins, 1)                        # churn intensity
        weekly.append({
            "repo": repo, "week": week, "commits": v["commits"],
            "ins": ins, "dels": dels, "churned": churned, "net": net,
            "churn_intensity": round(ci, 3),
            "M5_churn_over_net": round(m5, 3) if m5 is not None else None,
            "M7_churned_over_deleted": round(m7, 3),
            "files_touched": v["files"],
        })
    (out / "tier1_weekly.json").write_text(json.dumps(weekly, indent=1) + "\n")
    print(f"tier1: {len(weekly)} repo-weeks from {src}")
    for repo in repos:
        rr = [x for x in weekly if x["repo"] == repo.name]
        ti = sum(x["ins"] for x in rr)
        td = sum(x["dels"] for x in rr)
        print(f"  {repo.name:<24} weeks={len(rr):>3} ins={ti:>9,} dels={td:>9,} "
              f"net={ti - td:>9,}")


# -------- source-only numstat (clean DDR denominator) --------

def numstat_repo(cfg: Config, repo: Repo, out: Path):
    """Per ISO-week source vs generated ins/dels, so the DDR denominator
    (source insertions) matches the blame numerator, and so the generated-churn
    share (codegen, lockfiles) can be reported."""
    wk = defaultdict(lambda: {"src_ins": 0, "src_dels": 0,
                              "gen_ins": 0, "gen_dels": 0})
    for week, files in walk_log_numstat(cfg, repo):
        for ai, di, path in files:
            b = wk[week]
            if cfg.is_source(path):
                b["src_ins"] += ai
                b["src_dels"] += di
            elif has_src_ext(path) and cfg.is_generated(path):
                b["gen_ins"] += ai
                b["gen_dels"] += di
    (out / f"numstat_{repo.name}.json").write_text(
        json.dumps(dict(sorted(wk.items())), indent=1) + "\n")
    tsi = sum(v["src_ins"] for v in wk.values())
    tgi = sum(v["gen_ins"] for v in wk.values())
    print(f"numstat {repo.name}: source ins={tsi:,} generated ins={tgi:,} "
          f"({tgi / max(tsi + tgi, 1) * 100:.0f}% of tracked-text insertions "
          f"are generated)")


# ---------------- Tier 2 (blame) ----------------

def _blame_dates(cfg: Config, repo: Repo, ref: str, path: str) -> list[date]:
    """Per surviving line, the date of the commit that last touched it."""
    tkey = ("author-time " if cfg.date_field == "author" else "committer-time ")
    zkey = ("author-tz " if cfg.date_field == "author" else "committer-tz ")
    try:
        out = git(repo.path, "blame", "--line-porcelain", ref, "--", path)
    except RuntimeError:
        return []
    dates = []
    t, z = None, None
    for line in out.splitlines():
        if line.startswith(tkey):
            t = int(line[len(tkey):])
        elif line.startswith(zkey):
            z = line[len(zkey):]
        elif line.startswith("\t"):
            if t is None:
                continue
            sign = -1 if z and z.startswith("-") else 1
            hh = int(z[1:3]) if z and len(z) >= 5 else 0
            mm = int(z[3:5]) if z and len(z) >= 5 else 0
            tz = timezone(sign * timedelta(hours=hh, minutes=mm))
            dates.append(datetime.fromtimestamp(t, tz).date())
            t, z = None, None
    return dates


def blame_repo(cfg: Config, repo: Repo, out: Path):
    ref = cfg.blame_ref.replace("{default_branch}", repo.default_branch)
    all_files = [f for f in git(repo.path, "ls-tree", "-r", "--name-only",
                                ref).splitlines() if f]
    src_files = sorted(f for f in all_files if cfg.is_source(f))
    gen_files = sorted(f for f in all_files
                       if has_src_ext(f) and cfg.is_generated(f))

    surv = defaultdict(int)          # week -> surviving source lines
    surv_gen = defaultdict(int)      # week -> surviving generated lines
    pre_cutoff = 0
    total_src = total_gen = 0
    for path in src_files:
        for d in _blame_dates(cfg, repo, ref, path):
            if cfg.is_placeholder(d.isoformat()):
                pre_cutoff += 1
            else:
                surv[iso_week(d)] += 1
                total_src += 1
    for path in gen_files:
        for d in _blame_dates(cfg, repo, ref, path):
            if not cfg.is_placeholder(d.isoformat()):
                surv_gen[iso_week(d)] += 1
                total_gen += 1

    result = {
        "repo": repo.name,
        "ref": ref,
        "n_source_files": len(src_files),
        "n_generated_files": len(gen_files),
        "surviving_source_lines": total_src,
        "survivors_pre_cutoff": pre_cutoff,
        "surviving_generated_lines": total_gen,
        "survivors_by_week": dict(sorted(surv.items())),
        "survivors_generated_by_week": dict(sorted(surv_gen.items())),
    }
    (out / f"blame_{repo.name}.json").write_text(
        json.dumps(result, indent=1) + "\n")
    print(f"blame {repo.name}: {len(src_files)} src files, {total_src:,} "
          f"surviving in-window source lines ({pre_cutoff:,} pre-cutoff, "
          f"{total_gen:,} generated)")


# ---------------- assemble ----------------

def assemble(cfg: Config, repos: list[Repo], out: Path):
    t1 = {}
    t1_path = out / "tier1_weekly.json"
    if t1_path.is_file():
        for r in json.loads(t1_path.read_text()):
            t1[(r["repo"], r["week"])] = r

    result = {
        "generated_by": "velocity-baseline skill / velocity_baseline.py",
        "client": cfg.client,
        "method": ("DDR = surviving source lines attributed by git blame at "
                   f"the blame ref ({cfg.blame_ref}; week of last touch, "
                   f"{cfg.date_field}-date) / source-only insertions that week "
                   "(git numstat, generated/vendored files excluded). Survival "
                   "is to the blame ref: a right-censored lower bound on "
                   "fixed-horizon survival. Churn-waste = 1 - DDR is a GROSS "
                   "upper bound on true rework."),
        "repos": {},
        "portfolio": {},
    }
    port = {"src_ins": 0, "surv": 0, "all_ins": 0, "gen_ins": 0}
    for repo in repos:
        bf = out / f"blame_{repo.name}.json"
        nf = out / f"numstat_{repo.name}.json"
        if not bf.is_file() or not nf.is_file():
            print(f"assemble: skipping {repo.name} (run numstat+blame first)")
            continue
        b = json.loads(bf.read_text())
        ns = json.loads(nf.read_text())
        weeks = sorted(set(ns) | set(b["survivors_by_week"]))
        series = []
        src_ins_tot = surv_tot = dels_tot = gen_ins_tot = all_ins_tot = 0
        for w in weeks:
            nrow = ns.get(w, {"src_ins": 0, "src_dels": 0, "gen_ins": 0})
            row = t1.get((repo.name, w))
            src_ins = nrow["src_ins"]
            sv = b["survivors_by_week"].get(w, 0)
            src_ins_tot += src_ins
            surv_tot += sv
            dels_tot += nrow.get("src_dels", 0)
            gen_ins_tot += nrow.get("gen_ins", 0)
            all_ins_tot += row["ins"] if row else 0
            series.append({
                "week": w, "source_ins": src_ins, "surviving_source": sv,
                "ddr": round(min(sv / src_ins, 1.0), 3) if src_ins else None,
                "M7": row["M7_churned_over_deleted"] if row else None,
                "churn_intensity": row["churn_intensity"] if row else None,
            })
        check_invariant(surv_tot, src_ins_tot, f"repo {repo.name}")
        result["repos"][repo.name] = {
            "source_ins_total": src_ins_tot,
            "source_dels_total": dels_tot,
            "all_ins_total": all_ins_tot,
            "generated_ins_total": gen_ins_tot,
            "durable_source_lines": surv_tot,
            "surviving_source_lines_at_ref":
                b["surviving_source_lines"] + b["survivors_pre_cutoff"],
            "durable_delivery_rate":
                round(surv_tot / src_ins_tot, 4) if src_ins_tot else None,
            "churn_waste_share":
                round(1 - surv_tot / src_ins_tot, 4) if src_ins_tot else None,
            "generated_churn_share_of_text":
                round(gen_ins_tot / max(src_ins_tot + gen_ins_tot, 1), 4),
            "n_source_files": b["n_source_files"],
            "weekly": series,
        }
        port["src_ins"] += src_ins_tot
        port["surv"] += surv_tot
        port["all_ins"] += all_ins_tot
        port["gen_ins"] += gen_ins_tot

    check_invariant(port["surv"], port["src_ins"], "portfolio")
    result["portfolio"] = {
        "source_ins_total": port["src_ins"],
        "all_ins_total": port["all_ins"],
        "generated_ins_total": port["gen_ins"],
        "total_surviving_source": port["surv"],
        "durable_delivery_rate":
            round(port["surv"] / port["src_ins"], 4) if port["src_ins"] else None,
        "churn_waste_share":
            round(1 - port["surv"] / port["src_ins"], 4) if port["src_ins"] else None,
    }
    (out / "results.json").write_text(json.dumps(result, indent=1) + "\n")
    p = result["portfolio"]
    print(f"portfolio DDR={p['durable_delivery_rate']} "
          f"waste={p['churn_waste_share']} (written {p['source_ins_total']:,} "
          f"/ surviving {p['total_surviving_source']:,})")
    for name, r in result["repos"].items():
        print(f"  {name:<24} DDR={r['durable_delivery_rate']} "
              f"waste={r['churn_waste_share']} "
              f"gen%={r['generated_churn_share_of_text']}")


# ---------------- crossval ----------------

def _spearman(xs: list, ys: list) -> float:
    def rank(v):
        order = sorted(range(len(v)), key=lambda i: v[i])
        r = [0.0] * len(v)
        i = 0
        while i < len(v):
            j = i
            while j + 1 < len(v) and v[order[j + 1]] == v[order[i]]:
                j += 1
            avg = (i + j) / 2 + 1
            for k in range(i, j + 1):
                r[order[k]] = avg
            i = j + 1
        return r
    rx, ry = rank(xs), rank(ys)
    n = len(xs)
    mx, my = sum(rx) / n, sum(ry) / n
    num = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    den = (sum((a - mx) ** 2 for a in rx)
           * sum((b - my) ** 2 for b in ry)) ** 0.5
    return num / den if den else 0.0


def crossval(cfg: Config, out: Path, labels_path: str | None):
    """Cross-validate the churn metrics against independently derived weekly
    work labels (feature/bug/refactor/dropped counts). Retains the M-family
    validation from the methodology: rho(M7, feature_ratio) should be positive,
    rho(churn_intensity, rework_ratio) should be positive."""
    if not labels_path or not Path(labels_path).is_file():
        stub = {"n_weeks_matched": 0,
                "note": "no --labels file provided; crossval skipped. Supply "
                        "a JSON list of {week, repo?, features, bugs, "
                        "refactors, dropped} rows to validate M7 / "
                        "churn-intensity against ground-truth labels."}
        (out / "crossval.json").write_text(json.dumps(stub, indent=1) + "\n")
        print("crossval: no labels file; wrote stub")
        return
    labels = json.loads(Path(labels_path).read_text())
    tier1_rows = json.loads((out / "tier1_weekly.json").read_text())
    pairs = []
    for row in tier1_rows:
        match = None
        for lab in labels:
            if lab["week"] != row["week"]:
                continue
            if lab.get("repo") and lab["repo"] != row["repo"]:
                continue
            match = lab
            break
        if not match:
            continue
        cats = {k: int(match.get(k, 0))
                for k in ("features", "bugs", "refactors", "dropped")}
        total = sum(cats.values())
        if total == 0:
            continue
        pairs.append({
            "repo": row["repo"], "week": row["week"],
            "M7": row["M7_churned_over_deleted"],
            "churn_intensity": row["churn_intensity"],
            "feature_ratio": round(cats["features"] / total, 3),
            "rework_ratio": round(
                (cats["bugs"] + cats["refactors"] + cats["dropped"]) / total, 3),
        })
    res = {
        "n_weeks_matched": len(pairs),
        "spearman_M7_vs_featureRatio":
            round(_spearman([p["M7"] for p in pairs],
                            [p["feature_ratio"] for p in pairs]), 3)
            if len(pairs) >= 2 else None,
        "spearman_churnIntensity_vs_reworkRatio":
            round(_spearman([p["churn_intensity"] for p in pairs],
                            [p["rework_ratio"] for p in pairs]), 3)
            if len(pairs) >= 2 else None,
        "pairs": pairs,
    }
    (out / "crossval.json").write_text(json.dumps(res, indent=1) + "\n")
    print(f"crossval: matched {len(pairs)} repo-weeks; "
          f"rho(M7, feature_ratio)={res['spearman_M7_vs_featureRatio']}, "
          f"rho(churn_intensity, rework_ratio)="
          f"{res['spearman_churnIntensity_vs_reworkRatio']}")


# ---------------- CLI ----------------

def select_repos(cfg: Config, names_csv: str | None) -> list[Repo]:
    if not names_csv:
        return list(cfg.repos)
    return [cfg.repo(n.strip()) for n in names_csv.split(",") if n.strip()]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("command", nargs="?", default="all",
                    choices=["all", "tier1", "numstat", "blame", "assemble",
                             "crossval"])
    ap.add_argument("--config", help="path to engagement.toml "
                                     "(default: nearest, walking upward)")
    ap.add_argument("--out", help="output dir "
                                  "(default <root>/<dirs.tools>/velocity)")
    ap.add_argument("--repos", help="comma-separated subset of repo names "
                                    "(blame is slow on big repos)")
    ap.add_argument("--spine", help="optional spine TSV from the git-forensics "
                                    "skill (repo, week, ins, dels[, files])")
    ap.add_argument("--labels", help="weekly work-labels JSON for crossval")
    args = ap.parse_args(argv)

    try:
        cfg = load_config(args.config)
        out = (Path(args.out) if args.out
               else cfg.root / cfg.dirs.get("tools", "docs/tools") / "velocity")
        out.mkdir(parents=True, exist_ok=True)
        repos = select_repos(cfg, args.repos)

        if args.command in ("all", "tier1"):
            tier1(cfg, repos, out, args.spine)
        if args.command in ("all", "numstat"):
            for repo in repos:
                numstat_repo(cfg, repo, out)
        if args.command in ("all", "blame"):
            for repo in repos:
                blame_repo(cfg, repo, out)
        if args.command in ("all", "assemble"):
            assemble(cfg, repos, out)
        if args.command in ("all", "crossval"):
            crossval(cfg, out, args.labels)
    except (ValueError, RuntimeError) as e:
        print(f"FATAL: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
