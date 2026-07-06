#!/usr/bin/env python3
"""product_catalog_check.py — validator for a stage-4 product catalog.

Part of the product-rank skill (claude-fractional-cto plugin).

Usage:
    python3 product_catalog_check.py <catalog.tsv> --registry <registry.json>
        [--config <engagement.toml>] [--schema <schema.json>] [--pre-ttfd]
        [--min 15] [--max 30]
    python3 product_catalog_check.py --self-test

Exits non-zero and prints a violation list on any of:
  [schema]         column-schema violation: header, cell count, enum/token
                   values, product_id format (PRD-<nn> canonical;
                   TMP-<shard>-<nn> in miner shards), name/one_liner/buyer/
                   evidence_note lengths, tab/newline inside cells
  [buyer-persona]  buyer matches the generic-segment denylist — a nameable
                   persona is required ("everyone" is a boundary violation,
                   not a buyer)
  [dup-product-id] duplicate product_id
  [component-fk]   component_ids empty, or an id not in the registry JSON
  [escaping]       evidence-cell escaping violation (empty/malformed
                   entries, unknown prefix — usually a stray ';')
  [evidence-path]  evidence `<repo>:path[:symbol]` or `doc:<path>` entry
                   missing on disk (repo names/paths come from
                   engagement.toml [[repos]]; doc paths resolve under the
                   engagement root)
  [registry-ref]   evidence `registry:<component_id>` not in the registry
  [row-count]      row count outside the --min/--max band (default 15-30,
                   the fine-grained-mining band)
  [ttfd]           under --pre-ttfd all three ttfd columns must be blank;
                   otherwise ttfd_gap_count is an integer >= 0,
                   ttfd_wk_p50/p90 are numbers >= 0, p90 >= p50, and
                   gap_count==0 iff p90==0

Enum values are data-driven via --schema JSON (any subset of: verticals,
platforms, variants, monetization, standalone, sources, shards,
buyer_denylist). Defaults: variants/monetization/standalone/sources are
fixed methodology enums; verticals/platforms/shards accept any lowercase
token (they are engagement content — lock explicit lists in your schema
JSON when you publish a catalog).

Stdlib only. Deterministic (no RNG, no timestamps, sorted output).
"""

import argparse
import json
import re
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "lib"))

from engagement_config import ConfigError, load_config  # noqa: E402

COLUMNS = [
    "product_id",
    "name",
    "one_liner",
    "buyer",
    "vertical",
    "platform",
    "variant_fit",
    "monetization_today",
    "standalone",
    "source",
    "component_ids",
    "evidence",
    "evidence_note",
    "ttfd_gap_count",
    "ttfd_wk_p50",
    "ttfd_wk_p90",
]

# Data-driven enums. A list = closed enum; None = any lowercase token
# (engagement content — lock a list via --schema when publishing).
DEFAULT_SCHEMA = {
    "verticals": None,
    "platforms": None,
    "variants": ["A", "B", "both"],
    "monetization": ["live-billing", "designed-unpriced", "keys-only", "none"],
    "standalone": ["yes", "no"],
    "sources": ["live-surface", "descoped", "latent"],
    "shards": None,
    "buyer_denylist": ["everyone", "anyone", "everybody", "smb", "smbs",
                       "businesses", "small businesses", "companies",
                       "users", "customers", "consumers", "the market"],
}
_ENUM_COLS = (("vertical", "verticals"), ("platform", "platforms"),
              ("variant_fit", "variants"),
              ("monetization_today", "monetization"),
              ("standalone", "standalone"), ("source", "sources"))

ROW_MIN, ROW_MAX = 15, 30
TOKEN_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
PRD_RE = re.compile(r"^PRD-\d{2}$")
TMP_RE = re.compile(r"^TMP-([a-z0-9][a-z0-9-]*)-\d{2}$")

# Violation class tags (stable strings; the self-test asserts on them).
V_SCHEMA = "schema"
V_BUYER = "buyer-persona"
V_DUP = "dup-product-id"
V_FK = "component-fk"
V_ESCAPING = "escaping"
V_EVIDENCE_PATH = "evidence-path"
V_REGISTRY_REF = "registry-ref"
V_ROWCOUNT = "row-count"
V_TTFD = "ttfd"
ALL_CLASSES = {V_SCHEMA, V_BUYER, V_DUP, V_FK, V_ESCAPING, V_EVIDENCE_PATH,
               V_REGISTRY_REF, V_ROWCOUNT, V_TTFD}


def load_schema(path):
    """Merge a user schema JSON over the defaults; unknown keys are errors."""
    schema = dict(DEFAULT_SCHEMA)
    if path is None:
        return schema
    with open(path, "r", encoding="utf-8") as f:
        user = json.load(f)
    if not isinstance(user, dict):
        raise ValueError("schema JSON must be an object")
    unknown = sorted(set(user) - set(DEFAULT_SCHEMA))
    if unknown:
        raise ValueError("unknown schema key(s): %s (expected a subset of %s)"
                         % (unknown, sorted(DEFAULT_SCHEMA)))
    schema.update(user)
    return schema


def _num(cell):
    """Parse a numeric cell; return (ok, value_or_None). Blank -> (True, None)."""
    if cell == "":
        return True, None
    try:
        return True, float(cell)
    except ValueError:
        return False, None


def check_catalog(rows, registry, config, header=None, pre_ttfd=False,
                  schema=None, row_min=ROW_MIN, row_max=ROW_MAX):
    """Validate parsed catalog rows.

    rows: list of (lineno, [16 cells]) — lineno is 1-based file line.
    registry: parsed registry JSON dict ({"components": [{"id": ...}, ...]}).
    config: engagement_config.Config (repo names/paths + engagement root
            for evidence-on-disk checks).
    header: the header cell list, or None to skip the header check.
    pre_ttfd: True = the three ttfd columns must all be blank.
    Returns a sorted list of violation strings, each prefixed "[<class>]".
    """
    schema = schema or DEFAULT_SCHEMA
    violations = []

    def add(vclass, lineno, msg):
        where = "line %d" % lineno if lineno else "file"
        violations.append("[%s] %s: %s" % (vclass, where, msg))

    if header is not None and header != COLUMNS:
        add(V_SCHEMA, 1, "header mismatch: expected %s got %s" % (COLUMNS, header))

    component_ids = {c["id"] for c in registry.get("components", [])}
    repo_paths = {r.name: r.path for r in config.repos}
    denylist = {b.strip().lower() for b in schema["buyer_denylist"] or []}

    if not row_min <= len(rows) <= row_max:
        add(V_ROWCOUNT, 0, "%d rows outside the locked %d-%d band"
            % (len(rows), row_min, row_max))

    seen_ids = {}  # product_id -> first lineno

    for lineno, cells in rows:
        if len(cells) != len(COLUMNS):
            add(V_SCHEMA, lineno,
                "expected %d columns, got %d" % (len(COLUMNS), len(cells)))
            continue
        row = dict(zip(COLUMNS, cells))
        pid = row["product_id"]

        for col in COLUMNS:
            if "\t" in row[col] or "\n" in row[col] or "\r" in row[col]:
                add(V_SCHEMA, lineno, "%s contains tab/newline" % col)

        # --- id format + duplicates ---
        tmp_m = TMP_RE.match(pid)
        if not PRD_RE.match(pid) and not tmp_m:
            add(V_SCHEMA, lineno,
                "product_id %r not PRD-<nn> (or TMP-<shard>-<nn>)" % pid)
        elif tmp_m and schema["shards"] is not None \
                and tmp_m.group(1) not in schema["shards"]:
            add(V_SCHEMA, lineno,
                "product_id %r shard %r not in the schema shard list %s"
                % (pid, tmp_m.group(1), sorted(schema["shards"])))
        if pid in seen_ids:
            add(V_DUP, lineno, "duplicate product_id %s (first seen line %d)"
                % (pid, seen_ids[pid]))
        else:
            seen_ids[pid] = lineno

        # --- lengths / non-empty prose ---
        for col, maxlen, required in (("name", 60, True),
                                      ("one_liner", 200, True),
                                      ("buyer", 120, True),
                                      ("evidence_note", 200, False)):
            if required and row[col] == "":
                add(V_SCHEMA, lineno, "%s is empty" % col)
            if len(row[col]) > maxlen:
                add(V_SCHEMA, lineno,
                    "%s is %d chars (max %d)" % (col, len(row[col]), maxlen))

        # --- buyer must be a nameable persona, not a generic segment ---
        if row["buyer"].strip().lower() in denylist:
            add(V_BUYER, lineno,
                "buyer %r is a generic segment, not a nameable persona "
                "(boundary violation)" % row["buyer"])

        # --- enums / token patterns (data-driven) ---
        for col, key in _ENUM_COLS:
            allowed = schema[key]
            if allowed is not None:
                if row[col] not in allowed:
                    add(V_SCHEMA, lineno,
                        "%s %r not in schema enum %s" % (col, row[col],
                                                         sorted(allowed)))
            elif not TOKEN_RE.match(row[col]):
                add(V_SCHEMA, lineno,
                    "%s %r is not a lowercase token (or lock an enum list "
                    "via --schema)" % (col, row[col]))

        # --- component_ids FK (>= 1 entry, each in the registry) ---
        comp_toks = [t.strip() for t in row["component_ids"].split(",")]
        comp_toks = [t for t in comp_toks if t != ""]
        if not comp_toks:
            add(V_SCHEMA, lineno, "component_ids empty (need >= 1 FK)")
        for tok in comp_toks:
            if tok not in component_ids:
                add(V_FK, lineno,
                    "component_ids entry %r not in the component registry"
                    % tok)

        # --- evidence cell (';'-separated; ';' forbidden inside an entry) ---
        evidence = row["evidence"]
        if evidence == "":
            add(V_SCHEMA, lineno,
                "evidence is empty (use <repo>:/registry:/doc: entries)")
        else:
            for entry in evidence.split(";"):
                if entry == "":
                    add(V_ESCAPING, lineno,
                        "empty evidence entry (stray ';' — the ';' escaping "
                        "rule forbids ';' inside an entry)")
                    continue
                parts = entry.split(":")
                prefix = parts[0]
                if prefix == "registry":
                    if len(parts) != 2 or parts[1].strip() == "":
                        add(V_ESCAPING, lineno,
                            "malformed registry-entry %r "
                            "(expected 'registry:<component_id>')" % entry)
                    elif parts[1] not in component_ids:
                        add(V_REGISTRY_REF, lineno,
                            "registry evidence id %r not in the component "
                            "registry" % parts[1])
                elif prefix == "doc":
                    if len(parts) != 2 or parts[1].strip() == "":
                        add(V_ESCAPING, lineno,
                            "malformed doc-entry %r (expected 'doc:<path>')"
                            % entry)
                    elif not (config.root / parts[1]).exists():
                        add(V_EVIDENCE_PATH, lineno,
                            "doc evidence path missing on disk: %s" % parts[1])
                elif prefix in repo_paths:
                    if len(parts) not in (2, 3) or parts[1].strip() == "":
                        add(V_ESCAPING, lineno,
                            "malformed evidence entry %r "
                            "(expected '<repo>:path[:symbol]')" % entry)
                    elif not (repo_paths[prefix] / parts[1]).exists():
                        add(V_EVIDENCE_PATH, lineno,
                            "evidence path missing on disk: %s:%s"
                            % (prefix, parts[1]))
                else:
                    add(V_ESCAPING, lineno,
                        "evidence entry %r has unknown prefix %r (expected a "
                        "repo name from engagement.toml, 'registry' or "
                        "'doc'; likely a ';'-escaping violation)"
                        % (entry, prefix))

        # --- ttfd columns ---
        tt = {c: row[c] for c in ("ttfd_gap_count", "ttfd_wk_p50", "ttfd_wk_p90")}
        if pre_ttfd:
            for col in sorted(tt):
                if tt[col] != "":
                    add(V_TTFD, lineno,
                        "%s must be blank under --pre-ttfd (got %r)"
                        % (col, tt[col]))
        else:
            gc = None
            if not tt["ttfd_gap_count"].isdigit():
                add(V_TTFD, lineno,
                    "ttfd_gap_count %r not an integer >= 0 (run "
                    "product_ttfd.py --fill, or validate with --pre-ttfd)"
                    % tt["ttfd_gap_count"])
            else:
                gc = int(tt["ttfd_gap_count"])
            ok50, p50 = _num(tt["ttfd_wk_p50"])
            ok90, p90 = _num(tt["ttfd_wk_p90"])
            if not ok50 or p50 is None or p50 < 0:
                add(V_TTFD, lineno,
                    "ttfd_wk_p50 %r not a number >= 0" % tt["ttfd_wk_p50"])
                p50 = None
            if not ok90 or p90 is None or p90 < 0:
                add(V_TTFD, lineno,
                    "ttfd_wk_p90 %r not a number >= 0" % tt["ttfd_wk_p90"])
                p90 = None
            if p50 is not None and p90 is not None and p90 < p50:
                add(V_TTFD, lineno,
                    "ttfd_wk_p90 %g < ttfd_wk_p50 %g" % (p90, p50))
            if gc is not None and p90 is not None and (gc == 0) != (p90 == 0):
                add(V_TTFD, lineno,
                    "ttfd_gap_count==0 iff ttfd_wk_p90==0 violated "
                    "(gap_count=%d, p90=%g)" % (gc, p90))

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


def run(catalog_path, registry_path, config_path, schema_path, pre_ttfd,
        row_min, row_max):
    config = load_config(config_path)
    header, rows = load_tsv(catalog_path)
    with open(registry_path, "r", encoding="utf-8") as f:
        registry = json.load(f)
    schema = load_schema(schema_path)
    violations = check_catalog(rows, registry, config, header=header,
                               pre_ttfd=pre_ttfd, schema=schema,
                               row_min=row_min, row_max=row_max)
    if violations:
        print("FAIL: %d violation(s) in %s" % (len(violations), catalog_path))
        for v in violations:
            print("  " + v)
        return 1
    print("OK: %s — %d rows%s" % (catalog_path, len(rows),
                                  " (pre-ttfd mode)" if pre_ttfd else ""))
    return 0


# --------------------------------------------------------------------------
# --self-test (synthetic acme-style fixture, generated in a tempdir)
# --------------------------------------------------------------------------

# product_ids of the deliberately planted violation rows, mapped to the
# violation class(es) each one must trigger. The fixture has 13 data rows,
# so [row-count] is planted at file level (13 < 15); the clean set is a
# separate 15-row file.
PLANTED = {
    "PRD-01_dup": {V_DUP},       # duplicate product_id (second occurrence)
    "PRD-02": {V_SCHEMA},        # bad variant_fit enum
    "PRD-03": {V_FK},            # component_ids entry not in registry
    "PRD-04": {V_ESCAPING},      # unknown-prefix entry from a stray ';'
    "PRD-05": {V_EVIDENCE_PATH}, # repo path missing on disk
    "PRD-06": {V_REGISTRY_REF},  # registry:<id> not in registry
    "PRD-07": {V_TTFD},          # ttfd_wk_p90 < ttfd_wk_p50
    "PRD-08": {V_TTFD},          # gap_count 0 but p90 > 0
    "PRDX-09": {V_SCHEMA},       # bad product_id format
    "PRD-10": {V_BUYER},         # generic-segment buyer
    "PRD-11": {V_EVIDENCE_PATH}, # doc path missing on disk
    "PRD-12": {V_SCHEMA},        # name over 60 chars
}


def _fixture_row(pid, **over):
    cells = {
        "product_id": pid,
        "name": "Product %s" % pid.split("-")[-1],
        "one_liner": "A sellable unit for a nameable buyer.",
        "buyer": "operations lead at a 10-50 seat services firm",
        "vertical": "cross-vertical",
        "platform": "core",
        "variant_fit": "both",
        "monetization_today": "none",
        "standalone": "yes",
        "source": "live-surface",
        "component_ids": "C-01",
        "evidence": "registry:C-01",
        "evidence_note": "",
        "ttfd_gap_count": "2",
        "ttfd_wk_p50": "3.0",
        "ttfd_wk_p90": "6.0",
    }
    cells.update(over)
    return [cells[c] for c in COLUMNS]


def _write_fixture(tmp):
    """Build a synthetic engagement + registry + violation/clean catalogs."""
    (tmp / "acme-app" / "src").mkdir(parents=True)
    (tmp / "acme-app" / "src" / "main.py").write_text("def main():\n    pass\n")
    (tmp / "docs" / "notes").mkdir(parents=True)
    (tmp / "docs" / "notes" / "architecture.md").write_text("# notes\n")
    (tmp / "engagement.toml").write_text(
        'client = "acme"\nseed = 1\n\n[[repos]]\nname = "acme-app"\n'
        'path = "acme-app"\n')
    (tmp / "registry.json").write_text(json.dumps(
        {"components": [{"id": "C-01"}, {"id": "C-02"}, {"id": "C-03"}]},
        indent=1, sort_keys=True))

    violation_rows = [
        _fixture_row("PRD-01"),
        _fixture_row("PRD-01"),  # dup
        _fixture_row("PRD-02", variant_fit="C"),
        _fixture_row("PRD-03", component_ids="C-99"),
        _fixture_row("PRD-04", evidence="registry:C-01;stray note"),
        _fixture_row("PRD-05", evidence="acme-app:src/missing.py"),
        _fixture_row("PRD-06", evidence="registry:C-99"),
        _fixture_row("PRD-07", ttfd_wk_p50="6.0", ttfd_wk_p90="3.0"),
        _fixture_row("PRD-08", ttfd_gap_count="0", ttfd_wk_p50="0.0",
                     ttfd_wk_p90="2.0"),
        _fixture_row("PRDX-09"),
        _fixture_row("PRD-10", buyer="everyone"),
        _fixture_row("PRD-11", evidence="doc:missing/nope.md"),
        _fixture_row("PRD-12", name="X" * 61),
    ]
    clean_rows = []
    for i in range(1, 16):
        ev = ["acme-app:src/main.py:main;registry:C-01",
              "doc:docs/notes/architecture.md",
              "registry:C-02"][i % 3]
        tt = {"ttfd_gap_count": "0", "ttfd_wk_p50": "0.0",
              "ttfd_wk_p90": "0.0"} if i <= 2 else {}
        clean_rows.append(_fixture_row("PRD-%02d" % i, evidence=ev, **tt))

    def write_tsv(path, rows):
        path.write_text("\t".join(COLUMNS) + "\n"
                        + "\n".join("\t".join(r) for r in rows) + "\n")

    write_tsv(tmp / "catalog-violations.tsv", violation_rows)
    write_tsv(tmp / "catalog-clean.tsv", clean_rows)
    return tmp


def self_test():
    tmp = Path(tempfile.mkdtemp(prefix="product_catalog_check_selftest_"))
    try:
        _write_fixture(tmp)
        config = load_config(tmp / "engagement.toml")
        with open(tmp / "registry.json", "r", encoding="utf-8") as f:
            registry = json.load(f)
        header, rows = load_tsv(tmp / "catalog-violations.tsv")
        clean_header, clean_rows = load_tsv(tmp / "catalog-clean.tsv")

        failures = []

        # 1) Violation fixture: every violation class must be caught.
        violations = check_catalog(rows, registry, config, header=header)
        caught = {v.split("]")[0].lstrip("[") for v in violations}
        for vclass in sorted(ALL_CLASSES):
            if vclass not in caught:
                failures.append("planted %r violation NOT caught" % vclass)

        # 2) Per-row: each planted row triggers its expected class.
        for pid, classes in sorted(PLANTED.items()):
            probe = pid.replace("_dup", "")
            row_lines = [ln for ln, cells in rows if cells and cells[0] == probe]
            for vclass in sorted(classes):
                hits = [v for v in violations
                        if v.startswith("[%s]" % vclass)
                        and any(("line %d" % ln) in v for ln in row_lines)]
                if not hits:
                    failures.append("row %s: expected [%s] violation, none "
                                    "found" % (probe, vclass))
        if not any(v.startswith("[%s]" % V_ROWCOUNT) for v in violations):
            failures.append("file-level row-count violation (13 rows) not "
                            "caught")

        # 3) The row band is CLI-tunable: with --min 10 the 13-row fixture
        #    must not trip [row-count].
        banded = check_catalog(rows, registry, config, header=header,
                               row_min=10, row_max=30)
        if any(v.startswith("[%s]" % V_ROWCOUNT) for v in banded):
            failures.append("row-count still flagged with --min 10")

        # 4) Clean 15-row set must pass in normal (post-ttfd) mode.
        clean_violations = check_catalog(clean_rows, registry, config,
                                         header=clean_header)
        if clean_violations:
            failures.append("clean row set did NOT pass: %s"
                            % "; ".join(clean_violations))

        # 5) --pre-ttfd: filled ttfd columns must be flagged...
        pre = check_catalog(clean_rows, registry, config, header=clean_header,
                            pre_ttfd=True)
        if not any(v.startswith("[%s]" % V_TTFD) for v in pre):
            failures.append("--pre-ttfd did not flag filled ttfd columns")

        # 6) ...and blanked ttfd columns pass under --pre-ttfd but fail
        #    (as [ttfd]) in normal mode.
        blanked = [(ln, cells[:13] + ["", "", ""]) for ln, cells in clean_rows]
        if check_catalog(blanked, registry, config, header=clean_header,
                         pre_ttfd=True):
            failures.append("blanked ttfd columns did not pass under "
                            "--pre-ttfd")
        blank_violations = check_catalog(blanked, registry, config,
                                         header=clean_header)
        if not any(v.startswith("[%s]" % V_TTFD) for v in blank_violations):
            failures.append("blank ttfd columns not flagged in normal mode")

        # 7) Schema-locked enums: a locked verticals list rejects the clean
        #    rows' "cross-vertical" value through the same code path.
        locked = dict(DEFAULT_SCHEMA, verticals=["locked-v"])
        lv = check_catalog(clean_rows, registry, config, header=clean_header,
                           schema=locked)
        if not any(v.startswith("[%s]" % V_SCHEMA) and "vertical" in v
                   for v in lv):
            failures.append("schema-locked verticals enum not enforced")

        print("self-test: %d fixture rows, %d violations on violation "
              "fixture, %d clean rows" % (len(rows), len(violations),
                                          len(clean_rows)))
        if failures:
            print("SELF-TEST FAIL: %d assertion(s)" % len(failures))
            for msg in failures:
                print("  " + msg)
            return 1
        print("SELF-TEST OK: all %d violation classes caught; clean rows "
              "pass in both modes; row band + schema enums are data-driven"
              % len(ALL_CLASSES))
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Stage-4 product-catalog validator (see module docstring)")
    ap.add_argument("catalog", nargs="?", help="product catalog TSV")
    ap.add_argument("--registry", help="component registry JSON")
    ap.add_argument("--config", default=None,
                    help="engagement.toml (default: nearest one walking up)")
    ap.add_argument("--schema", default=None,
                    help="enum-override schema JSON")
    ap.add_argument("--pre-ttfd", action="store_true", dest="pre_ttfd",
                    help="require the three ttfd columns blank")
    ap.add_argument("--min", type=int, default=ROW_MIN, dest="row_min")
    ap.add_argument("--max", type=int, default=ROW_MAX, dest="row_max")
    ap.add_argument("--self-test", action="store_true", dest="self_test")
    args = ap.parse_args(argv)

    if args.self_test:
        return self_test()
    if not args.catalog or not args.registry:
        ap.print_usage(sys.stderr)
        print("product_catalog_check: need <catalog.tsv> and --registry "
              "(or --self-test)", file=sys.stderr)
        return 2
    try:
        return run(args.catalog, args.registry, args.config, args.schema,
                   args.pre_ttfd, args.row_min, args.row_max)
    except (OSError, ValueError, ConfigError) as exc:
        print("product_catalog_check: input-contract violation: %s" % exc,
              file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
