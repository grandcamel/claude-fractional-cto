"""Tests for the startup-recon skill scripts.

Everything here is offline: maturity_probes.sh runs against the synthetic
engagement fixture, and gh_recon.sh is only exercised through its --help and
--print-repos dry-run paths (no gh, no network).
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skills" / "startup-recon" / "scripts"
GH_RECON = SCRIPTS / "gh_recon.sh"
PROBES = SCRIPTS / "maturity_probes.sh"

EXPECTED_REPO_KEYS = {
    "path", "error", "loc", "languages", "tests", "ci_workflows", "tsconfig",
    "typegen_scripts", "migrations", "serverless_functions", "rls",
    "observability", "agent_guidance", "generated_type_risk", "bot_share",
    "package_manager", "lockfiles",
}


def bash(*args: str, cwd: Path | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", *args], capture_output=True, text=True,
                          cwd=str(cwd) if cwd else None)


def run_probes(root: Path) -> dict:
    res = bash(str(PROBES), "--config", str(root / "engagement.toml"),
               "--out", str(root / "recon"))
    assert res.returncode == 0, f"maturity_probes.sh failed:\n{res.stderr}"
    probes_path = root / "recon" / "probes.json"
    assert probes_path.is_file(), "probes.json was not written"
    return json.loads(probes_path.read_text())


# ---------------------------------------------------------------- syntax


def test_scripts_exist():
    assert GH_RECON.is_file()
    assert PROBES.is_file()


def test_gh_recon_bash_syntax():
    res = bash("-n", str(GH_RECON))
    assert res.returncode == 0, res.stderr


def test_maturity_probes_bash_syntax():
    res = bash("-n", str(PROBES))
    assert res.returncode == 0, res.stderr


# ---------------------------------------------------------------- gh_recon
# (dry-run paths only: neither test needs gh installed or a network)


def test_gh_recon_help_exits_zero(tmp_path):
    res = bash(str(GH_RECON), "--help", cwd=tmp_path)
    assert res.returncode == 0, res.stderr
    out = res.stdout.lower()
    assert "usage" in out
    assert "--print-repos" in res.stdout
    assert "--skip-pr-dump" in res.stdout
    # closed-includes-merged trap is documented in the help text
    assert "include" in out and "merged" in out


def test_gh_recon_print_repos_from_config(synthetic_engagement, tmp_path):
    """The embedded tomllib snippet extracts remotes from engagement.toml.

    In the fixture, alpha has remote testco/alpha and beta has no remote,
    so only alpha is printed (beta is skipped with a warning).
    """
    res = bash(str(GH_RECON), "--config",
               str(synthetic_engagement / "engagement.toml"),
               "--print-repos", cwd=tmp_path)
    assert res.returncode == 0, res.stderr
    assert res.stdout.strip().splitlines() == ["testco/alpha"]
    assert "beta" in res.stderr  # skipped-repo warning names the repo
    # dry run is read-only: no output directory gets created
    assert not (tmp_path / "recon").exists()


def test_gh_recon_print_repos_override(tmp_path):
    """--repos overrides the config entirely (no engagement.toml needed)."""
    res = bash(str(GH_RECON), "--repos", "acme/one,acme/two",
               "--print-repos", cwd=tmp_path)
    assert res.returncode == 0, res.stderr
    assert res.stdout.strip().splitlines() == ["acme/one", "acme/two"]


# ---------------------------------------------------------------- probes


def test_maturity_probes_produces_valid_probes_json(synthetic_engagement):
    doc = run_probes(synthetic_engagement)
    assert doc["schema"].startswith("startup-recon.probes/")
    assert doc["client"] == "testco"
    assert set(doc["repos"]) == {"alpha", "beta"}
    for name in ("alpha", "beta"):
        repo = doc["repos"][name]
        missing = EXPECTED_REPO_KEYS - set(repo)
        assert not missing, f"{name} probes missing keys: {missing}"
        assert repo["error"] is None


def test_maturity_probes_values_on_synthetic_repo(synthetic_engagement):
    doc = run_probes(synthetic_engagement)
    alpha = doc["repos"]["alpha"]
    # tracked: src/app.ts (2 lines), scaffold.txt (1), pnpm-lock.yaml (1)
    assert alpha["loc"]["tracked_files"] == 3
    assert alpha["loc"]["total_lines"] == 4
    assert alpha["loc"]["skipped_large_or_binary"] == 0
    assert alpha["languages"][0]["ext"] == ".ts"
    assert alpha["tests"]["test_files"] == 0
    assert alpha["ci_workflows"] == 0
    # no package.json in the fixture -> typegen degrades to n/a, not a crash
    assert alpha["typegen_scripts"] == "n/a"
    assert alpha["tsconfig"] == "n/a"
    assert alpha["migrations"]["count"] == 0
    assert alpha["rls"]["sql_files"] == 0
    assert alpha["observability"] == []
    assert alpha["agent_guidance"] == []
    # pnpm-lock.yaml is committed -> package-manager detection
    assert alpha["package_manager"] == "pnpm"
    assert alpha["lockfiles"] == ["pnpm-lock.yaml"]


def test_maturity_probes_bot_share_classifies_synthetic_author_as_human(
        synthetic_engagement):
    doc = run_probes(synthetic_engagement)
    for name in ("alpha", "beta"):
        bs = doc["repos"][name]["bot_share"]
        # 3 commits, all by "synthetic <s@x.test>" -> 0% bots, 1 human
        assert bs["total_commits"] == 3
        assert bs["bot_commits"] == 0
        assert bs["bot_commit_pct"] == 0.0
        assert bs["distinct_human_identities"] == 1
        assert bs["bot_identities"] == []


def test_maturity_probes_writes_scorecard_table(synthetic_engagement):
    run_probes(synthetic_engagement)
    scorecard = (synthetic_engagement / "recon" / "maturity-scorecard.md")
    assert scorecard.is_file()
    text = scorecard.read_text()
    assert "| Repo |" in text
    assert "| alpha |" in text
    assert "| beta |" in text
    # one table row per repo
    rows = [l for l in text.splitlines()
            if l.startswith("| alpha |") or l.startswith("| beta |")]
    assert len(rows) == 2


def test_maturity_probes_idempotent_rerun(synthetic_engagement):
    first = run_probes(synthetic_engagement)
    second = run_probes(synthetic_engagement)
    assert first["repos"] == second["repos"]
