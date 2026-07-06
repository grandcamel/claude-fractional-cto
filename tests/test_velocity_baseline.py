"""Tests for the velocity-baseline skill on synthetic git repos.

Hand-computed ground truth for the augmented "alpha" repo (fixture commits
plus the ones added in the `engagement` fixture below; placeholder cutoff is
2024-01-01, so the 2019-dated commits are excluded everywhere):

  2025-01-06 (W02)  src/app.ts +1                      -> src_ins 1
  2019-01-01        scaffold.txt (placeholder-dated)   -> excluded
  2025-01-14 (W03)  src/app.ts +1, pnpm-lock.yaml +1   -> src_ins 1, gen_ins 1
  2025-01-20 (W04)  src/util.ts +3                     -> src_ins 3
  2025-01-21 (W04)  src/util.ts rewritten +1/-3        -> src_ins 1, src_dels 3
  2019-06-01        src/legacy.ts +2 (placeholder)     -> excluded

  written source lines = 1 + 1 + 3 + 1          = 6
  surviving at ref     = app.ts 2 + util.ts 1   = 3   (legacy.ts pre-cutoff)
  alpha DDR            = 3 / 6                  = 0.5

The untouched "beta" repo writes 2 source lines, both survive: DDR 1.0.
Portfolio: 5 surviving / 8 written = 0.625.
"""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = REPO_ROOT / "skills" / "velocity-baseline" / "scripts"
VB = SCRIPTS / "velocity_baseline.py"
CAL = SCRIPTS / "calibrate_effort.py"
DASH = SCRIPTS / "gen_velocity_dashboard.py"


def _git(repo: Path, *args: str, env_extra: dict | None = None) -> str:
    env = dict(os.environ, GIT_CONFIG_GLOBAL="/dev/null",
               GIT_CONFIG_SYSTEM="/dev/null", HOME=str(repo))
    if env_extra:
        env.update(env_extra)
    out = subprocess.run(["git", "-C", str(repo), *args],
                         capture_output=True, text=True, env=env)
    assert out.returncode == 0, f"git {args} failed: {out.stderr}"
    return out.stdout


def _commit(repo: Path, files: dict[str, str], message: str, date: str) -> None:
    for rel, content in files.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", message, "--quiet", env_extra={
        "GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date,
        "GIT_AUTHOR_NAME": "synthetic", "GIT_AUTHOR_EMAIL": "s@x.test",
        "GIT_COMMITTER_NAME": "synthetic", "GIT_COMMITTER_EMAIL": "s@x.test"})


def _run(script: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(script), *args],
                          capture_output=True, text=True)


@pytest.fixture
def engagement(synthetic_engagement):
    """synthetic_engagement augmented so alpha has real churn (see module
    docstring for the hand-computed expectations)."""
    root = synthetic_engagement
    raw = tomllib.loads((root / "engagement.toml").read_text())
    alpha = Path(next(r["path"] for r in raw["repos"] if r["name"] == "alpha"))
    _commit(alpha, {"src/util.ts": "u1\nu2\nu3\n"}, "util add",
            "2025-01-20T10:00:00 +0000")
    _commit(alpha, {"src/util.ts": "only\n"}, "util rewrite",
            "2025-01-21T10:00:00 +0000")
    _commit(alpha, {"src/legacy.ts": "old1\nold2\n"}, "legacy scaffold",
            "2019-06-01T10:00:00 +0000")
    _git(alpha, "update-ref", "refs/remotes/origin/main", "HEAD")
    return root


def _full_run(root: Path) -> Path:
    out = root / "vel"
    r = _run(VB, "all", "--config", str(root / "engagement.toml"),
             "--out", str(out))
    assert r.returncode == 0, r.stderr + r.stdout
    return out


def test_tier1_weekly_matches_hand_computed(engagement):
    out = _full_run(engagement)
    tier1 = json.loads((out / "tier1_weekly.json").read_text())
    a = {row["week"]: row for row in tier1 if row["repo"] == "alpha"}
    # placeholder-dated commits (2019) must not create weeks
    assert set(a) == {"2025-W02", "2025-W03", "2025-W04"}
    assert (a["2025-W02"]["ins"], a["2025-W02"]["dels"],
            a["2025-W02"]["commits"]) == (1, 0, 1)
    assert (a["2025-W03"]["ins"], a["2025-W03"]["dels"]) == (2, 0)
    assert (a["2025-W04"]["ins"], a["2025-W04"]["dels"],
            a["2025-W04"]["commits"]) == (4, 3, 2)
    # M7 = ins/max(dels,1): W04 -> 4/3
    assert a["2025-W04"]["M7_churned_over_deleted"] == round(4 / 3, 3)


def test_numstat_splits_source_from_generated(engagement):
    out = _full_run(engagement)
    ns = json.loads((out / "numstat_alpha.json").read_text())
    assert ns["2025-W02"]["src_ins"] == 1
    # pnpm-lock.yaml matches the generated glob: counted as gen, not source
    assert ns["2025-W03"]["src_ins"] == 1
    assert ns["2025-W03"]["gen_ins"] == 1
    assert ns["2025-W04"]["src_ins"] == 4
    assert ns["2025-W04"]["src_dels"] == 3
    assert "2019-W01" not in ns and "2019-W22" not in ns


def test_blame_survivors_and_pre_cutoff_exclusion(engagement):
    out = _full_run(engagement)
    b = json.loads((out / "blame_alpha.json").read_text())
    # surviving in-window: app.ts line1 (W02) + line2 (W03) + util.ts (W04)
    assert b["survivors_by_week"] == {"2025-W02": 1, "2025-W03": 1,
                                      "2025-W04": 1}
    assert b["surviving_source_lines"] == 3
    # src/legacy.ts (2 lines) survives on disk but is placeholder-dated
    assert b["survivors_pre_cutoff"] == 2
    # pnpm-lock.yaml tracked separately as generated
    assert b["surviving_generated_lines"] == 1


def test_ddr_hand_derivable_and_invariant(engagement):
    out = _full_run(engagement)
    res = json.loads((out / "results.json").read_text())

    alpha = res["repos"]["alpha"]
    assert alpha["source_ins_total"] == 6
    assert alpha["durable_source_lines"] == 3
    assert alpha["durable_delivery_rate"] == 0.5
    assert alpha["churn_waste_share"] == 0.5
    weekly = {w["week"]: w for w in alpha["weekly"]}
    assert weekly["2025-W04"]["source_ins"] == 4
    assert weekly["2025-W04"]["surviving_source"] == 1
    assert weekly["2025-W04"]["ddr"] == 0.25

    beta = res["repos"]["beta"]
    assert beta["source_ins_total"] == 2
    assert beta["durable_delivery_rate"] == 1.0

    port = res["portfolio"]
    assert port["source_ins_total"] == 8
    assert port["total_surviving_source"] == 5
    assert port["durable_delivery_rate"] == 0.625

    # invariant durable <= written holds everywhere in the published output
    for r in list(res["repos"].values()):
        assert r["durable_source_lines"] <= r["source_ins_total"]
    assert port["total_surviving_source"] <= port["source_ins_total"]


def test_invariant_guard_raises():
    spec = importlib.util.spec_from_file_location("vb_mod", VB)
    vb = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(vb)
    with pytest.raises(ValueError, match="invariant"):
        vb.check_invariant(durable=10, written=5, label="synthetic")
    vb.check_invariant(durable=5, written=5, label="synthetic")  # boundary ok


def test_repos_subset_selection(engagement):
    out = engagement / "vel_subset"
    r = _run(VB, "all", "--config", str(engagement / "engagement.toml"),
             "--out", str(out), "--repos", "alpha")
    assert r.returncode == 0, r.stderr + r.stdout
    res = json.loads((out / "results.json").read_text())
    assert list(res["repos"]) == ["alpha"]
    assert not (out / "blame_beta.json").exists()
    # unknown repo names fail loudly
    r2 = _run(VB, "all", "--config", str(engagement / "engagement.toml"),
              "--out", str(out), "--repos", "nope")
    assert r2.returncode != 0


def test_calibrate_effort_holdout_and_widening(engagement, tmp_path):
    out = _full_run(engagement)  # results.json enables floor annotation
    refs = tmp_path / "references.toml"
    refs.write_text("""\
[[reference]]
name = "app-core"
repo = "alpha"
globs = ["src/app.ts"]
spec_side = true
holdout = false

[[reference]]
name = "util-mod"
repo = "alpha"
globs = ["src/util.*"]
holdout = false

[[reference]]
name = "beta-core"
repo = "beta"
globs = ["src/**"]
holdout = false

[[reference]]
name = "blind-ref"
repo = "alpha"
globs = ["src/**"]
holdout = true
known_weeks = 0.5
""")
    r = _run(CAL, "--config", str(engagement / "engagement.toml"),
             "--references", str(refs), "--out", str(out))
    assert r.returncode == 0, r.stderr + r.stdout
    cal = json.loads((out / "calibration.json").read_text())

    # fitting rates: app-core 2 loc / 2 wks, util-mod 1 loc / 1 wk,
    # beta-core 2 loc / 2 wks -> unit median = 1.0 durable LOC/week
    assert cal["unit"]["median_durable_loc_wk"] == 1.0
    assert cal["unit"]["n_fitting"] == 3
    assert cal["unit"]["n_holdout"] == 1

    # holdout: src/** on alpha = app 2 + util 1 + legacy 2 = 5 durable LOC
    # predicted 5 / 1.0 = 5 wks vs known 0.5 -> error factor 10x
    (h,) = cal["holdout"]["references"]
    assert h["durable_loc"] == 5
    assert h["predicted_weeks"] == 5.0
    assert h["actual_weeks"] == 0.5
    assert cal["holdout"]["max_error_factor"] == 10.0

    # widening rule: error > 2x => keep p50, p90 = p50 x error ceiling
    assert cal["widening"]["triggered"] is True
    assert cal["widening"]["p90_multiplier"] == 10.0

    # holdout must be excluded from band fitting
    for band in cal["bands"].values():
        assert "blind-ref" not in band["fitting_references"]

    # floor annotation present because results.json existed (alpha DDR 0.5)
    app = next(x for x in cal["references"] if x["name"] == "app-core")
    assert app["repo_ddr"] == 0.5
    assert app["durable_loc_wk_floor"] == round(1.0 * 0.85 / 0.5, 2)

    assert (out / "reference-subsystems.md").exists()


def test_calibrate_requires_a_holdout(engagement, tmp_path):
    refs = tmp_path / "references.toml"
    refs.write_text("""\
[[reference]]
name = "app-core"
repo = "alpha"
globs = ["src/app.ts"]
holdout = false

[[reference]]
name = "beta-core"
repo = "beta"
globs = ["src/**"]
holdout = false
""")
    r = _run(CAL, "--config", str(engagement / "engagement.toml"),
             "--references", str(refs), "--out", str(engagement / "vel"))
    assert r.returncode == 1
    assert "holdout" in r.stderr


def test_dashboard_embeds_chartjs_and_repos(engagement, tmp_path):
    out = _full_run(engagement)
    stub = tmp_path / "chart.stub.js"
    stub.write_text("/* chartjs-stub */ function Chart(){};")
    r = _run(DASH, "--config", str(engagement / "engagement.toml"),
             "--out", str(out), "--chartjs", str(stub))
    assert r.returncode == 0, r.stderr + r.stdout
    html = (out / "velocity_dashboard.html").read_text()
    assert "chartjs-stub" in html            # embedded, not referenced
    assert "alpha" in html and "beta" in html
    assert "0.625" in html or "62.5" in html or '"durable_delivery_rate":0.625' in html
