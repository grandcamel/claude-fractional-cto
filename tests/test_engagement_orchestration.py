"""Tests for the engagement-orchestration skill: handoff-package scaffolding
and linting. Uses only synthetic fixtures from conftest."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = PLUGIN_ROOT / "skills" / "engagement-orchestration" / "scripts"
SCAFFOLD = SCRIPTS / "scaffold_handoff.py"
LINT = SCRIPTS / "handoff_lint.py"

PACKAGE_FILES = ("HANDOFF.md", "file-contract.md", "schemas.md",
                 "RUN-LOG.md", "workflows/stage1.js")


def run(script: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(script), *args],
                          capture_output=True, text=True)


def scaffold(root: Path) -> subprocess.CompletedProcess:
    return run(SCAFFOLD, "--config", str(root / "engagement.toml"))


def lint(root: Path) -> subprocess.CompletedProcess:
    return run(LINT, "--config", str(root / "engagement.toml"))


def orch(root: Path) -> Path:
    # the synthetic fixture defines no [dirs], so the default applies
    return root / "docs" / "orchestration"


# ---------------------------------------------------------------- scaffold

def test_scaffold_instantiates_full_package(synthetic_engagement):
    r = scaffold(synthetic_engagement)
    assert r.returncode == 0, r.stderr
    pkg = orch(synthetic_engagement)
    for rel in PACKAGE_FILES:
        assert (pkg / rel).is_file(), f"missing {rel}"

    handoff = (pkg / "HANDOFF.md").read_text()
    # client + absolute paths filled at scaffold time
    assert "testco" in handoff
    assert "{{CLIENT}}" not in handoff
    assert str(pkg / "workflows" / "stage1.js") in handoff
    assert "{{KICKOFF_SCRIPT_ABS_PATH}}" not in handoff
    assert "{{ENGAGEMENT_ROOT}}" not in handoff
    # overlay slots left visibly marked, with the overlay note
    for slot in ("{{LOCKED_DECISIONS}}", "{{KNOWN_TRAPS}}", "{{STAGE_LIST}}"):
        assert slot in handoff, f"overlay slot {slot} not marked"
    assert "per-engagement overlay" in handoff

    skeleton = (pkg / "workflows" / "stage1.js").read_text()
    assert "{{STAGE_NAME}}" not in skeleton
    assert "stage1" in skeleton
    assert str(synthetic_engagement.resolve()) in skeleton  # ENGAGEMENT_ROOT
    assert "startAtPhase" in skeleton
    assert "JSON.parse(args)" in skeleton  # defensive args parse

    runlog = (pkg / "RUN-LOG.md").read_text()
    assert "| stage | runId | status | gate | commit |" in runlog
    assert "testco" in runlog

    # scaffold names the remaining overlay slots for the planning session
    assert "overlay" in r.stdout.lower()


def test_scaffold_rerun_is_idempotent_and_never_clobbers(synthetic_engagement):
    assert scaffold(synthetic_engagement).returncode == 0
    pkg = orch(synthetic_engagement)

    # the planning session fills an overlay slot by hand...
    handoff_path = pkg / "HANDOFF.md"
    edited = handoff_path.read_text().replace(
        "{{LOCKED_DECISIONS}}", "- decision one (user-approved)")
    handoff_path.write_text(edited)
    before = {rel: (pkg / rel).read_text() for rel in PACKAGE_FILES}

    # ...and a re-run must not undo any of it
    r2 = scaffold(synthetic_engagement)
    assert r2.returncode == 0, r2.stderr
    for rel in PACKAGE_FILES:
        assert (pkg / rel).read_text() == before[rel], f"{rel} clobbered"
    assert "left untouched" in r2.stdout


# -------------------------------------------------------------------- lint

def test_lint_passes_on_fresh_scaffold(synthetic_engagement):
    assert scaffold(synthetic_engagement).returncode == 0
    r = lint(synthetic_engagement)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "lint clean" in r.stdout


def test_lint_flags_missing_gate_sentence(synthetic_engagement):
    assert scaffold(synthetic_engagement).returncode == 0
    handoff = orch(synthetic_engagement) / "HANDOFF.md"
    text = (handoff.read_text()
            .replace("Approval must be explicit", "Approval is assumed")
            .replace("is not approval", "counts as consent"))
    handoff.write_text(text)

    r = lint(synthetic_engagement)
    assert r.returncode != 0
    assert "explicit-approval" in r.stdout


def test_lint_flags_relative_kickoff_path(synthetic_engagement):
    assert scaffold(synthetic_engagement).returncode == 0
    pkg = orch(synthetic_engagement)
    handoff = pkg / "HANDOFF.md"
    abs_path = str(pkg / "workflows" / "stage1.js")
    handoff.write_text(handoff.read_text()
                       .replace(abs_path, "workflows/stage1.js"))

    r = lint(synthetic_engagement)
    assert r.returncode != 0
    assert "not absolute" in r.stdout


def test_lint_flags_unfilled_placeholder(synthetic_engagement):
    assert scaffold(synthetic_engagement).returncode == 0
    schemas = orch(synthetic_engagement) / "schemas.md"
    schemas.write_text(schemas.read_text()
                       + "\nReport header: {{CLIENT}} engagement\n")

    r = lint(synthetic_engagement)
    assert r.returncode != 0
    assert "{{CLIENT}}" in r.stdout
    assert "overlay slot" in r.stdout


def test_lint_flags_malformed_runlog_header(synthetic_engagement):
    assert scaffold(synthetic_engagement).returncode == 0
    runlog = orch(synthetic_engagement) / "RUN-LOG.md"
    runlog.write_text("# Run Log\n\n"
                      "| stage | status | gate | commit |\n"
                      "|---|---|---|---|\n")

    r = lint(synthetic_engagement)
    assert r.returncode != 0
    assert "RUN-LOG.md" in r.stdout
    assert "header" in r.stdout


def test_lint_allows_overlay_slots_but_reports_missing_files(tmp_path):
    # --dir mode on an empty directory: every package file is a violation
    empty = tmp_path / "empty-package"
    empty.mkdir()
    r = run(LINT, "--dir", str(empty))
    assert r.returncode != 0
    for name in ("HANDOFF.md", "file-contract.md", "schemas.md",
                 "RUN-LOG.md"):
        assert name in r.stdout
