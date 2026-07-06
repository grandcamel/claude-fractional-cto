#!/usr/bin/env python3
"""product_ttfd.py — deterministic time-to-first-dollar (TTFD) for a
stage-4 product catalog.

Part of the product-rank skill (claude-fractional-cto plugin).

Usage:
    python3 product_ttfd.py <catalog.tsv> <gap-register.tsv> --fill
        [--streams 2] [--fallback-band 2.0,4.0]
    python3 product_ttfd.py <catalog.tsv> <gap-register.tsv> --check ...
    python3 product_ttfd.py <catalog.tsv> <gap-register.tsv> --explain PRD-nn ...
    python3 product_ttfd.py --self-test

Contract: TTFD for a product = the scheduled makespan of the dependency
closure of its open gaps in the gap register. NO new estimation:

  1. Seed set: for each component_id of the product, the register row
     GAP-<component_id> if its status is partial|absent (calibrated
     efforts). A product's OWN components whose row is descoped also enter
     the seed set (selling the product means building them) at the
     --fallback-band effort band, flagged `fallback_effort` in --explain.
  2. Closure: transitively add deps whose status is partial|absent. Deps
     that are met are satisfied; descoped deps are satisfied UNLESS that
     component is in the product's own component_ids (rule 1).
  3. Schedule the closure DAG with schedule()/toposort_check() IMPORTED by
     path from the spec-gap-invest skill's investment_model.py (never
     copy-pasted): --streams parallel streams (default 2), rate 1.0
     effort-week per stream-week, priority (phase_hint order,
     -commercial_weight, gap_id). ttfd_wk_p50 = makespan with all efforts
     at p50; ttfd_wk_p90 = makespan with all efforts at p90 (conservative
     deterministic bound, NOT a simulated quantile). Round to 1 decimal.
  4. Empty closure => 0 / 0.0 / 0.0 (sellable today).

Open rows with blank calibrated efforts also fall back to --fallback-band
and are flagged (generalization: the fallback band is an explicit CLI
input, not an engine constant, so the tool has no per-engagement bands
baked in).

Modes: --fill rewrites the three ttfd columns in place; --check recomputes
and exits non-zero on any mismatch with the catalog's current values;
--explain <PRD-nn> prints the closure, per-task efforts (fallback-flagged),
and schedule for hand-verification.

Stdlib only. Deterministic (no RNG, no timestamps).
"""

import argparse
import importlib.util
import shutil
import sys
import tempfile
from pathlib import Path

# Cross-skill import contract: schedule()/toposort_check() live in the
# spec-gap-invest skill and are loaded by path, never copy-pasted.
_im = Path(__file__).resolve().parents[2] / "spec-gap-invest" / "scripts" / "investment_model.py"

_ENGINE = None

TTFD_COLUMNS = ("ttfd_gap_count", "ttfd_wk_p50", "ttfd_wk_p90")
OPEN_STATUSES = ("partial", "absent")
PHASE_HINT_ORDER = {"p1": 1, "p2": 2, "p3": 3}
DEFAULT_STREAMS = 2
DEFAULT_FALLBACK_BAND = (2.0, 4.0)
CAP_WEEKS = 260  # scheduling cap; a censored closure is a contract violation


def load_engine():
    """Load schedule()/toposort_check() from the spec-gap-invest skill."""
    global _ENGINE
    if _ENGINE is None:
        if not _im.is_file():
            raise RuntimeError(
                "investment_model.py not found at %s — install/complete the "
                "spec-gap-invest skill (product_ttfd imports its schedule() "
                "and toposort_check() by path; they are never copy-pasted)"
                % _im)
        spec = importlib.util.spec_from_file_location("investment_model", _im)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        for fn in ("schedule", "toposort_check"):
            if not hasattr(mod, fn):
                raise RuntimeError(
                    "%s does not expose %s() — install/complete the "
                    "spec-gap-invest skill at a version that ships it"
                    % (_im, fn))
        _ENGINE = mod
    return _ENGINE


# --------------------------------------------------------------------------- io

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


def load_register(path):
    """gap-register.tsv -> {gap_id: row-dict}."""
    header, rows = load_tsv(path)
    if "gap_id" not in header:
        raise ValueError("gap register %s has no gap_id column" % path)
    reg = {}
    for lineno, cells in rows:
        if len(cells) != len(header):
            raise ValueError("%s line %d: expected %d cells, got %d"
                             % (path, lineno, len(header), len(cells)))
        row = dict(zip(header, cells))
        reg[row["gap_id"]] = row
    if not reg:
        raise ValueError("gap register %s is empty" % path)
    return reg


def load_catalog(path):
    """catalog.tsv -> (header, rows); rows keep raw cells for in-place rewrite."""
    header, rows = load_tsv(path)
    for col in ("product_id", "component_ids") + TTFD_COLUMNS:
        if col not in header:
            raise ValueError("catalog %s missing column %r" % (path, col))
    return header, rows


# --------------------------------------------------------------------------- closure

def _task(gap_id, row, fallback, band):
    """Closure task record from a register row.

    fallback=True forces the --fallback-band effort (descoped own
    components — rule 1). Open rows missing calibrated efforts fall back to
    the same band and are flagged too.
    """
    if fallback:
        p50, p90 = band
    else:
        raw50 = row.get("effort_wk_p50", "").strip()
        raw90 = row.get("effort_wk_p90", "").strip()
        if raw50:
            p50, p90 = float(raw50), float(raw90 or raw50)
        else:
            p50, p90 = band
            fallback = True
    return {
        "id": gap_id,
        "status": row.get("status", ""),
        "raw_deps": [d.strip() for d in row.get("deps", "").split(",")
                     if d.strip()],
        "p50": p50,
        "p90": p90,
        "fallback_effort": fallback,
        "priority": (PHASE_HINT_ORDER.get(row.get("phase_hint", "").strip(), 9),
                     -int(row.get("commercial_weight") or 0),
                     gap_id),
    }


def build_closure(component_ids, register, band):
    """Dependency closure of a product's open gaps -> {gap_id: task}."""
    own_gaps = {"GAP-" + c for c in component_ids}
    closure = {}
    queue = []
    for gid in sorted(own_gaps):
        row = register.get(gid)
        if row is None:
            raise ValueError("component %s has no register row %s"
                             % (gid[len("GAP-"):], gid))
        status = row.get("status", "")
        if status in OPEN_STATUSES:
            closure[gid] = _task(gid, row, False, band)
            queue.append(gid)
        elif status == "descoped":
            # Rule 1: selling the product means building it — fallback band.
            closure[gid] = _task(gid, row, True, band)
            queue.append(gid)
        # met -> satisfied, not scheduled.
    while queue:
        gid = queue.pop(0)
        for dep in closure[gid]["raw_deps"]:
            if dep in closure:
                continue
            row = register.get(dep)
            if row is None:
                continue  # unknown dep: the register validator's problem
            if row.get("status", "") in OPEN_STATUSES:
                closure[dep] = _task(dep, row, False, band)
                queue.append(dep)
            # met, or descoped outside the product's own components:
            # satisfied (own descoped components were already seeded).
    return closure


def makespan(closure, key, streams):
    """Deterministic makespan (weeks) with every effort at `key` (p50|p90)."""
    if not closure:
        return 0.0, {}
    eng = load_engine()
    tasks = [{"id": gid,
              "deps": {d for d in t["raw_deps"] if d in closure},
              "priority": t["priority"]}
             for gid, t in sorted(closure.items())]
    eng.toposort_check(tasks)
    efforts = {gid: closure[gid][key] for gid in closure}
    completed, ms = eng.schedule(tasks, efforts, lambda w: 1.0, 0,
                                 streams=streams, cap=CAP_WEEKS)
    if ms is None:
        raise ValueError("closure censored at cap=%d weeks — closure too "
                         "large for a deterministic TTFD bound" % CAP_WEEKS)
    return ms, completed


def compute_ttfd(component_ids, register, band, streams):
    """(gap_count, ttfd_wk_p50, ttfd_wk_p90, closure) per the TTFD contract."""
    closure = build_closure(component_ids, register, band)
    ms50, _ = makespan(closure, "p50", streams)
    ms90, _ = makespan(closure, "p90", streams)
    return len(closure), round(ms50, 1), round(ms90, 1), closure


# --------------------------------------------------------------------------- modes

def catalog_products(header, rows):
    """Yield (lineno, cells, product_id, component_ids)."""
    idx = {c: header.index(c) for c in header}
    for lineno, cells in rows:
        if len(cells) != len(header):
            raise ValueError("catalog line %d: expected %d cells, got %d"
                             % (lineno, len(header), len(cells)))
        comp_ids = [t.strip() for t in cells[idx["component_ids"]].split(",")
                    if t.strip()]
        yield lineno, cells, cells[idx["product_id"]], comp_ids


def filled_catalog_text(header, rows, register, band, streams):
    """Catalog text with the three ttfd columns recomputed on every row."""
    idx = {c: header.index(c) for c in header}
    out = ["\t".join(header)]
    for _, cells, _, comp_ids in catalog_products(header, rows):
        count, p50, p90, _ = compute_ttfd(comp_ids, register, band, streams)
        cells = list(cells)
        cells[idx["ttfd_gap_count"]] = "%d" % count
        cells[idx["ttfd_wk_p50"]] = "%.1f" % p50
        cells[idx["ttfd_wk_p90"]] = "%.1f" % p90
        out.append("\t".join(cells))
    return "\n".join(out) + "\n"


def mode_fill(catalog_path, register_path, band, streams):
    register = load_register(register_path)
    header, rows = load_catalog(catalog_path)
    text = filled_catalog_text(header, rows, register, band, streams)
    with open(catalog_path, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    print("filled ttfd columns for %d rows in %s" % (len(rows), catalog_path))
    return 0


def check_mismatches(header, rows, register, band, streams):
    """List of mismatch strings between catalog ttfd cells and recomputation."""
    idx = {c: header.index(c) for c in header}
    mismatches = []
    for lineno, cells, pid, comp_ids in catalog_products(header, rows):
        count, p50, p90, _ = compute_ttfd(comp_ids, register, band, streams)
        expected = {"ttfd_gap_count": "%d" % count,
                    "ttfd_wk_p50": "%.1f" % p50,
                    "ttfd_wk_p90": "%.1f" % p90}
        for col in TTFD_COLUMNS:
            have = cells[idx[col]].strip()
            want = expected[col]
            try:
                same = have != "" and float(have) == float(want)
            except ValueError:
                same = False
            if not same:
                mismatches.append("line %d %s: %s is %r, recomputed %s"
                                  % (lineno, pid, col, have, want))
    return mismatches


def mode_check(catalog_path, register_path, band, streams):
    register = load_register(register_path)
    header, rows = load_catalog(catalog_path)
    mismatches = check_mismatches(header, rows, register, band, streams)
    if mismatches:
        print("FAIL: %d ttfd mismatch(es) in %s (run --fill)"
              % (len(mismatches), catalog_path))
        for m in mismatches:
            print("  " + m)
        return 1
    print("OK: %s — ttfd columns match recomputation for %d rows"
          % (catalog_path, len(rows)))
    return 0


def explain_text(pid, comp_ids, register, band, streams):
    count, p50, p90, closure = compute_ttfd(comp_ids, register, band, streams)
    lines = []
    lines.append("product %s — components: %s" % (pid, ",".join(comp_ids)))
    lines.append("closure: %d task(s); ttfd_wk_p50=%.1f ttfd_wk_p90=%.1f"
                 % (count, p50, p90))
    if not closure:
        lines.append("  (empty closure — sellable today: 0 / 0.0 / 0.0)")
        return "\n".join(lines) + "\n"
    _, done50 = makespan(closure, "p50", streams)
    _, done90 = makespan(closure, "p90", streams)
    lines.append("  %-24s %-8s %6s %6s  %-16s %-22s %s"
                 % ("gap_id", "status", "p50", "p90", "priority",
                    "done@p50 / done@p90", "deps-in-closure"))
    for gid in sorted(closure):
        t = closure[gid]
        deps = ",".join(sorted(d for d in t["raw_deps"] if d in closure)) or "-"
        flag = "  [fallback_effort]" if t["fallback_effort"] else ""
        prio = "(%d,%d)" % (t["priority"][0], t["priority"][1])
        lines.append("  %-24s %-8s %6.1f %6.1f  %-16s %8.1f / %8.1f  %s%s"
                     % (gid, t["status"], t["p50"], t["p90"], prio,
                        done50[gid], done90[gid], deps, flag))
    lines.append("schedule: %d streams, rate 1.0 effort-wk per stream-wk, "
                 "priority (phase_hint, -commercial_weight, gap_id); "
                 "fallback band (%.1f, %.1f) wk"
                 % (streams, band[0], band[1]))
    return "\n".join(lines) + "\n"


def mode_explain(catalog_path, register_path, pid, band, streams):
    register = load_register(register_path)
    header, rows = load_catalog(catalog_path)
    for _, _, row_pid, comp_ids in catalog_products(header, rows):
        if row_pid == pid:
            sys.stdout.write(explain_text(pid, comp_ids, register, band,
                                          streams))
            return 0
    print("product %r not found in %s" % (pid, catalog_path), file=sys.stderr)
    return 2


# --------------------------------------------------------------------------- self-test

# Synthetic fixture (written to a tempdir at self-test time). Hand-computed
# expectations with 2 streams, rate 1.0, default fallback band (2.0, 4.0):
#
# PRD-01 comps C-01,C-02,C-03: A=GAP-C-01 (absent 2/4), B=GAP-C-02 (absent
#   3/6, dep A), C=GAP-C-03 (partial 1/2). p50: wk0 A+C run, C done @1.0;
#   A done @2.0; B ready wk2, 3wk -> done @5.0. p90: C done @2.0, A done
#   @4.0, B starts wk4 for 6wk -> 10.0.
# PRD-02 comp C-04 (met): empty closure -> 0/0.0/0.0 (sellable today).
# PRD-03 comps C-05,C-06: E=GAP-C-05 descoped OWN -> fallback (2.0,4.0);
#   F=GAP-C-06 (absent 4/8, deps met C-04 + E). p50: E done @2.0, F starts
#   wk2 -> 6.0. p90: E done @4.0, F starts wk4 for 8wk -> 12.0.
# PRD-04 comp C-07: G (absent 2/2, dep descoped GAP-C-05 NOT own ->
#   satisfied). Closure {G}: 2.0 / 2.0.
# PRD-05 comp C-08: H (partial, blank efforts -> fallback band 2.0/4.0).
#   2.0 / 4.0.
EXPECTED = {
    "PRD-01": (3, 5.0, 10.0),
    "PRD-02": (0, 0.0, 0.0),
    "PRD-03": (2, 6.0, 12.0),
    "PRD-04": (1, 2.0, 2.0),
    "PRD-05": (1, 2.0, 4.0),
}
EXPECTED_FALLBACKS = {
    "PRD-03": {"GAP-C-05"},   # descoped own component
    "PRD-05": {"GAP-C-08"},   # blank-effort partial row
}

_REG_HEADER = ["gap_id", "status", "deps", "effort_wk_p50", "effort_wk_p90",
               "phase_hint", "commercial_weight"]
_REG_ROWS = [
    ["GAP-C-01", "absent", "", "2", "4", "p1", "3"],
    ["GAP-C-02", "absent", "GAP-C-01", "3", "6", "p1", "2"],
    ["GAP-C-03", "partial", "", "1", "2", "p1", "1"],
    ["GAP-C-04", "met", "", "", "", "", ""],
    ["GAP-C-05", "descoped", "", "", "", "", ""],
    ["GAP-C-06", "absent", "GAP-C-04,GAP-C-05", "4", "8", "p1", "1"],
    ["GAP-C-07", "absent", "GAP-C-05", "2", "2", "p1", "1"],
    ["GAP-C-08", "partial", "", "", "", "p1", "1"],
]
_CAT_HEADER = ["product_id", "component_ids", "ttfd_gap_count",
               "ttfd_wk_p50", "ttfd_wk_p90"]
_CAT_ROWS = [
    ["PRD-01", "C-01,C-02,C-03", "3", "5.0", "10.0"],
    ["PRD-02", "C-04", "0", "0.0", "0.0"],
    ["PRD-03", "C-05,C-06", "2", "6.0", "12.0"],
    ["PRD-04", "C-07", "1", "2.0", "2.0"],
    ["PRD-05", "C-08", "1", "2.0", "4.0"],
]


def _write_ttfd_fixture(tmp):
    def write_tsv(path, header, rows):
        path.write_text("\t".join(header) + "\n"
                        + "\n".join("\t".join(r) for r in rows) + "\n")
    write_tsv(tmp / "gap-register.tsv", _REG_HEADER, _REG_ROWS)
    write_tsv(tmp / "catalog.tsv", _CAT_HEADER, _CAT_ROWS)
    return tmp / "catalog.tsv", tmp / "gap-register.tsv"


def self_test():
    try:
        load_engine()
    except RuntimeError as exc:
        print("product_ttfd: %s" % exc, file=sys.stderr)
        return 2
    tmp = Path(tempfile.mkdtemp(prefix="product_ttfd_selftest_"))
    try:
        catalog_path, register_path = _write_ttfd_fixture(tmp)
        band, streams = DEFAULT_FALLBACK_BAND, DEFAULT_STREAMS
        register = load_register(register_path)
        header, rows = load_catalog(catalog_path)
        failures = []

        seen = {}
        for _, _, pid, comp_ids in catalog_products(header, rows):
            seen[pid] = compute_ttfd(comp_ids, register, band, streams)

        # 1) Hand-computed closures/makespans (docstring traces above).
        for pid, want in sorted(EXPECTED.items()):
            if pid not in seen:
                failures.append("product %s missing from fixture catalog" % pid)
                continue
            count, p50, p90, closure = seen[pid]
            if (count, p50, p90) != want:
                failures.append("%s: computed (%d, %.1f, %.1f) != expected %s"
                                % (pid, count, p50, p90, (want,)))
            fallbacks = {g for g, t in closure.items() if t["fallback_effort"]}
            if fallbacks != EXPECTED_FALLBACKS.get(pid, set()):
                failures.append("%s: fallback_effort flags %s != expected %s"
                                % (pid, sorted(fallbacks),
                                   sorted(EXPECTED_FALLBACKS.get(pid, set()))))

        # 2) --check semantics: the fixture catalog is pre-filled with the
        #    hand-computed values, so recomputation finds zero mismatches.
        mismatches = check_mismatches(header, rows, register, band, streams)
        if mismatches:
            failures.append("check on pre-filled fixture found mismatches: %s"
                            % "; ".join(mismatches))

        # 3) --fill round-trip: filling must be byte-identical to the fixture.
        with open(catalog_path, "r", encoding="utf-8", newline="") as f:
            on_disk = f.read()
        if filled_catalog_text(header, rows, register, band, streams) != on_disk:
            failures.append("--fill output not byte-identical to the fixture")

        # 4) --explain must flag the descoped own-component fallback.
        comp_ids = next(c for _, _, pid, c in catalog_products(header, rows)
                        if pid == "PRD-03")
        etext = explain_text("PRD-03", comp_ids, register, band, streams)
        if "[fallback_effort]" not in etext or "GAP-C-05" not in etext:
            failures.append("--explain PRD-03 does not flag fallback_effort "
                            "on GAP-C-05")

        # 5) The fallback band is a CLI input: band (1.0, 2.0) moves PRD-05
        #    to 1.0/2.0 and PRD-03 to 5.0/10.0 (E done @1.0, F wk1..4 ->
        #    5.0; p90 E @2.0, F wk2..9 -> 10.0).
        c5 = compute_ttfd(["C-08"], register, (1.0, 2.0), streams)[:3]
        c3 = compute_ttfd(["C-05", "C-06"], register, (1.0, 2.0), streams)[:3]
        if c5 != (1, 1.0, 2.0):
            failures.append("custom band PRD-05: got %s expected (1, 1.0, 2.0)"
                            % (c5,))
        if c3 != (2, 5.0, 10.0):
            failures.append("custom band PRD-03: got %s expected (2, 5.0, 10.0)"
                            % (c3,))

        print("self-test: %d products, register of %d rows"
              % (len(seen), len(register)))
        if failures:
            print("SELF-TEST FAIL: %d assertion(s)" % len(failures))
            for msg in failures:
                print("  " + msg)
            return 1
        print("SELF-TEST OK: %d hand-computed makespans match; "
              "check/fill/explain consistent; fallback band CLI-driven"
              % len(EXPECTED))
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# --------------------------------------------------------------------------- cli

def parse_band(spec):
    parts = [p.strip() for p in spec.split(",")]
    if len(parts) != 2:
        raise ValueError("--fallback-band must be 'p50,p90' (got %r)" % spec)
    p50, p90 = float(parts[0]), float(parts[1])
    if p50 < 0 or p90 < p50:
        raise ValueError("--fallback-band needs 0 <= p50 <= p90 (got %r)"
                         % spec)
    return p50, p90


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Deterministic TTFD tool (see module docstring)")
    ap.add_argument("catalog", nargs="?")
    ap.add_argument("register", nargs="?")
    ap.add_argument("--fill", action="store_true")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--explain", metavar="PRD-nn", default=None)
    ap.add_argument("--streams", type=int, default=DEFAULT_STREAMS)
    ap.add_argument("--fallback-band", default="%.1f,%.1f"
                    % DEFAULT_FALLBACK_BAND, dest="fallback_band",
                    help="p50,p90 effort weeks for descoped own components "
                         "and blank-effort open rows (default 2.0,4.0)")
    ap.add_argument("--config", default=None,
                    help="accepted for pipeline uniformity; no config keys "
                         "are read by this tool")
    ap.add_argument("--self-test", action="store_true", dest="self_test")
    args = ap.parse_args(argv)

    if args.self_test:
        return self_test()
    modes = sum([args.fill, args.check, args.explain is not None])
    if not args.catalog or not args.register or modes != 1:
        ap.print_usage(sys.stderr)
        print("product_ttfd: need <catalog.tsv> <gap-register.tsv> and "
              "exactly one of --fill/--check/--explain (or --self-test)",
              file=sys.stderr)
        return 2
    try:
        band = parse_band(args.fallback_band)
        if args.streams < 1:
            raise ValueError("--streams must be >= 1")
        if args.fill:
            return mode_fill(args.catalog, args.register, band, args.streams)
        if args.check:
            return mode_check(args.catalog, args.register, band, args.streams)
        return mode_explain(args.catalog, args.register, args.explain, band,
                            args.streams)
    except (OSError, ValueError, RuntimeError) as exc:
        print("product_ttfd: input-contract violation: %s" % exc,
              file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
