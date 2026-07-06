#!/usr/bin/env python3
"""Surgical section-assembler for the codebase-evolution markdown doc.

Merges per-repo synthesis + week sections (produced by the agent fan-out in
references/evolution-fanout.md) into one evolution doc. Every section sits
between stable HTML-comment anchors, so later runs update any one section in
place — replace a week, refresh a repo's synthesis, swap the executive
overview — without disturbing the rest of the document.

Usage: assemble_evolution.py RESULTS_JSON [--config P] [--out D] [--doc P]

RESULTS_JSON shape (all parts optional; only what is present is updated):
  {
    "overview": "cross-repo executive overview (markdown)",
    "repos": {
      "<repo>": {
        "tagline": "one-line product description",
        "synthesis": {"narrative": "...",
                      "phases": [{"title": ..., "span": ..., "summary": ...}],
                      "major_themes": ["..."],
                      "key_inflections": ["..."]},
        "weeks": [{"week": "2025-W07", "summary": "...",
                   "features_added": [], "bugs_fixed": [], "refactors": [],
                   "dropped": [], "notable_commits": [{"sha":..., "desc":...}]}]
      }
    }
  }

Anchors (never hand-edit the marker lines):
  gf:overview      the executive overview block
  gf:repo:NAME     one repo section (heading, stat line, synthesis, weeks)
  gf:synth:NAME    the synthesis region inside a repo section
  gf:week:NAME:WW  one week block inside the week-by-week list

Week commit/ins/dels stat figures are taken from the spine artifacts
(summary.json + manifests/), never trusted from the results JSON, so every
published number total-matches the spine (references/reconciliation.md).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "lib"))
from engagement_config import load_config

WEEK_RE = r"\d{4}-W\d{2}"


def fmt(n) -> str:
    return f"{n:,}"


def monday_of(week: str) -> str:
    y, w = week.split("-W")
    return date.fromisocalendar(int(y), int(w), 1).isoformat()


def sunday_of(week: str) -> str:
    y, w = week.split("-W")
    return date.fromisocalendar(int(y), int(w), 7).isoformat()


def sanitize(text: str) -> str:
    """Strip tool-call XML tags that occasionally leak out of agent-produced
    narrative text (see references/evolution-fanout.md, operational traps)."""
    text = re.sub(r"</?(?:parameter|function_calls|invoke|function)[^>]*>",
                  "", text)
    text = re.sub(r"<function_results>.*?</function_results>", "", text,
                  flags=re.S)
    return text


def render_week(repo: str, w: dict, manifest_weeks: dict) -> str:
    week = w["week"]
    stats = manifest_weeks.get(week)
    if manifest_weeks and stats is None:
        sys.exit(f"week {week} for repo {repo!r} is not in the weekly "
                 f"manifest — results must only cover spine weeks")
    commits = (stats or w).get("commits", 0)
    ins = (stats or w).get("ins", 0)
    dels = (stats or w).get("dels", 0)
    monday = w.get("monday") or monday_of(week)
    end = (stats or {}).get("end") or w.get("end") or sunday_of(week)
    unit = "commit" if commits == 1 else "commits"
    out = [f"<!-- gf:week:{repo}:{week}:start -->",
           f"#### {monday} → {end} · {commits} {unit} · "
           f"+{fmt(ins)}/-{fmt(dels)}", "", str(w.get("summary", "")).strip(),
           ""]
    for key, label in (("features_added", "Features added"),
                       ("bugs_fixed", "Bugs fixed"),
                       ("refactors", "Refactors"),
                       ("dropped", "Dropped / reverted")):
        items = [i.strip() for i in w.get(key, []) if i and i.strip()]
        if items:
            out.append(f"- **{label}:**")
            out.extend(f"  - {i}" for i in items)
    nc = [c for c in w.get("notable_commits", []) if c.get("sha")]
    if nc:
        out.append("- **Notable commits:** " +
                   "; ".join(f"`{c['sha']}` {c.get('desc', '').strip()}"
                             for c in nc))
    out.append(f"<!-- gf:week:{repo}:{week}:end -->")
    return "\n".join(out)


def render_synth(repo: str, synth: dict) -> str:
    parts = [f"<!-- gf:synth:{repo}:start -->",
             "### Evolution narrative", "",
             str(synth.get("narrative", "")).strip(), ""]
    phases = synth.get("phases") or []
    if phases:
        parts += ["### Development phases", ""]
        parts += [f"- **{p.get('title', '?')}** ({p.get('span', '?')}) — "
                  f"{str(p.get('summary', '')).strip()}" for p in phases]
        parts.append("")
    themes = [t.strip() for t in synth.get("major_themes", []) if t.strip()]
    if themes:
        parts += ["### Major themes", ""]
        parts += [f"- {t}" for t in themes]
        parts.append("")
    infl = [t.strip() for t in synth.get("key_inflections", []) if t.strip()]
    if infl:
        parts += ["### Key inflection points", ""]
        parts += [f"- {t}" for t in infl]
        parts.append("")
    parts.append(f"<!-- gf:synth:{repo}:end -->")
    return "\n".join(parts)


def statline(repo: str, summary: dict, manifest: list) -> str:
    if summary and manifest:
        s = summary[repo]
        first_monday = min(
            (date.fromisoformat(w["end"]) - timedelta(days=6)).isoformat()
            for w in manifest)
        last_end = max(w["end"] for w in manifest)
        return (f"`{repo}` · {len(manifest)} active weeks · "
                f"{fmt(s['commits'])} commits · +{fmt(s['ins'])} / "
                f"-{fmt(s['dels'])} lines · {first_monday} → {last_end}")
    return f"`{repo}` · stats pending (run gen_commit_stats.py)"


def extract(block_re: re.Pattern, text: str) -> str | None:
    m = block_re.search(text)
    return m.group(0) if m else None


def repo_block_re(name: str) -> re.Pattern:
    n = re.escape(name)
    return re.compile(
        rf"<!-- gf:repo:{n}:start -->.*?<!-- gf:repo:{n}:end -->", re.S)


def build_repo_section(name: str, spec: dict, summary: dict, manifest: list,
                       old_block: str | None) -> str:
    manifest_weeks = {w["week"]: w for w in manifest}

    # heading: new tagline wins; else keep the old heading line; else plain
    tagline = spec.get("tagline", "")
    if tagline:
        heading = f"## {name} — {tagline}"
    elif old_block:
        m = re.search(rf"^## {re.escape(name)}\b.*$", old_block, re.M)
        heading = m.group(0) if m else f"## {name}"
    else:
        heading = f"## {name}"

    # synthesis: new wins; else keep old anchored region; else placeholder
    if spec.get("synthesis"):
        synth = render_synth(name, spec["synthesis"])
    else:
        n = re.escape(name)
        old = old_block and extract(re.compile(
            rf"<!-- gf:synth:{n}:start -->.*?<!-- gf:synth:{n}:end -->",
            re.S), old_block)
        synth = old or (f"<!-- gf:synth:{name}:start -->\n"
                        f"_(synthesis pending — run the fan-out in "
                        f"references/evolution-fanout.md)_\n"
                        f"<!-- gf:synth:{name}:end -->")

    # weeks: keep every old anchored week block, overridden by updated ones
    weeks: dict[str, str] = {}
    if old_block:
        n = re.escape(name)
        for m in re.finditer(
                rf"<!-- gf:week:{n}:({WEEK_RE}):start -->.*?"
                rf"<!-- gf:week:{n}:\1:end -->", old_block, re.S):
            weeks[m.group(1)] = m.group(0)
    for w in spec.get("weeks", []):
        weeks[w["week"]] = render_week(name, w, manifest_weeks)

    parts = [f"<!-- gf:repo:{name}:start -->", heading, "",
             statline(name, summary, manifest), "", synth, "",
             "### Week-by-week", ""]
    parts += [weeks[k] for k in sorted(weeks)]
    parts.append(f"<!-- gf:repo:{name}:end -->")
    return "\n".join(parts)


def skeleton(cfg) -> str:
    return (f"# {cfg.client} — Codebase Evolution\n\n"
            f"<!-- gf:provenance -->\n\n"
            f"<!-- gf:overview:start -->\n"
            f"## Executive overview\n\n"
            f"_(pending)_\n"
            f"<!-- gf:overview:end -->\n")


def main():
    ap = argparse.ArgumentParser(
        description="Merge fan-out results into the evolution markdown doc "
                    "(surgical, anchor-based)")
    ap.add_argument("results", type=Path, help="results JSON from the fan-out")
    ap.add_argument("--config", type=Path, default=None,
                    help="engagement.toml path (default: walk up from cwd)")
    ap.add_argument("--out", type=Path, default=None,
                    help="spine artifact dir (default: <root>/<dirs.tools>)")
    ap.add_argument("--doc", type=Path, default=None,
                    help="evolution doc path (default: "
                         "<tools parent>/CODEBASE_EVOLUTION.md)")
    args = ap.parse_args()

    cfg = load_config(args.config)
    tools = args.out or (cfg.root / cfg.dirs.get("tools", "docs/tools"))
    doc_path = args.doc or (tools.parent / "CODEBASE_EVOLUTION.md")
    res = json.loads(args.results.read_text())

    summary = {}
    if (tools / "summary.json").is_file():
        summary = json.loads((tools / "summary.json").read_text())

    known = {r.name for r in cfg.repos}
    for name in res.get("repos", {}):
        if name not in known:
            sys.exit(f"results repo {name!r} not in engagement.toml "
                     f"(have: {sorted(known)})")

    doc = doc_path.read_text() if doc_path.is_file() else skeleton(cfg)

    # provenance line (refreshed every run)
    branches = {f"origin/{r.default_branch}" for r in cfg.repos}
    method = (", ".join(sorted(branches))
              + (", no merges" if cfg.no_merges else ", merges included")
              + f", {cfg.date_field} date, placeholder-dated scaffolding "
                f"excluded")
    prov = (f"<!-- gf:provenance -->*Assembled {date.today().isoformat()} by "
            f"assemble_evolution.py from the canonical spine ({method}) — "
            f"see RECONCILIATION.md for the number audit.*")
    doc = re.sub(r"<!-- gf:provenance -->[^\n]*", prov, doc, count=1)

    # executive overview
    if "overview" in res:
        block = (f"<!-- gf:overview:start -->\n## Executive overview\n\n"
                 f"{str(res['overview']).strip()}\n<!-- gf:overview:end -->")
        ov_re = re.compile(
            r"<!-- gf:overview:start -->.*?<!-- gf:overview:end -->", re.S)
        if ov_re.search(doc):
            doc = ov_re.sub(lambda _: block, doc, count=1)
        else:
            doc = doc.rstrip() + "\n\n" + block + "\n"

    # repo sections (sorted for determinism)
    for name in sorted(res.get("repos", {})):
        spec = res["repos"][name]
        manifest_path = tools / "manifests" / f"{name}_weekly.json"
        manifest = (json.loads(manifest_path.read_text())
                    if manifest_path.is_file() else [])
        block_re = repo_block_re(name)
        old_block = extract(block_re, doc)
        section = build_repo_section(name, spec, summary, manifest, old_block)
        if old_block:
            doc = block_re.sub(lambda _: section, doc, count=1)
        else:
            doc = doc.rstrip() + "\n\n" + section + "\n"

    doc = sanitize(doc)
    if not doc.endswith("\n"):
        doc += "\n"
    doc_path.parent.mkdir(parents=True, exist_ok=True)
    doc_path.write_text(doc)
    n_repos = len(re.findall(r"<!-- gf:repo:[^:]+:start -->", doc))
    n_weeks = len(re.findall(r"<!-- gf:week:[^:]+:" + WEEK_RE + r":start -->",
                             doc))
    print(f"assembled {doc_path} ({len(doc.splitlines())} lines, "
          f"{n_repos} repo sections, {n_weeks} week blocks)")


if __name__ == "__main__":
    main()
