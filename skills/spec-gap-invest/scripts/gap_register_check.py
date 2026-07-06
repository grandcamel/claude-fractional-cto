#!/usr/bin/env python3
"""gap_register_check.py — validator for the Stage-2 gap register.

Usage:
    python3 gap_register_check.py <register.tsv> --registry <registry.json> \\
        [--config engagement.toml]
    python3 gap_register_check.py --self-test

Exits non-zero and prints a sorted violation list on any of:
  - column-schema violation (header, cell count, enums, ID format,
    effort blank/number rules, evidence_note length, phase_hint,
    commercial_weight, spec_ref, estimated-row-must-carry-band guard,
    unknown deps reference)
  - bad component_id FK (row's component_id not in the registry)
  - coverage not exactly-once over the registry (missing or duplicate)
  - evidence `repo:path` entry missing on disk (paths resolve against the
    [[repos]] paths in engagement.toml)
  - evidence-cell `;`-escaping violation (empty/malformed entries)
  - deps cycle (deps must form a DAG over gap_ids)
  - effort_wk_p90 < effort_wk_p50
  - maturity_items outside the allowed range

Data-driven enums (nothing client-specific is hardcoded):
  - valid `platform` values = the set of platform tags present in the
    component registry;
  - valid evidence repo prefixes = the [[repos]] names in engagement.toml;
  - `variant` values, `phase_hint` values and the maturity-item range come
    from optional registry keys `variants`, `phase_hints`,
    `maturity_item_range` (defaults: A|B|both, p1|p2|p3, [1, 20]).
Status (`met|partial|absent|descoped`) and scope classes (`XS..XL`) are
methodology enums and stay fixed.

Blank-until-estimator rule: scope_class / effort_wk_p50 / effort_wk_p90 /
basis may all be blank before the estimator phase (and stay blank forever on
met/descoped rows). Once a row is priced (p50 set) it must carry BOTH
percentiles and a scope_class band.

Stdlib only. Deterministic (no RNG, no timestamps, sorted output).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "lib"))
from engagement_config import ConfigError, load_config  # noqa: E402

COLUMNS = [
    "gap_id",
    "component_id",
    "layer",
    "platform",
    "variant",
    "status",
    "spec_ref",
    "evidence",
    "evidence_note",
    "scope_class",
    "effort_wk_p50",
    "effort_wk_p90",
    "basis",
    "deps",
    "maturity_items",
    "phase_hint",
    "commercial_weight",
]

STATUSES = {"met", "partial", "absent", "descoped"}
SCOPE_CLASSES = {"XS", "S", "M", "L", "XL"}
DEFAULT_VARIANTS = ("A", "B", "both")
DEFAULT_PHASE_HINTS = ("p1", "p2", "p3")
DEFAULT_MATURITY_RANGE = (1, 20)
EVIDENCE_NOTE_MAX = 200

# Violation class tags (stable strings; the self-test asserts on them).
V_SCHEMA = "schema"
V_FK = "fk"
V_COVERAGE = "coverage"
V_EVIDENCE_PATH = "evidence-path"
V_ESCAPING = "escaping"
V_CYCLE = "deps-cycle"
V_EFFORT = "effort-p90-lt-p50"
V_MATURITY = "maturity-range"

ALL_CLASSES = {V_SCHEMA, V_FK, V_COVERAGE, V_EVIDENCE_PATH,
               V_ESCAPING, V_CYCLE, V_EFFORT, V_MATURITY}


def _num(cell):
    """Parse a numeric cell; return (ok, value_or_None). Blank -> (True, None)."""
    if cell == "":
        return True, None
    try:
        return True, float(cell)
    except ValueError:
        return False, None


def registry_enums(registry):
    """Data-driven enum sets from the registry document."""
    variants = set(registry.get("variants", DEFAULT_VARIANTS))
    phase_hints = set(registry.get("phase_hints", DEFAULT_PHASE_HINTS))
    lo, hi = registry.get("maturity_item_range", DEFAULT_MATURITY_RANGE)
    platforms = {c.get("platform") for c in registry.get("components", [])}
    return variants, phase_hints, (int(lo), int(hi)), platforms


def check_register(rows, registry, header=None, repo_paths=None):
    """Validate parsed rows against the registry.

    rows: list of (lineno, [17 cells]) — lineno is 1-based file line.
    registry: parsed component-registry JSON dict.
    header: the header cell list, or None to skip the header check.
    repo_paths: {repo name: Path} from engagement.toml — evidence `repo:path`
        entries are existence-checked against these roots.
    Returns a sorted list of violation strings, each prefixed "[<class>]".
    """
    violations = []
    repo_paths = repo_paths or {}
    variants, phase_hints, (mat_lo, mat_hi), platforms = registry_enums(registry)

    def add(vclass, lineno, msg):
        where = "line %d" % lineno if lineno else "file"
        violations.append("[%s] %s: %s" % (vclass, where, msg))

    if header is not None and header != COLUMNS:
        add(V_SCHEMA, 1, "header mismatch: expected %s got %s" % (COLUMNS, header))

    components = {c["id"]: c for c in registry.get("components", [])}

    seen_components = {}  # component_id -> [linenos]
    gap_rows = {}         # gap_id -> (lineno, deps list)

    for lineno, cells in rows:
        if len(cells) != len(COLUMNS):
            add(V_SCHEMA, lineno,
                "expected %d columns, got %d" % (len(COLUMNS), len(cells)))
            continue
        row = dict(zip(COLUMNS, cells))
        gap_id = row["gap_id"]
        comp_id = row["component_id"]

        for col in COLUMNS:
            if "\t" in row[col] or "\n" in row[col] or "\r" in row[col]:
                add(V_SCHEMA, lineno, "%s contains tab/newline" % col)

        # --- FK + registry-consistency ---
        comp = components.get(comp_id)
        if comp is None:
            add(V_FK, lineno,
                "component_id %r not in component registry" % comp_id)
        seen_components.setdefault(comp_id, []).append(lineno)

        # --- column schema ---
        if gap_id != "GAP-" + comp_id:
            add(V_SCHEMA, lineno,
                "gap_id %r != 'GAP-' + component_id %r" % (gap_id, comp_id))
        if not row["layer"].isdigit():
            add(V_SCHEMA, lineno, "layer %r not a non-negative integer" % row["layer"])
        elif comp is not None and int(row["layer"]) != comp.get("layer"):
            add(V_SCHEMA, lineno,
                "layer %s does not match registry layer %s"
                % (row["layer"], comp.get("layer")))
        if row["platform"] not in platforms:
            add(V_SCHEMA, lineno,
                "platform %r not among registry platforms %s"
                % (row["platform"], sorted(p for p in platforms if p)))
        elif comp is not None and row["platform"] != comp.get("platform"):
            add(V_SCHEMA, lineno,
                "platform %r does not match registry %r"
                % (row["platform"], comp.get("platform")))
        if row["variant"] not in variants:
            add(V_SCHEMA, lineno, "variant %r invalid" % row["variant"])
        elif comp is not None and row["variant"] != comp.get("variant"):
            add(V_SCHEMA, lineno,
                "variant %r does not match registry %r"
                % (row["variant"], comp.get("variant")))
        if row["status"] not in STATUSES:
            add(V_SCHEMA, lineno, "status %r invalid" % row["status"])
        elif comp is not None:
            reg_descoped = comp.get("status") == "descoped"
            if (row["status"] == "descoped") != reg_descoped:
                add(V_SCHEMA, lineno,
                    "status %r inconsistent with registry status %r "
                    "(descoped iff registry says descoped)"
                    % (row["status"], comp.get("status")))
        if row["spec_ref"] == "":
            add(V_SCHEMA, lineno, "spec_ref is empty")
        if len(row["evidence_note"]) > EVIDENCE_NOTE_MAX:
            add(V_SCHEMA, lineno,
                "evidence_note is %d chars (max %d)"
                % (len(row["evidence_note"]), EVIDENCE_NOTE_MAX))
        # scope_class is blank until the estimator phase and stays blank on
        # met/descoped rows, so blank is valid here.
        if row["scope_class"] not in SCOPE_CLASSES and row["scope_class"] != "":
            add(V_SCHEMA, lineno, "scope_class %r invalid" % row["scope_class"])
        if row["phase_hint"] not in phase_hints:
            add(V_SCHEMA, lineno, "phase_hint %r invalid" % row["phase_hint"])
        if (not row["commercial_weight"].isdigit()
                or not 1 <= int(row["commercial_weight"]) <= 5):
            add(V_SCHEMA, lineno,
                "commercial_weight %r not an integer 1-5"
                % row["commercial_weight"])

        # --- effort rules ---
        ok50, p50 = _num(row["effort_wk_p50"])
        ok90, p90 = _num(row["effort_wk_p90"])
        if not ok50:
            add(V_SCHEMA, lineno,
                "effort_wk_p50 %r is not a number" % row["effort_wk_p50"])
        if not ok90:
            add(V_SCHEMA, lineno,
                "effort_wk_p90 %r is not a number" % row["effort_wk_p90"])
        if row["status"] in ("met", "descoped"):
            if p50 is not None or p90 is not None:
                add(V_SCHEMA, lineno,
                    "effort must be blank when status=%s" % row["status"])
        if (p50 is None) != (p90 is None):
            add(V_SCHEMA, lineno,
                "effort_wk_p50/p90 must be both blank or both set")
        if p50 is not None and p90 is not None and p90 < p50:
            add(V_EFFORT, lineno,
                "effort_wk_p90 %g < effort_wk_p50 %g" % (p90, p50))
        if p50 is not None and row["scope_class"] == "":
            add(V_SCHEMA, lineno,
                "scope_class blank on an estimated row (estimator must band "
                "every row it prices)")

        # --- evidence cell ---
        evidence = row["evidence"]
        if evidence == "":
            if row["status"] != "descoped":
                add(V_SCHEMA, lineno,
                    "evidence empty (only allowed when status=descoped)")
        else:
            for entry in evidence.split(";"):
                if entry == "":
                    add(V_ESCAPING, lineno,
                        "empty evidence entry (stray ';' — the ';' escaping "
                        "rule forbids ';' inside an entry)")
                    continue
                parts = entry.split(":")
                if parts[0] == "absent":
                    if len(parts) != 2 or parts[1].strip() == "":
                        add(V_ESCAPING, lineno,
                            "malformed absent-entry %r "
                            "(expected 'absent:<search terms>')" % entry)
                elif parts[0] in repo_paths:
                    if len(parts) not in (2, 3) or parts[1].strip() == "":
                        add(V_ESCAPING, lineno,
                            "malformed evidence entry %r "
                            "(expected 'repo:path[:symbol]')" % entry)
                        continue
                    if not (repo_paths[parts[0]] / parts[1]).exists():
                        add(V_EVIDENCE_PATH, lineno,
                            "evidence path missing on disk: %s:%s"
                            % (parts[0], parts[1]))
                else:
                    add(V_ESCAPING, lineno,
                        "evidence entry %r has unknown prefix %r (expected a "
                        "configured repo name or 'absent'; likely a "
                        "';'-escaping violation)" % (entry, parts[0]))

        # --- deps / maturity parsed later (need all gap_ids first) ---
        deps = [d.strip() for d in row["deps"].split(",") if d.strip() != ""]
        if gap_id not in gap_rows:  # first occurrence wins for the DAG
            gap_rows[gap_id] = (lineno, deps)

        if row["maturity_items"] != "":
            for tok in row["maturity_items"].split(","):
                tok = tok.strip()
                if not tok.isdigit():
                    add(V_MATURITY, lineno,
                        "maturity_items token %r not an integer" % tok)
                elif not mat_lo <= int(tok) <= mat_hi:
                    add(V_MATURITY, lineno,
                        "maturity item %s outside %d-%d" % (tok, mat_lo, mat_hi))

    # --- coverage: exactly-once over the full registry ---
    for comp_id in sorted(components):
        lines = seen_components.get(comp_id, [])
        if len(lines) == 0:
            add(V_COVERAGE, 0,
                "registry component %s has no register row" % comp_id)
        elif len(lines) > 1:
            add(V_COVERAGE, lines[1],
                "registry component %s covered by %d rows (lines %s)"
                % (comp_id, len(lines), ",".join(map(str, lines))))

    # --- deps: known references + DAG over gap_ids ---
    for gap_id in sorted(gap_rows):
        lineno, deps = gap_rows[gap_id]
        for d in deps:
            if d not in gap_rows:
                add(V_SCHEMA, lineno,
                    "deps references unknown gap_id %r" % d)

    WHITE, GRAY, BLACK = 0, 1, 2
    color = {g: WHITE for g in gap_rows}
    reported_cycles = set()

    def visit(node, stack):
        color[node] = GRAY
        stack.append(node)
        for d in gap_rows[node][1]:
            if d not in gap_rows:
                continue
            if color[d] == GRAY:
                cyc = tuple(stack[stack.index(d):] + [d])
                key = frozenset(cyc)
                if key not in reported_cycles:
                    reported_cycles.add(key)
                    add(V_CYCLE, gap_rows[node][0],
                        "deps cycle: %s" % " -> ".join(cyc))
            elif color[d] == WHITE:
                visit(d, stack)
        stack.pop()
        color[node] = BLACK

    for g in sorted(gap_rows):
        if color[g] == WHITE:
            visit(g, [])

    return sorted(violations)


def load_tsv(path):
    """Read a TSV; returns (header_cells, rows) with rows=[(lineno, cells)]."""
    with open(path, "r", encoding="utf-8", newline="") as f:
        lines = f.read().split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    if not lines:
        return [], []
    header = lines[0].split("\t")
    rows = [(i + 2, line.split("\t")) for i, line in enumerate(lines[1:])
            if line != ""]
    return header, rows


def run(register_path, registry_path, config_path=None):
    cfg = load_config(config_path)
    repo_paths = {r.name: r.path for r in cfg.repos}
    header, rows = load_tsv(register_path)
    with open(registry_path, "r", encoding="utf-8") as f:
        registry = json.load(f)
    violations = check_register(rows, registry, header=header,
                                repo_paths=repo_paths)
    if violations:
        print("FAIL: %d violation(s) in %s" % (len(violations), register_path))
        for v in violations:
            print("  " + v)
        return 1
    print("OK: %s — %d rows, coverage exactly-once over %d components"
          % (register_path, len(rows), len(registry.get("components", []))))
    return 0


# ---------------------------------------------------------------------------
# --self-test
# ---------------------------------------------------------------------------

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
FIXTURE_TSV = FIXTURES / "gap-register-fixture.tsv"
FIXTURE_REGISTRY = FIXTURES / "gap-register-fixture-registry.json"
FIXTURE_CONFIG = FIXTURES / "engagement.toml"

# gap_ids of the deliberately planted violation rows in the fixture, mapped
# to the violation class(es) each one must trigger. Rows NOT listed here
# (plus the registry entry L5-MIS-01 that has no row) form the clean set.
PLANTED = {
    "GAP-L1-SCH-01": {V_SCHEMA},          # bad status enum
    "GAP-L5-FKX-99": {V_FK},              # component_id not in registry
    "GAP-L4-DUP-01_dup": {V_COVERAGE},    # duplicate row (see note below)
    "GAP-L6-EVD-01": {V_EVIDENCE_PATH},   # repo:path missing on disk
    "GAP-L5-ESC-01": {V_ESCAPING},        # malformed ';'-split entry
    "GAP-L2-CYC-02": {V_CYCLE},           # cycle with GAP-L2-CYC-01 (the
                                          # back-edge is reported on CYC-02)
    "GAP-L3-EFF-01": {V_EFFORT},          # p90 < p50
    "GAP-L7-MAT-01": {V_MATURITY},        # maturity item 25
    "GAP-L4-BND-01": {V_SCHEMA},          # estimated row, blank scope_class
}
# The coverage violation is planted two ways: L4-DUP-01 appears twice
# (duplicate) and L5-MIS-01 appears zero times (missing).


def self_test():
    header, rows = load_tsv(FIXTURE_TSV)
    with open(FIXTURE_REGISTRY, "r", encoding="utf-8") as f:
        registry = json.load(f)
    cfg = load_config(FIXTURE_CONFIG)
    repo_paths = {r.name: r.path for r in cfg.repos}

    failures = []

    # 1) Full fixture: every violation class must be caught.
    violations = check_register(rows, registry, header=header,
                                repo_paths=repo_paths)
    caught = {v.split("]")[0].lstrip("[") for v in violations}
    for vclass in sorted(ALL_CLASSES):
        if vclass not in caught:
            failures.append("planted %r violation NOT caught" % vclass)

    # 2) Per-row: each planted row triggers its expected class.
    for gap_id, classes in sorted(PLANTED.items()):
        probe = gap_id.replace("_dup", "")
        row_lines = [ln for ln, cells in rows if cells and cells[0] == probe]
        for vclass in sorted(classes):
            hits = [v for v in violations
                    if v.startswith("[%s]" % vclass)
                    and any(("line %d" % ln) in v for ln in row_lines)]
            if not hits:
                failures.append("row %s: expected [%s] violation, none found"
                                % (probe, vclass))
    if not any(v.startswith("[%s]" % V_COVERAGE) and "L5-MIS-01" in v
               for v in violations):
        failures.append("missing-coverage for L5-MIS-01 not caught")

    # 3) Clean subset must pass: drop planted rows, the duplicate, and the
    #    registry entries whose rows were planted-bad, then re-validate.
    planted_gaps = {g.replace("_dup", "") for g in PLANTED}
    planted_gaps.add("GAP-L2-CYC-01")  # partner of the cycle
    clean_rows, seen = [], set()
    for lineno, cells in rows:
        gid = cells[0] if cells else ""
        if gid in planted_gaps or gid in seen:
            continue
        seen.add(gid)
        clean_rows.append((lineno, cells))
    clean_comp_ids = {cells[1] for _, cells in clean_rows}
    clean_registry = {
        "version": registry["version"],
        "components": [c for c in registry["components"]
                       if c["id"] in clean_comp_ids],
    }
    clean_violations = check_register(clean_rows, clean_registry,
                                      header=header, repo_paths=repo_paths)
    if clean_violations:
        failures.append("clean row set did NOT pass: %s"
                        % "; ".join(clean_violations))

    print("self-test: %d fixture rows, %d violations on full fixture, "
          "%d clean rows" % (len(rows), len(violations), len(clean_rows)))
    if failures:
        print("SELF-TEST FAIL: %d assertion(s)" % len(failures))
        for msg in failures:
            print("  " + msg)
        return 1
    print("SELF-TEST OK: all %d violation classes caught; clean rows pass"
          % len(ALL_CLASSES))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Gap-register validator (see module docstring)")
    ap.add_argument("register", nargs="?", help="path to register.tsv")
    ap.add_argument("--registry", help="path to component-registry.json")
    ap.add_argument("--config", default=None,
                    help="engagement.toml (default: nearest one walking up)")
    ap.add_argument("--self-test", action="store_true",
                    help="validate the planted-violation fixture")
    args = ap.parse_args(argv)

    if args.self_test:
        return self_test()
    if not args.register or not args.registry:
        ap.print_usage(sys.stderr)
        print("error: <register.tsv> and --registry are required "
              "(or use --self-test)", file=sys.stderr)
        return 2
    try:
        return run(args.register, args.registry, config_path=args.config)
    except ConfigError as exc:
        print("gap_register_check: config error: %s" % exc, file=sys.stderr)
        return 2
    except (OSError, json.JSONDecodeError) as exc:
        print("gap_register_check: input error: %s" % exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
