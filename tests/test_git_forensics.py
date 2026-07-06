"""git-forensics skill tests — run entirely against the synthetic engagement
fixture from conftest.py (two generated repos, alpha and beta, each with one
placeholder-dated scaffold commit that the canonical spine must exclude)."""
from __future__ import annotations

import csv
import json
import subprocess
import sys
from pathlib import Path

SCRIPTS = (Path(__file__).resolve().parents[1]
           / "skills" / "git-forensics" / "scripts")


def run(script: str, *args) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPTS / script), *map(str, args)],
        capture_output=True, text=True)


def gen_spine(root: Path) -> Path:
    proc = run("gen_commit_stats.py", "--config", root / "engagement.toml")
    assert proc.returncode == 0, proc.stderr
    return root / "docs" / "tools"


def read_tsv(path: Path) -> list[dict]:
    with open(path, newline="") as f:
        return list(csv.DictReader(f, delimiter="\t",
                                   quoting=csv.QUOTE_NONE))


def test_spine_canonical_counts(synthetic_engagement):
    tools = gen_spine(synthetic_engagement)

    spine = read_tsv(tools / "commit_stats.tsv")
    alpha = [r for r in spine if r["repo"] == "alpha"]
    assert len(alpha) == 2, "alpha must have exactly 2 canonical commits"
    assert sorted(r["subject"] for r in alpha) == ["feature", "init"]
    assert all(len(r["hash"]) == 40 for r in alpha)
    # churn parsed from --numstat
    by_subj = {r["subject"]: r for r in alpha}
    assert (int(by_subj["init"]["ins"]), int(by_subj["init"]["files"])) == (1, 1)
    assert (int(by_subj["feature"]["ins"]),
            int(by_subj["feature"]["files"])) == (2, 2)

    # the placeholder-dated scaffold commit is excluded AND logged
    excluded = read_tsv(tools / "commit_stats_excluded.tsv")
    ex_alpha = [r for r in excluded if r["repo"] == "alpha"]
    assert len(ex_alpha) == 1
    assert ex_alpha[0]["subject"] == "scaffold"
    assert ex_alpha[0]["date_iso"].startswith("2019-01-01")
    assert not any(r["subject"] == "scaffold" for r in spine)

    summary = json.loads((tools / "summary.json").read_text())
    a = summary["alpha"]
    assert a["commits"] == 2
    assert (a["ins"], a["dels"], a["net"]) == (3, 0, 3)
    assert (a["first"], a["last"]) == ("2025-01-06", "2025-01-14")
    assert a["excluded_pre_cutoff"] == 1
    assert summary["beta"]["commits"] == 2


def test_manifest_week_bucketing(synthetic_engagement):
    tools = gen_spine(synthetic_engagement)
    manifest = json.loads(
        (tools / "manifests" / "alpha_weekly.json").read_text())
    assert manifest == [
        {"week": "2025-W02", "end": "2025-01-12",
         "commits": 1, "ins": 1, "dels": 0},
        {"week": "2025-W03", "end": "2025-01-19",
         "commits": 1, "ins": 2, "dels": 0},
    ]


def test_weeks_emits_shards_with_top_commits(synthetic_engagement):
    tools = gen_spine(synthetic_engagement)
    proc = run("weeks.py", "--config",
               synthetic_engagement / "engagement.toml")
    assert proc.returncode == 0, proc.stderr

    shards = json.loads((tools / "evolution_manifest.json").read_text())
    assert len(shards) == 4          # 2 repos x 2 active weeks, no splits
    assert {(s["repo"], s["week"]) for s in shards} == {
        ("alpha", "2025-W02"), ("alpha", "2025-W03"),
        ("beta", "2025-W02"), ("beta", "2025-W03")}
    for s in shards:
        assert (s["shard"], s["n_shards"], s["commits"]) == (1, 1, 1)
        assert len(s["top_commits"]) == 1
        top = s["top_commits"][0]
        assert len(top["sha"]) == 40
        assert top["churn"] == s["ins"] + s["dels"]
    w3 = next(s for s in shards
              if s["repo"] == "alpha" and s["week"] == "2025-W03")
    assert w3["top_commits"][0]["subject"] == "feature"
    assert w3["top_commits"][0]["churn"] == 2


def test_weeks_segments_dense_weeks(synthetic_engagement, tmp_path):
    header = "repo\thash\tdate_iso\tweek\tins\tdels\tfiles\tauthor\tsubject\n"
    lines = [header]
    churns = [10, 40, 30, 20, 50]
    for i, ch in enumerate(churns, 1):
        lines.append(f"alpha\t{format(i, '040x')}\t"
                     f"2025-02-03T1{i}:00:00+00:00\t2025-W06\t{ch}\t0\t1\t"
                     f"dev\tc{i}\n")
    mini = tmp_path / "mini_spine.tsv"
    mini.write_text("".join(lines))
    out = tmp_path / "fanout"
    proc = run("weeks.py", "--config",
               synthetic_engagement / "engagement.toml",
               "--spine", mini, "--out", out,
               "--max-commits-per-shard", "2", "--top", "2")
    assert proc.returncode == 0, proc.stderr

    shards = json.loads((out / "evolution_manifest.json").read_text())
    assert [s["shard"] for s in shards] == [1, 2, 3]
    assert all(s["n_shards"] == 3 for s in shards)
    assert [s["commits"] for s in shards] == [2, 2, 1]
    assert sum(s["ins"] for s in shards) == sum(churns)
    for s in shards:
        assert 1 <= len(s["top_commits"]) <= 2
    # slices are contiguous in time; top commit = highest churn in the slice
    assert shards[0]["top_commits"][0]["subject"] == "c2"   # churn 40 > 10
    assert shards[0]["top_commits"][0]["churn"] == 40
    assert shards[2]["top_commits"][0]["subject"] == "c5"   # churn 50


def test_dashboard_check_and_render(synthetic_engagement):
    tools = gen_spine(synthetic_engagement)
    cfg = synthetic_engagement / "engagement.toml"

    proc = run("gen_dashboard.py", "--config", cfg, "--check")
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert "check passed" in proc.stdout

    proc = run("gen_dashboard.py", "--config", cfg)
    assert proc.returncode == 0, proc.stderr
    html = (tools / "git_activity_dashboard.html").read_text()
    for needle in ("alpha", "beta", "chartbox", "dailyChart", "testco"):
        assert needle in html
    # vendored Chart.js inlined -> self-contained single file
    assert len(html) > 100_000
    assert "__DATA__" not in html and "__CHARTJS__" not in html


def _results(summary_text: str) -> dict:
    return {
        "overview": "Two synthetic repos built in tandem over two weeks.",
        "repos": {
            "alpha": {
                "tagline": "synthetic test product",
                "synthesis": {
                    "narrative": "Alpha grew from a stub to a two-file app.",
                    "phases": [{"title": "Bootstrap", "span": "2025-W02",
                                "summary": "initial scaffolding"}],
                    "major_themes": ["steady additive growth"],
                    "key_inflections": ["lockfile introduced in 2025-W03"],
                },
                "weeks": [{
                    "week": "2025-W03",
                    "summary": summary_text,
                    "features_added": ["second source line"],
                    "notable_commits": [{"sha": "feature-sha",
                                         "desc": "adds line b"}],
                }],
            }
        },
    }


def test_assemble_evolution_roundtrips_a_section_update(synthetic_engagement,
                                                        tmp_path):
    gen_spine(synthetic_engagement)
    cfg = synthetic_engagement / "engagement.toml"
    doc = synthetic_engagement / "docs" / "CODEBASE_EVOLUTION.md"

    res1 = tmp_path / "res1.json"
    res1.write_text(json.dumps(_results("FIRST-PASS-SUMMARY")))
    proc = run("assemble_evolution.py", res1, "--config", cfg)
    assert proc.returncode == 0, proc.stderr
    text = doc.read_text()
    assert "FIRST-PASS-SUMMARY" in text
    assert "Two synthetic repos built in tandem" in text
    # stat line comes from the spine, not the results JSON
    assert ("`alpha` · 2 active weeks · 2 commits · +3 / -0 lines · "
            "2025-01-06 → 2025-01-19") in text
    assert "#### 2025-01-13 → 2025-01-19 · 1 commit · +2/-0" in text
    assert "## alpha — synthetic test product" in text

    # round-trip: update the same week, everything else stays intact
    res2 = tmp_path / "res2.json"
    res2.write_text(json.dumps(_results("SECOND-PASS-SUMMARY")))
    proc = run("assemble_evolution.py", res2, "--config", cfg)
    assert proc.returncode == 0, proc.stderr
    text = doc.read_text()
    assert "SECOND-PASS-SUMMARY" in text
    assert "FIRST-PASS-SUMMARY" not in text
    assert text.count("<!-- gf:repo:alpha:start -->") == 1
    assert text.count("<!-- gf:week:alpha:2025-W03:start -->") == 1
    assert text.count("<!-- gf:overview:start -->") == 1
    assert text.count("## Executive overview") == 1
    assert "Alpha grew from a stub" in text     # synthesis preserved
