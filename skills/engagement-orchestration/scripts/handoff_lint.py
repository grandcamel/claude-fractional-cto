#!/usr/bin/env python3
"""Lint an instantiated handoff package before handing it to an executor.

A fresh executor session runs the package with zero shared context, so
handoff defects burn whole sessions. This lint catches the known classes:

  - kickoff prompt without an ABSOLUTE workflow-script path (a fresh
    session's cwd is not guaranteed)
  - missing explicit-approval gate sentence ("approval must be explicit;
    silence or an unrelated question is not approval")
  - missing recovery matrix, or one that lacks either recovery mode
    (same-session resumeFromRunId AND cross-session args.startAtPhase)
  - missing machine-checkable preconditions checklist (with abort-and-report
    semantics)
  - malformed RUN-LOG table header (must be the canonical 5-column form)
  - unfilled {{...}} placeholders, EXCEPT the explicitly-allowed overlay
    slots that hold engagement-private content
  - workflow scripts under workflows/ that do not parse as async-function
    bodies (`node --check` after stripping `export` and wrapping in
    `(async () => { ... })`; skipped with a notice when node is absent)

Usage:
    python3 handoff_lint.py [--config PATH]   # locate via engagement.toml
    python3 handoff_lint.py --dir ORCH_DIR    # lint a package dir directly

Exits nonzero on violations, listing each. Stdlib only.
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

# scripts/ -> engagement-orchestration/ -> skills/ -> plugin root
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "lib"))

# Overlay slots the planning session fills with engagement-private content
# (client decisions, verbatim trap corrections, column specs). Any other
# unfilled {{...}} placeholder is a scaffold defect.
ALLOWED_OVERLAY_SLOTS = {
    "MISSION", "BUDGET", "STAGE_LIST", "APPROVAL_DATE", "LOCKED_DECISIONS",
    "KNOWN_TRAPS", "PRECONDITIONS_EXTRA", "BRANCH", "GATE_TABLE",
    "DIRECTORY_MAP", "ID_CONVENTIONS", "COMMIT_PATHS",
    "OUTPUT_CONTRACTS", "REGISTER_COLUMN_SPEC", "TOOL_CONTRACTS",
    "RUBRIC_ANCHORS",
}

EXPECTED_FILES = ("HANDOFF.md", "file-contract.md", "schemas.md",
                  "RUN-LOG.md")
RUNLOG_HEADER = ["stage", "runId", "status", "gate", "commit"]
PLACEHOLDER_RE = re.compile(r"\{\{([A-Za-z0-9_]+)\}\}")
JS_PATH_RE = re.compile(r"[^\s'\"`()]+\.js\b")


def kickoff_section(text: str) -> str | None:
    """Return the body of the first heading containing 'kickoff'."""
    lines = text.splitlines()
    start = None
    for i, line in enumerate(lines):
        if line.lstrip().startswith("#") and "kickoff" in line.lower():
            start = i + 1
            break
    if start is None:
        return None
    end = len(lines)
    for j in range(start, len(lines)):
        if lines[j].startswith("#"):
            end = j
            break
    return "\n".join(lines[start:end])


def check_handoff(text: str) -> list[str]:
    v: list[str] = []
    sect = kickoff_section(text)
    if sect is None:
        v.append("HANDOFF.md: no copy-paste KICKOFF section (heading "
                 "containing 'kickoff')")
    else:
        js_paths = JS_PATH_RE.findall(sect)
        if not js_paths:
            v.append("HANDOFF.md: kickoff prompt names no workflow script "
                     "(.js path)")
        elif not any(p.startswith("/") for p in js_paths):
            v.append("HANDOFF.md: kickoff prompt script path is not "
                     "absolute (fresh-session cwd is not guaranteed): "
                     + ", ".join(js_paths[:3]))

    low = text.lower()
    if "approval must be explicit" not in low or "not approval" not in low:
        v.append('HANDOFF.md: gate-protocol explicit-approval sentence '
                 'missing ("Approval must be explicit ... silence or an '
                 'unrelated question is not approval")')
    if not re.search(r"^#+.*recovery", text, re.I | re.M):
        v.append("HANDOFF.md: no interruption-recovery section heading")
    if "resumeFromRunId" not in text:
        v.append("HANDOFF.md: recovery matrix missing the same-session mode "
                 "(resumeFromRunId)")
    if "startAtPhase" not in text:
        v.append("HANDOFF.md: recovery matrix missing the cross-session "
                 "mode (args.startAtPhase)")
    if "precondition" not in low:
        v.append("HANDOFF.md: no preconditions checklist")
    elif "abort" not in low:
        v.append("HANDOFF.md: preconditions checklist lacks abort-and-report "
                 "semantics")
    return v


def check_runlog(text: str) -> str | None:
    lines = text.splitlines()
    for i, line in enumerate(lines):
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if cells == RUNLOG_HEADER:
            for nxt in lines[i + 1:]:
                if not nxt.strip():
                    continue
                sep = [c.strip() for c in nxt.strip().strip("|").split("|")]
                if len(sep) == len(RUNLOG_HEADER) and all(
                        re.fullmatch(r":?-{2,}:?", c) for c in sep):
                    return None
                return ("RUN-LOG.md: header found but its separator row is "
                        "malformed (need 5 dash cells)")
            return "RUN-LOG.md: header found but no separator row follows"
    return ("RUN-LOG.md: canonical 5-column header not found (| "
            + " | ".join(RUNLOG_HEADER) + " |)")


def check_placeholders(files: dict[Path, str], orch: Path) -> list[str]:
    v: list[str] = []
    for path in sorted(files):
        names = sorted(set(PLACEHOLDER_RE.findall(files[path])))
        for n in names:
            if n not in ALLOWED_OVERLAY_SLOTS:
                v.append(f"{path.relative_to(orch)}: unfilled placeholder "
                         f"{{{{{n}}}}} (not an allowed overlay slot)")
    return v


def check_workflows(orch: Path) -> tuple[list[str], list[str]]:
    """Workflow scripts are async-function BODIES, not modules: top-level
    return/await are legal there but `node --check` on the raw file rejects
    them. Validate by stripping `export` and wrapping in (async () => {})."""
    v: list[str] = []
    notices: list[str] = []
    wf = orch / "workflows"
    scripts = sorted(wf.glob("*.js")) if wf.is_dir() else []
    if not scripts:
        v.append("workflows/: no .js workflow scripts found")
        return v, notices
    node = shutil.which("node")
    if node is None:
        notices.append(f"notice: node not found — skipping the workflow "
                       f"parse check ({len(scripts)} script(s) unchecked)")
        return v, notices
    for s in scripts:
        body = re.sub(r"(?m)^(\s*)export\s+", r"\1", s.read_text())
        wrapped = "(async () => {\n" + body + "\n});\n"
        tmp = None
        try:
            with tempfile.NamedTemporaryFile("w", suffix=".js",
                                             delete=False) as fh:
                fh.write(wrapped)
                tmp = fh.name
            r = subprocess.run([node, "--check", tmp],
                               capture_output=True, text=True)
            if r.returncode != 0:
                first = ((r.stderr or r.stdout).strip().splitlines()
                         or ["node --check failed"])[0]
                v.append(f"workflows/{s.name}: does not parse as an "
                         f"async-function body: {first}")
        finally:
            if tmp:
                Path(tmp).unlink(missing_ok=True)
    return v, notices


def lint(orch: Path) -> int:
    print(f"handoff lint — {orch}")
    if not orch.is_dir():
        print(f"VIOLATION: package directory missing: {orch}")
        return 1

    violations: list[str] = []
    texts: dict[Path, str] = {}
    for name in EXPECTED_FILES:
        p = orch / name
        if p.is_file():
            texts[p] = p.read_text()
        else:
            violations.append(f"missing package file: {name}")

    handoff = orch / "HANDOFF.md"
    if handoff in texts:
        violations += check_handoff(texts[handoff])
    runlog = orch / "RUN-LOG.md"
    if runlog in texts:
        err = check_runlog(texts[runlog])
        if err:
            violations.append(err)

    wf_dir = orch / "workflows"
    wf_texts = ({p: p.read_text() for p in sorted(wf_dir.glob("*.js"))}
                if wf_dir.is_dir() else {})
    violations += check_placeholders({**texts, **wf_texts}, orch)

    wf_violations, notices = check_workflows(orch)
    violations += wf_violations
    for n in notices:
        print(n)

    if violations:
        for x in violations:
            print(f"VIOLATION: {x}")
        print(f"\nresult: {len(violations)} violation(s) — fix before "
              f"handing the package to an executor session")
        return 1
    print("result: lint clean — package is ready to hand off")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--config", type=Path, default=None,
                    help="path to engagement.toml (default: nearest one "
                         "walking upward from cwd)")
    ap.add_argument("--dir", type=Path, default=None,
                    help="orchestration package directory (overrides "
                         "--config discovery)")
    args = ap.parse_args(argv)
    if args.dir:
        orch = args.dir.resolve()
    else:
        from engagement_config import load_config
        cfg = load_config(args.config)
        orch = (cfg.root / cfg.dirs.get("orchestration",
                                        "docs/orchestration")).resolve()
    return lint(orch)


if __name__ == "__main__":
    sys.exit(main())
