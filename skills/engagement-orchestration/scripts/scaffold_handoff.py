#!/usr/bin/env python3
"""Instantiate the handoff-package templates into an engagement workspace.

The handoff package is the ONLY deliverable of a planning session: it is what
lets a FRESH executor session run a staged, human-gated pipeline with zero
shared context. This script copies the skill's templates into
`<engagement-root>/<dirs.orchestration or docs/orchestration>/`, filling the
scaffold-time placeholders (client slug, absolute paths, date) and leaving
the OVERLAY SLOTS visibly marked — engagement-confidential content (mission,
locked decisions, verbatim known-trap corrections, column specs) that the
planning session fills in the private analysis repo, never in this plugin.

Usage:
    python3 scaffold_handoff.py [--config PATH] [--stage-script NAME.js]

Creates (never clobbers existing files; safe to re-run):
    HANDOFF.md  file-contract.md  schemas.md  RUN-LOG.md
    workflows/<stage-script>          (from workflow-skeleton.js)

After scaffolding: fill the overlay slots, author the remaining stage
scripts from the skeleton, then run handoff_lint.py before handing off.
Stdlib only.
"""
from __future__ import annotations

import argparse
import datetime
import re
import sys
from pathlib import Path

# scripts/ -> engagement-orchestration/ -> skills/ -> plugin root
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "lib"))

from engagement_config import load_config  # noqa: E402

TEMPLATES = Path(__file__).resolve().parents[1] / "templates"
PLACEHOLDER_RE = re.compile(r"\{\{([A-Za-z0-9_]+)\}\}")

# (template file, destination relative to the orchestration dir)
PACKAGE = [
    ("HANDOFF.template.md", "HANDOFF.md"),
    ("file-contract.template.md", "file-contract.md"),
    ("schemas.template.md", "schemas.md"),
    ("RUN-LOG.template.md", "RUN-LOG.md"),
    ("workflow-skeleton.js", None),  # destination depends on --stage-script
]


def render(template: Path, fills: dict[str, str]) -> str:
    text = template.read_text()
    for key, value in fills.items():
        text = text.replace("{{%s}}" % key, value)
    return text


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--config", type=Path, default=None,
                    help="path to engagement.toml (default: nearest one "
                         "walking upward from cwd)")
    ap.add_argument("--stage-script", default="stage1.js",
                    metavar="NAME.js",
                    help="filename for the instantiated workflow skeleton "
                         "under workflows/ (default: stage1.js; re-run with "
                         "another name to add more stage skeletons)")
    args = ap.parse_args(argv)

    cfg = load_config(args.config)
    orch = (cfg.root / cfg.dirs.get("orchestration",
                                    "docs/orchestration")).resolve()
    stage_rel = "workflows/" + args.stage_script
    kickoff_abs = orch / "workflows" / args.stage_script

    fills = {
        "CLIENT": cfg.client,
        "ENGAGEMENT_ROOT": str(cfg.root),
        "ORCHESTRATION_DIR": str(orch),
        "KICKOFF_SCRIPT_ABS_PATH": str(kickoff_abs),
        "SCAFFOLD_DATE": datetime.date.today().isoformat(),
        "STAGE_NAME": Path(args.stage_script).stem,
    }

    created: list[str] = []
    skipped: list[str] = []
    overlay: dict[str, list[str]] = {}
    for tpl_name, rel in PACKAGE:
        rel = rel or stage_rel
        dest = orch / rel
        if dest.exists():
            skipped.append(rel)
            continue
        text = render(TEMPLATES / tpl_name, fills)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text)
        created.append(rel)
        slots = sorted(set(PLACEHOLDER_RE.findall(text)))
        if slots:
            overlay[rel] = slots

    print(f"handoff package: {orch}")
    print("created: " + (", ".join(created) if created else "nothing"))
    if skipped:
        print("left untouched (already exist): " + ", ".join(skipped))

    if overlay:
        print("\noverlay slots left for the planning session "
              "(engagement-private content — fill before handing off):")
        for rel in sorted(overlay):
            print(f"  {rel}: " + ", ".join("{{%s}}" % s
                                           for s in overlay[rel]))
    print("\nnext steps:")
    print("  1. fill every overlay slot above (locked decisions and "
          "known-trap corrections VERBATIM)")
    print("  2. author the stage workflow scripts under workflows/ from the "
          "instantiated skeleton")
    print(f"  3. lint before handing off: python3 handoff_lint.py "
          f"--dir {orch}")
    print("  4. commit the package to the analysis repo (explicit paths, "
          "never git add -A)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
