"""Tests for the client-workspace skill: workspace scaffolding and the
byte-clean client-repo audit. Uses only synthetic fixtures from conftest."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from engagement_config import load_config  # lib/ is on sys.path via conftest

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = PLUGIN_ROOT / "skills" / "client-workspace" / "scripts"
SCAFFOLD = SCRIPTS / "scaffold_workspace.py"
AUDIT = SCRIPTS / "byte_clean_audit.py"


def run(script: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(script), *args],
                          capture_output=True, text=True)


def scaffold(root: Path) -> subprocess.CompletedProcess:
    return run(SCAFFOLD, "--root", str(root), "--client", "testco",
               "--repo", "alpha=alpha:testco/alpha",
               "--repo", "beta=beta")


# ---------------------------------------------------------------- scaffold

def test_scaffold_creates_loadable_workspace(tmp_path):
    root = tmp_path / "ws"
    r = scaffold(root)
    assert r.returncode == 0, r.stderr

    # engagement.toml parses through the shared lib loader
    cfg = load_config(root / "engagement.toml")
    assert cfg.client == "testco"
    assert [x.name for x in cfg.repos] == ["alpha", "beta"]
    assert cfg.repo("alpha").remote == "testco/alpha"
    assert cfg.repo("alpha").path == (root / "alpha").resolve()
    # methodology defaults survive the derivation from the example
    assert cfg.no_merges is True
    assert cfg.date_field == "author"
    assert cfg.placeholder_cutoff == "2020-01-01"

    # git-initialized analysis repo + dirs + stubs
    assert (root / ".git").is_dir()
    for rel in ("docs/tools/.gitkeep", "docs/orchestration/.gitkeep",
                "RECONCILIATION.md", ".gitignore"):
        assert (root / rel).is_file(), f"missing {rel}"

    gitignore = (root / ".gitignore").read_text()
    for needle in ("/alpha/", "/beta/", "*.db", "docs/tools/velocity/",
                   "recon/raw/"):
        assert needle in gitignore, f".gitignore lacks {needle}"

    recon = (root / "RECONCILIATION.md").read_text()
    assert "no-merges" in recon or "--no-merges" in recon
    assert "placeholder" in recon.lower()
    assert "reproduce old numbers" in recon.lower()

    assert "next steps" in r.stdout.lower()


def test_scaffold_rerun_is_idempotent(tmp_path):
    root = tmp_path / "ws"
    assert scaffold(root).returncode == 0

    toml_before = (root / "engagement.toml").read_text()
    recon_before = (root / "RECONCILIATION.md").read_text()
    gitignore_before = (root / ".gitignore").read_text()

    r2 = scaffold(root)
    assert r2.returncode == 0, r2.stderr

    assert (root / "engagement.toml").read_text() == toml_before
    assert (root / "RECONCILIATION.md").read_text() == recon_before
    assert (root / ".gitignore").read_text() == gitignore_before


def test_scaffold_never_clobbers_engagement_toml(tmp_path):
    root = tmp_path / "ws"
    assert scaffold(root).returncode == 0
    cfg_path = root / "engagement.toml"
    hand_edited = cfg_path.read_text() + "\n# hand-tuned by consultant\n"
    cfg_path.write_text(hand_edited)

    r = scaffold(root)
    assert r.returncode == 0
    assert cfg_path.read_text() == hand_edited


# ------------------------------------------------------------------- audit

def test_audit_passes_on_clean_repos(synthetic_engagement):
    r = run(AUDIT, "--config", str(synthetic_engagement / "engagement.toml"))
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.count("PASS") == 2
    assert "VIOLATION" not in r.stdout


def test_audit_fails_after_dirtying_a_repo(synthetic_engagement):
    cfg = load_config(synthetic_engagement / "engagement.toml")
    # a consultant "accidentally" drops a tool artifact into a client repo
    (cfg.repo("alpha").path / "stray-artifact.txt").write_text("oops\n")

    r = run(AUDIT, "--config", str(synthetic_engagement / "engagement.toml"))
    assert r.returncode != 0
    assert "VIOLATION" in r.stdout
    assert "stray-artifact.txt" in r.stdout
    # the untouched repo still passes
    assert "PASS       beta" in r.stdout
