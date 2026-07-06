"""Tests for the delta-rebaseline skill on the synthetic engagement.

Hand-computed ground truth (placeholder cutoff 2024-01-01, so the 2019
scaffold commits are excluded everywhere):

Baseline snapshot (2025-01-20) — fixture repos untouched:
  alpha: W02 app.ts +1, W03 app.ts +1 (+ pnpm-lock, generated)
         -> 2 canonical commits, spine ins 3; src written 2, surviving 2,
            DDR 1.0
  beta:  identical -> portfolio: 4 commits, written 4 / surviving 4, DDR 1.0

Commits added to alpha before the second snapshot (2025-01-27):
  2025-01-22 (W04) src/new.ts +2        "retainer feature"
  2025-01-23 (W04) src/app.ts -1        "trim dead line" (kills the W03 line)

Second snapshot:
  alpha: 4 commits; src written 1+1+2 = 4, surviving = app.ts 1 (W02)
         + new.ts 2 (W04) = 3 -> DDR 0.75, waste 0.25
  portfolio: 6 commits, written 6 / surviving 5 -> DDR 0.8333, waste 0.1667

Delta baseline -> second:
  alpha commits +2, weeks touched = new weeks = [2025-W04]
  alpha DDR 1.0 -> 0.75 (-25.00 pp); portfolio DDR -16.67 pp, waste +16.67 pp
  new week 2025-W04 on alpha: src ins 2, gen ins 0 -> generated share 0.0
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
from conftest import _git, make_commit

REPO_ROOT = Path(__file__).resolve().parents[1]
RB = (REPO_ROOT / "skills" / "delta-rebaseline" / "scripts"
      / "rebaseline.py")
SPINE = (REPO_ROOT / "skills" / "git-forensics" / "scripts"
         / "gen_commit_stats.py")


def _run(script: Path, *args) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(script), *map(str, args)],
                          capture_output=True, text=True)


def _run_ok(script: Path, *args) -> subprocess.CompletedProcess:
    proc = _run(script, *args)
    assert proc.returncode == 0, proc.stderr + proc.stdout
    return proc


def _alpha_path(root: Path) -> Path:
    raw = tomllib.loads((root / "engagement.toml").read_text())
    return Path(next(r["path"] for r in raw["repos"] if r["name"] == "alpha"))


@pytest.fixture
def two_snapshots(synthetic_engagement):
    """Baseline snapshot, new commits on alpha, second snapshot."""
    root = synthetic_engagement
    cfg = root / "engagement.toml"
    _run_ok(RB, "snapshot", "--config", cfg, "--date", "2025-01-20")
    alpha = _alpha_path(root)
    make_commit(alpha, {"src/new.ts": "n1\nn2\n"}, "retainer feature",
                "2025-01-22T10:00:00 +0000")
    make_commit(alpha, {"src/app.ts": "let a = 1\n"}, "trim dead line",
                "2025-01-23T10:00:00 +0000")
    _git(alpha, "update-ref", "refs/remotes/origin/main", "HEAD")
    _run_ok(RB, "snapshot", "--config", cfg, "--date", "2025-01-27")
    return root


def test_snapshot_metadata_and_spine_parity(synthetic_engagement, tmp_path):
    root = synthetic_engagement
    cfg = root / "engagement.toml"
    _run_ok(RB, "snapshot", "--config", cfg, "--date", "2025-01-20")

    snap = root / "rebaseline" / "snapshots" / "2025-01-20"
    assert (snap / "spine" / "commit_stats.tsv").is_file()
    assert (snap / "velocity" / "results.json").is_file()

    meta = json.loads((snap / "snapshot.json").read_text())
    assert meta["snapshot_date"] == "2025-01-20"
    assert meta["client"] == "testco"
    assert meta["blame_ref_policy"] == "HEAD"

    # config digest = sha256 of the engagement.toml bytes
    assert meta["config_digest"] == hashlib.sha256(cfg.read_bytes()).hexdigest()

    # per-repo HEAD + origin shas (fixture pins origin/main to HEAD)
    for name in ("alpha", "beta"):
        info = meta["repos"][name]
        assert len(info["head"]) == 40
        assert info["origin_sha"] == info["head"]
        assert info["origin_ref"] == "refs/remotes/origin/main"

    # tool paths recorded
    assert meta["tools"]["spine"].endswith("gen_commit_stats.py")
    assert meta["tools"]["velocity"].endswith("velocity_baseline.py")

    # spine totals match a direct gen_commit_stats run
    direct = tmp_path / "direct"
    _run_ok(SPINE, "--config", cfg, "--out", direct)
    assert meta["spine"]["per_repo"] == json.loads(
        (direct / "summary.json").read_text())
    assert meta["spine"]["total_commits"] == 4

    # velocity summary captured (both fixture repos fully durable at baseline)
    assert meta["velocity"]["portfolio"]["durable_delivery_rate"] == 1.0
    assert meta["velocity"]["per_repo"]["alpha"]["churn_waste_share"] == 0.0


def test_delta_reports_new_commits_ddr_movement_and_caveats(two_snapshots):
    root = two_snapshots
    _run_ok(RB, "delta", "--from", "2025-01-20", "--to", "latest",
            "--config", root / "engagement.toml")

    dj = json.loads(
        (root / "rebaseline" / "delta-2025-01-20-to-2025-01-27.json")
        .read_text())
    assert dj["config_digest_match"] is True
    assert dj["blame_ref_match"] is True

    # new canonical commits per repo (count + weeks touched)
    a = dj["spine"]["per_repo"]["alpha"]
    assert a["commits"] == {"from": 2, "to": 4, "delta": 2}
    assert a["weeks_touched_by_new_commits"] == ["2025-W04"]
    assert a["new_weeks"] == ["2025-W04"]
    assert a["ins"] == {"from": 3, "to": 5, "delta": 2}
    assert dj["spine"]["per_repo"]["beta"]["commits"]["delta"] == 0
    assert dj["spine"]["per_repo"]["beta"]["new_weeks"] == []
    assert dj["spine"]["total_commits"] == {"from": 4, "to": 6, "delta": 2}

    # DDR / churn-waste movement in absolute pp
    v = dj["velocity"]
    assert v["available"] == {"from": True, "to": True}
    assert v["per_repo"]["alpha"]["ddr"]["from"] == 1.0
    assert v["per_repo"]["alpha"]["ddr"]["to"] == 0.75
    assert v["per_repo"]["alpha"]["ddr"]["delta_pp"] == -25.0
    assert v["per_repo"]["beta"]["ddr"]["delta_pp"] == 0.0
    assert v["portfolio"]["ddr"]["to"] == 0.8333
    assert v["portfolio"]["ddr"]["delta_pp"] == -16.67
    assert v["portfolio"]["churn_waste"]["delta_pp"] == 16.67

    # new weeks' source-vs-generated share (from the to-snapshot numstat)
    assert dj["new_weeks_source_vs_generated"]["alpha"] == {
        "weeks": ["2025-W04"], "src_ins": 2, "gen_ins": 0,
        "generated_share": 0.0}
    assert "beta" not in dj["new_weeks_source_vs_generated"]

    # required caveats present in both JSON and markdown
    joined = " ".join(dj["caveats"])
    assert "right-censoring" in joined
    assert "blame_ref" in joined
    md = (root / "rebaseline" / "delta-2025-01-20-to-2025-01-27.md").read_text()
    assert "Required caveats" in md
    assert "right-censor" in md
    assert "matched-age" in md
    assert "blame_ref" in md
    assert "alpha" in md and "beta" in md


def test_config_digest_mismatch_refused_without_force(synthetic_engagement):
    root = synthetic_engagement
    cfg = root / "engagement.toml"
    _run_ok(RB, "snapshot", "--config", cfg, "--date", "2025-01-20")

    # mutate the methodology between snapshots
    cfg.write_text(cfg.read_text() + "\n# methodology tweak\n")

    r = _run(RB, "snapshot", "--config", cfg, "--date", "2025-01-27")
    assert r.returncode != 0
    assert "digest" in (r.stderr + r.stdout).lower()
    assert not (root / "rebaseline" / "snapshots" / "2025-01-27"
                / "snapshot.json").exists()

    # --force proceeds and records the drift
    _run_ok(RB, "snapshot", "--config", cfg, "--date", "2025-01-27", "--force")
    meta = json.loads(
        (root / "rebaseline" / "snapshots" / "2025-01-27" / "snapshot.json")
        .read_text())
    assert meta["config_digest_mismatch_forced"] is True
    assert meta["previous_snapshot"] == "2025-01-20"

    # a delta across the drift carries the methodology warning
    _run_ok(RB, "delta", "--from", "2025-01-20", "--to", "2025-01-27",
            "--config", cfg)
    dj = json.loads(
        (root / "rebaseline" / "delta-2025-01-20-to-2025-01-27.json")
        .read_text())
    assert dj["config_digest_match"] is False
    assert any("methodology drift" in c for c in dj["caveats"])


def test_skip_velocity_and_repos_subset(synthetic_engagement):
    root = synthetic_engagement
    cfg = root / "engagement.toml"

    _run_ok(RB, "snapshot", "--config", cfg, "--date", "2025-01-20",
            "--skip-velocity")
    snap1 = root / "rebaseline" / "snapshots" / "2025-01-20"
    meta1 = json.loads((snap1 / "snapshot.json").read_text())
    assert meta1["skip_velocity"] is True
    assert meta1["velocity"] is None
    assert not (snap1 / "velocity").exists()
    # spine still captured
    assert meta1["spine"]["total_commits"] == 4

    _run_ok(RB, "snapshot", "--config", cfg, "--date", "2025-01-27",
            "--repos", "alpha")
    meta2 = json.loads(
        (root / "rebaseline" / "snapshots" / "2025-01-27" / "snapshot.json")
        .read_text())
    assert meta2["repos_selected"] == ["alpha"]
    # velocity restricted to the subset; spine covers every configured repo
    assert list(meta2["velocity"]["per_repo"]) == ["alpha"]
    assert set(meta2["spine"]["per_repo"]) == {"alpha", "beta"}

    # delta across a spine-only snapshot degrades gracefully
    _run_ok(RB, "delta", "--from", "2025-01-20", "--to", "latest",
            "--config", cfg)
    dj = json.loads(
        (root / "rebaseline" / "delta-2025-01-20-to-2025-01-27.json")
        .read_text())
    assert dj["velocity"]["available"] == {"from": False, "to": True}
    md = (root / "rebaseline" / "delta-2025-01-20-to-2025-01-27.md").read_text()
    assert "unavailable" in md
    assert "Required caveats" in md

    # unknown repo names fail loudly
    r = _run(RB, "snapshot", "--config", cfg, "--date", "2025-02-03",
             "--repos", "nope")
    assert r.returncode != 0


def test_list_shows_both_snapshots(two_snapshots):
    root = two_snapshots
    cfg = root / "engagement.toml"
    r = _run_ok(RB, "list", "--config", cfg)
    assert "2025-01-20" in r.stdout
    assert "2025-01-27" in r.stdout
    assert "alpha@" in r.stdout and "beta@" in r.stdout
    digest12 = hashlib.sha256(cfg.read_bytes()).hexdigest()[:12]
    assert digest12 in r.stdout


def test_delta_outputs_byte_identical_across_runs(two_snapshots):
    root = two_snapshots
    cfg = root / "engagement.toml"
    jp = root / "rebaseline" / "delta-2025-01-20-to-2025-01-27.json"
    mp = root / "rebaseline" / "delta-2025-01-20-to-2025-01-27.md"

    _run_ok(RB, "delta", "--from", "2025-01-20", "--to", "2025-01-27",
            "--config", cfg)
    j1, m1 = jp.read_bytes(), mp.read_bytes()
    _run_ok(RB, "delta", "--from", "2025-01-20", "--to", "2025-01-27",
            "--config", cfg)
    assert jp.read_bytes() == j1
    assert mp.read_bytes() == m1
