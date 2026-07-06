#!/usr/bin/env python3
"""product_rank.py — stage-5 competitive-ranking engine + validator.

Part of the product-rank skill (claude-fractional-cto plugin).

Usage:
    python3 product_rank.py <catalog.tsv> <scores_dir> <competitive_dir>
        --anchor <PRD-nn> [--override-factor 1.10]
        [--weights revenue=.25,ttfd=.25,density=.15,moat=.15,founder=.10,synergy=.10]
        [--weights <weights.json>] [--rubrics <rubrics.json>]
        [--out <matrix.tsv>] [--summary <summary.json>] [--self-check]
    python3 product_rank.py --self-test

Contract:
  - Validates the four scores TSVs (scores_dir/{revenue,moat,founder,
    synergy}.tsv: every catalog product exactly once, score integer 1-5,
    rubric_anchor a VERBATIM anchor from that dimension's rubric,
    evidence_refs non-empty) and every scan manifest
    (competitive_dir/<PRD-nn>.md fenced `scan-manifest` block: parseable
    JSON, enums valid, caps respected — <=10 named_competitors, <=5
    top_profiles) BEFORE writing anything. Outputs are only written when
    the inputs are violation-free.
  - Computes the tool-banded dimensions here — s_ttfd from the catalog's
    ttfd_wk_p50, s_density from named-competitor count x incumbency band —
    they are NEVER LLM-scored.
  - Composite = integer-milli weighted sum (weights config-locked defaults,
    CLI-overridable; must be exact to 3 decimals and sum to 1.000). Rank
    ties break composite desc then product_id asc.
  - Anchor-override rule: a challenger displaces the incumbent-anchor
    product ONLY if composite >= K x anchor composite AND its s_ttfd >=
    the anchor's s_ttfd (K = --override-factor, default 1.10; integer-milli
    arithmetic, no float comparisons).
  - Writes ranking-matrix.tsv + ranking-summary.json (defaults next to the
    catalog). Existing approved_rank values in the out-file are carried
    over, never clobbered.
  - --self-check re-loads the inputs cold after writing and verifies the
    re-rendered outputs are byte-identical (double-run determinism).

Stdlib only. Deterministic (no RNG, no timestamps, integer-milli composite
arithmetic, sorted output): two runs on the same inputs are byte-identical.
"""

import argparse
import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

CATALOG_COLUMNS = [
    "product_id", "name", "one_liner", "buyer", "vertical", "platform",
    "variant_fit", "monetization_today", "standalone", "source",
    "component_ids", "evidence", "evidence_note",
    "ttfd_gap_count", "ttfd_wk_p50", "ttfd_wk_p90",
]

SCORE_COLUMNS = ["product_id", "score", "rubric_anchor", "rationale",
                 "evidence_refs"]

SCORED_DIMS = ("revenue", "moat", "founder", "synergy")
ALL_DIMS = ("revenue", "ttfd", "density", "moat", "founder", "synergy")

# Config-locked default composite weights (CLI-overridable; integer millis).
DEFAULT_WEIGHTS_MILLI = {"revenue": 250, "ttfd": 250, "density": 150,
                         "moat": 150, "founder": 100, "synergy": 100}
DEFAULT_OVERRIDE_FACTOR = "1.10"

MATRIX_COLUMNS = [
    "product_id", "name", "s_revenue", "s_ttfd", "s_density", "s_moat",
    "s_founder", "s_synergy", "composite", "rank", "anchor_flag",
    "named_competitors", "incumbency_band", "ttfd_wk_p50", "approved_rank",
]

INCUMBENCY_BANDS = ("none", "seed-indie", "funded-gt5m", "growth-gt50m",
                    "big-platform")
PRICING_SOURCES = ("vendor-page", "secondary-dated", "not-public")

PRD_RE = re.compile(r"^PRD-\d{2}$")
MANIFEST_RE = re.compile(r"```scan-manifest[ \t]*\n(.*?)\n```", re.S)

# Default rubric anchors (generic; override per engagement with --rubrics
# JSON — every score row must cite its anchor VERBATIM).
DEFAULT_RUBRICS = {
    "revenue": {
        5: "live pricing + demand analog; strongest yr-1 revenue path",
        4: "priced comparables in an active category",
        3: "monetizable with new pricing; comparables exist",
        2: "unclear willingness-to-pay; weak comparables",
        1: "no credible buyer budget identified",
    },
    "moat": {
        5: "proprietary data/graph + switching costs; not replicable <1yr",
        4: "workflow lock-in or unique dataset; replicable with effort",
        3: "vertical specificity, no structural barrier",
        2: "thin wrapper over commodity capability",
        1: "commodity; incumbents ship it as a feature",
    },
    "founder": {
        5: "self-serve; no regulated data; no human-in-loop ops",
        4: "light-touch onboarding; minimal compliance surface",
        3: "manageable ops/compliance with guardrails",
        2: "heavy compliance or ops-intensive sales motion",
        1: "requires team/certifications the founder lacks",
    },
    "synergy": {
        5: "feeds/is fed by the portfolio anchor (shared data + buyer)",
        4: "shared buyer or shared components with >=2 other candidates",
        3: "shared infrastructure only",
        2: "neutral",
        1: "distracts: different buyer, stack, and vertical",
    },
}

# Violation class tags (stable strings; the self-test asserts on them).
V_SCHEMA = "schema"
V_COVERAGE = "coverage"
V_MISSING = "missing-product"
V_MANIFEST = "manifest"
V_ANCHOR = "unanchored"
V_EVIDENCE = "evidence-refs"


# --------------------------------------------------------------------------
# Banding tables (tool-computed dimensions; NEVER LLM-scored)
# --------------------------------------------------------------------------

_DENSITY_TABLE = [  # rows: n<3, 3-5, >=6 ; cols per _BAND_COL
    [5, 4, 3, 2],
    [4, 3, 3, 2],
    [3, 2, 2, 1],
]
_BAND_COL = {"none": 0, "seed-indie": 0, "funded-gt5m": 1,
             "growth-gt50m": 2, "big-platform": 3}


def band_density(n_competitors, incumbency_band):
    row = 0 if n_competitors < 3 else (1 if n_competitors <= 5 else 2)
    return _DENSITY_TABLE[row][_BAND_COL[incumbency_band]]


def band_ttfd(ttfd_wk_p50):
    if ttfd_wk_p50 <= 2:
        return 5
    if ttfd_wk_p50 <= 6:
        return 4
    if ttfd_wk_p50 <= 12:
        return 3
    if ttfd_wk_p50 <= 26:
        return 2
    return 1


# --------------------------------------------------------------------------
# Weights / override factor / rubrics (integer-milli discipline)
# --------------------------------------------------------------------------

def _to_milli(key, value):
    """Exact-to-3-decimals fraction -> integer millis, or ValueError."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        raise ValueError("%s has non-numeric value %r" % (key, value))
    if v < 0:
        raise ValueError("%s is negative" % key)
    milli = round(v * 1000)
    if abs(v * 1000 - milli) > 1e-6:
        raise ValueError("%s=%r is not representable in integer millis "
                         "(use at most 3 decimals)" % (key, value))
    return milli


def parse_weights(spec):
    """'revenue=.25,ttfd=.25,...' or a JSON file ({dim: weight}) -> integer
    millis per dimension; all six keys required; millis must sum to 1000."""
    if os.path.isfile(spec):
        with open(spec, "r", encoding="utf-8") as f:
            raw = json.load(f)
        if not isinstance(raw, dict):
            raise ValueError("weights JSON must be an object {dim: weight}")
        items = sorted(raw.items())
    else:
        items = []
        for part in spec.split(","):
            if "=" not in part:
                raise ValueError("weight %r is not key=value (and not a "
                                 "weights JSON file path)" % part)
            key, _, val = part.partition("=")
            items.append((key.strip(), val))
    weights = {}
    for key, val in items:
        if key not in ALL_DIMS:
            raise ValueError("unknown weight key %r (expected %s)"
                             % (key, "/".join(ALL_DIMS)))
        if key in weights:
            raise ValueError("duplicate weight key %r" % key)
        weights[key] = _to_milli("weight %s" % key, val)
    missing = [d for d in ALL_DIMS if d not in weights]
    if missing:
        raise ValueError("missing weight key(s): %s" % ", ".join(missing))
    total = sum(weights.values())
    if total != 1000:
        raise ValueError("weights sum to %s, must sum to exactly 1.000"
                         % _fmt_milli(total))
    return weights


def parse_override_factor(spec):
    milli = _to_milli("--override-factor", spec)
    if milli <= 0:
        raise ValueError("--override-factor must be > 0")
    return milli


def _fmt_milli(milli):
    return "%d.%03d" % divmod(milli, 1000)


def load_rubrics(path):
    """Merge a rubrics JSON ({dim: {"1".."5": anchor}}) over the defaults."""
    rubrics = {d: dict(a) for d, a in DEFAULT_RUBRICS.items()}
    if path is None:
        return rubrics
    with open(path, "r", encoding="utf-8") as f:
        user = json.load(f)
    if not isinstance(user, dict):
        raise ValueError("rubrics JSON must be an object {dim: {score: anchor}}")
    for dim, anchors in sorted(user.items()):
        if dim not in SCORED_DIMS:
            raise ValueError("rubrics dim %r unknown (expected %s)"
                             % (dim, "/".join(SCORED_DIMS)))
        if not isinstance(anchors, dict) \
                or sorted(anchors) != ["1", "2", "3", "4", "5"]:
            raise ValueError("rubrics[%s] must map exactly the keys 1-5 to "
                             "anchor strings" % dim)
        for k, v in anchors.items():
            if not isinstance(v, str) or not v.strip() or len(v) > 80:
                raise ValueError("rubrics[%s][%s] must be a non-empty "
                                 "string <= 80 chars" % (dim, k))
        rubrics[dim] = {int(k): v for k, v in anchors.items()}
    return rubrics


# --------------------------------------------------------------------------
# Parsing + validation
# --------------------------------------------------------------------------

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


def check_catalog(header, rows, add):
    """Validate the catalog slice product_rank needs; returns an ordered
    {product_id: {name, ttfd_wk_p50 (float), ttfd_wk_p50_raw}} map."""
    if header != CATALOG_COLUMNS:
        add(V_SCHEMA, "catalog", 1,
            "header mismatch: expected %s got %s" % (CATALOG_COLUMNS, header))
    products = {}
    order = []
    for lineno, cells in rows:
        if len(cells) != len(CATALOG_COLUMNS):
            add(V_SCHEMA, "catalog", lineno,
                "expected %d columns, got %d" % (len(CATALOG_COLUMNS),
                                                 len(cells)))
            continue
        row = dict(zip(CATALOG_COLUMNS, cells))
        pid = row["product_id"]
        if not PRD_RE.match(pid):
            add(V_SCHEMA, "catalog", lineno,
                "product_id %r not of form PRD-<nn>" % pid)
            continue
        if pid in products:
            add(V_COVERAGE, "catalog", lineno, "duplicate product_id %s" % pid)
            continue
        try:
            p50 = float(row["ttfd_wk_p50"])
        except ValueError:
            add(V_SCHEMA, "catalog", lineno,
                "ttfd_wk_p50 %r is not a number (run product_ttfd.py --fill "
                "first)" % row["ttfd_wk_p50"])
            continue
        products[pid] = {"name": row["name"], "ttfd_wk_p50": p50,
                         "ttfd_wk_p50_raw": row["ttfd_wk_p50"]}
        order.append(pid)
    return products, order


def check_scores(dim, header, rows, product_ids, rubrics, add):
    """Validate one scores/<dim>.tsv; returns {product_id: int score}."""
    fname = "scores/%s.tsv" % dim
    if header != SCORE_COLUMNS:
        add(V_SCHEMA, fname, 1,
            "header mismatch: expected %s got %s" % (SCORE_COLUMNS, header))
    scores = {}
    for lineno, cells in rows:
        if len(cells) != len(SCORE_COLUMNS):
            add(V_SCHEMA, fname, lineno,
                "expected %d columns, got %d" % (len(SCORE_COLUMNS),
                                                 len(cells)))
            continue
        row = dict(zip(SCORE_COLUMNS, cells))
        pid = row["product_id"]
        if pid not in product_ids:
            add(V_COVERAGE, fname, lineno,
                "product_id %r not in the catalog" % pid)
            continue
        if pid in scores:
            add(V_COVERAGE, fname, lineno, "duplicate score row for %s" % pid)
            continue
        if not row["score"].isdigit() or not 1 <= int(row["score"]) <= 5:
            add(V_SCHEMA, fname, lineno,
                "%s: score %r not an integer 1-5" % (pid, row["score"]))
            continue
        score = int(row["score"])
        scores[pid] = score
        anchor = row["rubric_anchor"]
        if len(anchor) > 80:
            add(V_SCHEMA, fname, lineno,
                "%s: rubric_anchor is %d chars (max 80)" % (pid, len(anchor)))
        if anchor != rubrics[dim][score]:
            add(V_ANCHOR, fname, lineno,
                "%s: unanchored score row — rubric_anchor %r is not the "
                "verbatim %s rubric anchor for score %d (%r)"
                % (pid, anchor, dim, score, rubrics[dim][score]))
        if len(row["rationale"]) > 200:
            add(V_SCHEMA, fname, lineno,
                "%s: rationale is %d chars (max 200)"
                % (pid, len(row["rationale"])))
        refs = row["evidence_refs"]
        if refs == "":
            add(V_EVIDENCE, fname, lineno,
                "%s: evidence_refs is empty (non-empty, validator-enforced)"
                % pid)
        elif any(e.strip() == "" for e in refs.split(";")):
            add(V_EVIDENCE, fname, lineno,
                "%s: evidence_refs has an empty ';'-separated entry" % pid)
    for pid in sorted(product_ids):
        if pid not in scores:
            add(V_MISSING, fname, 0,
                "catalog product %s has no score row" % pid)
    return scores


def check_manifest(pid, text, add):
    """Validate the scan-manifest block of competitive/<pid>.md; returns
    {"n": named-competitor count, "band": incumbency_band} or None."""
    fname = "competitive/%s.md" % pid
    blocks = MANIFEST_RE.findall(text)
    if len(blocks) != 1:
        add(V_MANIFEST, fname, 0,
            "expected exactly one fenced scan-manifest block, found %d"
            % len(blocks))
        return None
    try:
        m = json.loads(blocks[0])
    except ValueError as e:
        add(V_MANIFEST, fname, 0, "scan-manifest is not valid JSON: %s" % e)
        return None
    if not isinstance(m, dict):
        add(V_MANIFEST, fname, 0, "scan-manifest is not a JSON object")
        return None
    ok = True
    if m.get("product_id") != pid:
        add(V_MANIFEST, fname, 0,
            "manifest product_id %r != %s" % (m.get("product_id"), pid))
        ok = False
    nc = m.get("named_competitors")
    if not isinstance(nc, list):
        add(V_MANIFEST, fname, 0, "named_competitors missing or not a list")
        ok = False
    else:
        if len(nc) > 10:
            add(V_MANIFEST, fname, 0,
                "named_competitors has %d entries (cap 10)" % len(nc))
            ok = False
        for i, c in enumerate(nc):
            if not isinstance(c, dict) or not c.get("name") \
                    or not c.get("url") or not c.get("accessed"):
                add(V_MANIFEST, fname, 0,
                    "named_competitors[%d] must be an object with non-empty "
                    "name/url/accessed" % i)
                ok = False
    tp = m.get("top_profiles", [])
    if not isinstance(tp, list):
        add(V_MANIFEST, fname, 0, "top_profiles is not a list")
        ok = False
    else:
        if len(tp) > 5:
            add(V_MANIFEST, fname, 0,
                "top_profiles has %d entries (cap 5)" % len(tp))
            ok = False
        for i, p in enumerate(tp):
            if not isinstance(p, dict):
                add(V_MANIFEST, fname, 0,
                    "top_profiles[%d] is not an object" % i)
                ok = False
            elif p.get("pricing_source") not in PRICING_SOURCES:
                add(V_MANIFEST, fname, 0,
                    "top_profiles[%d] pricing_source %r invalid (expected "
                    "one of %s)" % (i, p.get("pricing_source"),
                                    "|".join(PRICING_SOURCES)))
                ok = False
    band = m.get("incumbency_band")
    if band not in INCUMBENCY_BANDS:
        add(V_MANIFEST, fname, 0,
            "incumbency_band %r invalid (expected one of %s)"
            % (band, "|".join(INCUMBENCY_BANDS)))
        ok = False
    if not ok:
        return None
    return {"n": len(nc), "band": band}


def load_and_check(catalog_path, scores_dir, competitive_dir, rubrics,
                   restrict_ids=None):
    """Load + validate all inputs. Returns (violations, products, order,
    scores {dim: {pid: int}}, manifests {pid: {n, band}}).

    restrict_ids (self-test only): keep just these product_ids from the
    catalog and scores files, so the clean subset of a planted fixture can
    be validated through the identical code path.
    """
    violations = []

    def add(vclass, fname, lineno, msg):
        where = "%s line %d" % (fname, lineno) if lineno else fname
        violations.append("[%s] %s: %s" % (vclass, where, msg))

    header, rows = load_tsv(catalog_path)
    if restrict_ids is not None:
        rows = [(ln, cells) for ln, cells in rows
                if cells and cells[0] in restrict_ids]
    products, order = check_catalog(header, rows, add)
    product_ids = set(products)

    scores = {}
    for dim in SCORED_DIMS:
        path = os.path.join(scores_dir, dim + ".tsv")
        if not os.path.exists(path):
            add(V_SCHEMA, "scores/%s.tsv" % dim, 0, "file missing")
            scores[dim] = {}
            continue
        sheader, srows = load_tsv(path)
        if restrict_ids is not None:
            srows = [(ln, cells) for ln, cells in srows
                     if cells and cells[0] in restrict_ids]
        scores[dim] = check_scores(dim, sheader, srows, product_ids, rubrics,
                                   add)

    manifests = {}
    for pid in order:
        path = os.path.join(competitive_dir, pid + ".md")
        if not os.path.exists(path):
            add(V_MISSING, "competitive/%s.md" % pid, 0,
                "catalog product %s has no competitive scan file" % pid)
            continue
        with open(path, "r", encoding="utf-8") as f:
            text = f.read()
        m = check_manifest(pid, text, add)
        if m is not None:
            manifests[pid] = m

    return sorted(violations), products, order, scores, manifests


# --------------------------------------------------------------------------
# Composite, ranking, anchor override (integer-milli arithmetic)
# --------------------------------------------------------------------------

def compute(products, order, scores, manifests, w_milli, anchor_id, k_milli):
    """Compute score vectors, composite (integer millis), rank, anchor_flag.
    Returns (rows in rank order, summary dict). Inputs must be
    violation-free (every product has 4 scores + a manifest)."""
    rows = []
    for pid in order:
        p = products[pid]
        s = {dim: scores[dim][pid] for dim in SCORED_DIMS}
        s["ttfd"] = band_ttfd(p["ttfd_wk_p50"])
        s["density"] = band_density(manifests[pid]["n"],
                                    manifests[pid]["band"])
        milli = sum(w_milli[d] * s[d] for d in ALL_DIMS)  # exact integer
        rows.append({
            "product_id": pid,
            "name": p["name"],
            "scores": s,
            "composite_milli": milli,
            "named_competitors": manifests[pid]["n"],
            "incumbency_band": manifests[pid]["band"],
            "ttfd_wk_p50_raw": p["ttfd_wk_p50_raw"],
        })

    # Rank: composite desc, then product_id asc (stable tie-break).
    rows.sort(key=lambda r: (-r["composite_milli"], r["product_id"]))
    for i, r in enumerate(rows):
        r["rank"] = i + 1

    # Anchor-override rule: a challenger displaces the anchor ONLY if
    # composite >= K x anchor composite AND s_ttfd >= anchor s_ttfd.
    # Integer arithmetic: c*1000 >= a*k_milli (no float comparisons).
    anchor = next(r for r in rows if r["product_id"] == anchor_id)
    overriders = []
    for r in rows:
        if r["product_id"] == anchor_id:
            r["anchor_flag"] = "anchor"
        elif (r["composite_milli"] * 1000
              >= anchor["composite_milli"] * k_milli
              and r["scores"]["ttfd"] >= anchor["scores"]["ttfd"]):
            r["anchor_flag"] = "override"
            overriders.append(r["product_id"])
        else:
            r["anchor_flag"] = ""

    summary = {
        "version": 1,
        "weights": {d: round(w_milli[d] / 1000.0, 3) for d in ALL_DIMS},
        "anchor": {
            "product_id": anchor_id,
            "composite": round(anchor["composite_milli"] / 1000.0, 3),
            "s_ttfd": anchor["scores"]["ttfd"],
            "override_factor": round(k_milli / 1000.0, 3),
            "outcome": "overturned" if overriders else "anchor-holds",
            "overriders": sorted(overriders),
        },
        "products": [{
            "product_id": r["product_id"],
            "name": r["name"],
            "rank": r["rank"],
            "composite": round(r["composite_milli"] / 1000.0, 3),
            "anchor_flag": r["anchor_flag"],
            "scores": {d: r["scores"][d] for d in ALL_DIMS},
            "named_competitors": r["named_competitors"],
            "incumbency_band": r["incumbency_band"],
            "ttfd_wk_p50": r["ttfd_wk_p50_raw"],
        } for r in rows],
    }
    return rows, summary


# --------------------------------------------------------------------------
# Output rendering (deterministic; approved_rank carry-over)
# --------------------------------------------------------------------------

def read_approved_ranks(out_path):
    """Read existing approved_rank values from a prior matrix (carry-over;
    never clobber). Returns {product_id: approved_rank-cell}."""
    if not os.path.exists(out_path):
        return {}
    header, rows = load_tsv(out_path)
    try:
        pid_i = header.index("product_id")
        ar_i = header.index("approved_rank")
    except ValueError:
        return {}
    carried = {}
    for _, cells in rows:
        if len(cells) > max(pid_i, ar_i) and cells[ar_i] != "":
            carried[cells[pid_i]] = cells[ar_i]
    return carried


def render_matrix(rows, carried):
    lines = ["\t".join(MATRIX_COLUMNS)]
    for r in rows:
        s = r["scores"]
        lines.append("\t".join([
            r["product_id"],
            r["name"],
            str(s["revenue"]), str(s["ttfd"]), str(s["density"]),
            str(s["moat"]), str(s["founder"]), str(s["synergy"]),
            _fmt_milli(r["composite_milli"]),
            str(r["rank"]),
            r["anchor_flag"],
            str(r["named_competitors"]),
            r["incumbency_band"],
            r["ttfd_wk_p50_raw"],
            carried.get(r["product_id"], ""),
        ]))
    return "\n".join(lines) + "\n"


def render_summary(summary):
    return json.dumps(summary, indent=2, sort_keys=True) + "\n"


def write_outputs(rows, summary, out_path, summary_path):
    carried = read_approved_ranks(out_path)
    with open(out_path, "w", encoding="utf-8", newline="") as f:
        f.write(render_matrix(rows, carried))
    with open(summary_path, "w", encoding="utf-8", newline="") as f:
        f.write(render_summary(summary))
    return carried


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def run(catalog_path, scores_dir, competitive_dir, anchor_id, w_milli,
        k_milli, rubrics, out_path, summary_path, self_check=False):
    violations, products, order, scores, manifests = load_and_check(
        catalog_path, scores_dir, competitive_dir, rubrics)
    if violations:
        print("FAIL: %d violation(s) — nothing written" % len(violations))
        for v in violations:
            print("  " + v)
        return 1
    if anchor_id not in products:
        print("FAIL: --anchor %s is not a catalog product" % anchor_id)
        return 1
    rows, summary = compute(products, order, scores, manifests, w_milli,
                            anchor_id, k_milli)
    carried = write_outputs(rows, summary, out_path, summary_path)

    if self_check:
        # Double-run determinism: cold reload + recompute must re-render
        # byte-identically (with the SAME carried approved_rank map).
        _, p2, o2, s2, m2 = load_and_check(catalog_path, scores_dir,
                                           competitive_dir, rubrics)
        rows2, summary2 = compute(p2, o2, s2, m2, w_milli, anchor_id, k_milli)
        if render_matrix(rows2, carried) != render_matrix(rows, carried) \
                or render_summary(summary2) != render_summary(summary):
            print("FAIL: --self-check — double run is not byte-identical")
            return 1
        print("self-check OK: double run byte-identical")

    print("OK: wrote %s + %s — %d products, anchor %s %s"
          % (out_path, summary_path, len(rows), anchor_id,
             summary["anchor"]["outcome"])
          + (", %d approved_rank value(s) carried over" % len(carried)
             if carried else ""))
    return 0


# --------------------------------------------------------------------------
# --self-test (synthetic acme-style fixture, generated in a tempdir)
# --------------------------------------------------------------------------

# Planted violations, one instance of each class:
#   PRD-05 — missing product   (no competitive/PRD-05.md)
#   PRD-04 — malformed manifest (competitive/PRD-04.md JSON does not parse)
#   PRD-04 — unanchored score row (scores/revenue.tsv rubric_anchor is not
#            a verbatim rubric anchor)
#   PRD-04 — empty evidence_refs (scores/moat.tsv)
PLANTED = [
    (V_MISSING, "PRD-05", "competitive/PRD-05.md"),
    (V_MANIFEST, "PRD-04", "competitive/PRD-04.md"),
    (V_ANCHOR, "PRD-04", "scores/revenue.tsv"),
    (V_EVIDENCE, "PRD-04", "scores/moat.tsv"),
]
CLEAN_IDS = {"PRD-01", "PRD-02", "PRD-03", "PRD-06"}
ANCHOR_ID = "PRD-02"

_FIXTURE_PRODUCTS = [
    # pid, name, ttfd_gap_count, ttfd_wk_p50, ttfd_wk_p90
    ("PRD-01", "Alpha Widget", "3", "1.5", "3.0"),
    ("PRD-02", "Beacon Api", "2", "8.0", "16.0"),
    ("PRD-03", "Cargo Feed", "5", "30.0", "60.0"),
    ("PRD-04", "Delta Kit", "1", "2.0", "4.0"),
    ("PRD-05", "Echo Board", "2", "6.0", "12.0"),
    ("PRD-06", "Fjord Data", "2", "6.0", "12.0"),
]
_FIXTURE_SCORES = {
    "revenue": {"PRD-01": 4, "PRD-02": 5, "PRD-03": 2, "PRD-04": 3,
                "PRD-05": 3, "PRD-06": 4},
    "moat": {"PRD-01": 3, "PRD-02": 4, "PRD-03": 2, "PRD-04": 3,
             "PRD-05": 3, "PRD-06": 5},
    "founder": {"PRD-01": 4, "PRD-02": 4, "PRD-03": 3, "PRD-04": 3,
                "PRD-05": 3, "PRD-06": 4},
    "synergy": {"PRD-01": 3, "PRD-02": 5, "PRD-03": 2, "PRD-04": 3,
                "PRD-05": 3, "PRD-06": 5},
}
_FIXTURE_MANIFESTS = {  # pid -> (n named competitors, incumbency_band)
    "PRD-01": (2, "seed-indie"),
    "PRD-02": (4, "funded-gt5m"),
    "PRD-03": (1, "none"),
    "PRD-06": (6, "funded-gt5m"),
}

# Hand-computed expected matrix rows for the clean subset, default weights
# (250/250/150/150/100/100 millis), anchor PRD-02:
#   PRD-01: 250*4+250*5+150*5+150*3+100*4+100*3 = 4150 -> 4.150, rank 1
#   PRD-02: 250*5+250*3+150*3+150*4+100*4+100*5 = 3950 -> 3.950, rank 2
#   PRD-06: 250*4+250*4+150*2+150*5+100*4+100*5 = 3950 -> tie broken by
#           product_id asc -> rank 3
#   PRD-03: 250*2+250*1+150*5+150*2+100*3+100*2 = 2300 -> 2.300, rank 4
# Anchor holds: PRD-01 4150*1000 < 3950*1100 = 4,345,000.
_EXPECTED_MATRIX_ROWS = [
    ("PRD-01", "Alpha Widget", "4", "5", "5", "3", "4", "3", "4.150", "1",
     "", "2", "seed-indie", "1.5", ""),
    ("PRD-02", "Beacon Api", "5", "3", "3", "4", "4", "5", "3.950", "2",
     "anchor", "4", "funded-gt5m", "8.0", ""),
    ("PRD-06", "Fjord Data", "4", "4", "2", "5", "4", "5", "3.950", "3",
     "", "6", "funded-gt5m", "6.0", ""),
    ("PRD-03", "Cargo Feed", "2", "1", "5", "2", "3", "2", "2.300", "4",
     "", "1", "none", "30.0", ""),
]


def _scan_md(pid, n, band):
    manifest = {
        "product_id": pid,
        "named_competitors": [
            {"name": "Competitor %s-%d" % (pid[-2:], i),
             "url": "https://example.com/%s/%d" % (pid.lower(), i),
             "accessed": "2026-07-01"} for i in range(n)],
        "top_profiles": [],
        "incumbency_band": band,
        "market_size_proxy": {"value": "n/a", "source_url": "",
                              "accessed": ""},
        "search_coverage": ["synthetic fixture"],
        "fetch_failures": [],
    }
    return ("# scan %s\n\nSynthetic scan prose.\n\n```scan-manifest\n"
            % pid) + json.dumps(manifest, indent=1, sort_keys=True) + "\n```\n"


def write_rank_fixture(tmp, rubrics=None):
    """Write the synthetic catalog/scores/competitive fixture (with the
    planted violations) under tmp. Returns (catalog, scores_dir, comp_dir)."""
    rubrics = rubrics or DEFAULT_RUBRICS
    catalog = tmp / "product-catalog.tsv"
    lines = ["\t".join(CATALOG_COLUMNS)]
    for pid, name, gc, p50, p90 in _FIXTURE_PRODUCTS:
        lines.append("\t".join([
            pid, name, "A sellable unit.", "operations lead at a services "
            "firm", "cross-vertical", "core", "both", "none", "yes",
            "live-surface", "C-01", "registry:C-01", "", gc, p50, p90]))
    catalog.write_text("\n".join(lines) + "\n")

    scores_dir = tmp / "scores"
    scores_dir.mkdir()
    for dim in SCORED_DIMS:
        rows = ["\t".join(SCORE_COLUMNS)]
        for pid, name, _, _, _ in _FIXTURE_PRODUCTS:
            score = _FIXTURE_SCORES[dim][pid]
            anchor = rubrics[dim][score]
            refs = "competitive/%s.md#competitors" % pid
            if dim == "revenue" and pid == "PRD-04":
                anchor = "made-up anchor text"          # planted: unanchored
            if dim == "moat" and pid == "PRD-04":
                refs = ""                               # planted: no evidence
            rows.append("\t".join([pid, str(score), anchor,
                                   "synthetic rationale", refs]))
        (scores_dir / (dim + ".tsv")).write_text("\n".join(rows) + "\n")

    comp_dir = tmp / "competitive"
    comp_dir.mkdir()
    for pid, (n, band) in sorted(_FIXTURE_MANIFESTS.items()):
        (comp_dir / (pid + ".md")).write_text(_scan_md(pid, n, band))
    # planted: malformed manifest (PRD-04); PRD-05 file deliberately absent
    (comp_dir / "PRD-04.md").write_text(
        "# scan PRD-04\n\n```scan-manifest\n{not valid json\n```\n")
    return catalog, scores_dir, comp_dir


def self_test():
    tmp = Path(tempfile.mkdtemp(prefix="product_rank_selftest_"))
    try:
        catalog, scores_dir, comp_dir = write_rank_fixture(tmp)
        rubrics = load_rubrics(None)
        failures = []

        # 0) Banding-table boundaries (tool-computed dimensions).
        for wk, want in ((2.0, 5), (2.1, 4), (6.0, 4), (6.1, 3), (12.0, 3),
                         (26.0, 2), (26.1, 1)):
            if band_ttfd(wk) != want:
                failures.append("band_ttfd(%s) != %d" % (wk, want))
        for n, band, want in ((2, "none", 5), (3, "seed-indie", 4),
                              (5, "funded-gt5m", 3), (6, "growth-gt50m", 2),
                              (7, "big-platform", 1), (2, "big-platform", 2)):
            if band_density(n, band) != want:
                failures.append("band_density(%d,%s) != %d" % (n, band, want))

        # 0b) Weights discipline: bad sum / non-milli / unknown key rejected.
        for bad in ("revenue=.5,ttfd=.6,density=0,moat=0,founder=0,synergy=0",
                    "revenue=.3333,ttfd=.3333,density=.3334,moat=0,"
                    "founder=0,synergy=0",
                    "revenue=.25,ttfd=.25,density=.15,moat=.15,founder=.10,"
                    "bogus=.10"):
            try:
                parse_weights(bad)
                failures.append("parse_weights accepted %r" % bad)
            except ValueError:
                pass

        # 1) Full fixture: each planted violation class caught at its
        #    planted location.
        violations, _, _, _, _ = load_and_check(catalog, scores_dir,
                                                comp_dir, rubrics)
        for vclass, pid, fname in PLANTED:
            hits = [v for v in violations
                    if v.startswith("[%s]" % vclass) and fname in v]
            if not hits:
                failures.append("planted [%s] in %s (%s) NOT caught"
                                % (vclass, fname, pid))

        # 2) Clean subset must validate with zero violations.
        cviol, products, order, scores, manifests = load_and_check(
            catalog, scores_dir, comp_dir, rubrics, restrict_ids=CLEAN_IDS)
        if cviol:
            failures.append("clean subset did NOT pass: %s"
                            % "; ".join(cviol))
            print("SELF-TEST FAIL: %d assertion(s)" % len(failures))
            for msg in failures:
                print("  " + msg)
            return 1

        # 3) Hand-computed expected matrix (byte-identical), default
        #    weights, anchor PRD-02, K=1.10; exercises ttfd + density
        #    banding, the PRD-02/PRD-06 tie broken by product_id asc, and
        #    the anchor holding even while ranked #2.
        w = dict(DEFAULT_WEIGHTS_MILLI)
        k = parse_override_factor(DEFAULT_OVERRIDE_FACTOR)
        rows, summary = compute(products, order, scores, manifests, w,
                                ANCHOR_ID, k)
        rendered = render_matrix(rows, {})
        expected = "\t".join(MATRIX_COLUMNS) + "\n" + "\n".join(
            "\t".join(r) for r in _EXPECTED_MATRIX_ROWS) + "\n"
        if rendered != expected:
            failures.append("matrix does not match hand-computed fixture"
                            "\n--- expected ---\n%s--- got ---\n%s"
                            % (expected, rendered))
        if summary["anchor"]["outcome"] != "anchor-holds":
            failures.append("expected anchor-holds, got %r"
                            % summary["anchor"]["outcome"])
        if summary["anchor"]["overriders"]:
            failures.append("expected no overriders, got %s"
                            % summary["anchor"]["overriders"])

        # 4) Override boundary (integer-milli exact): weights .5/.5 on
        #    revenue/ttfd give PRD-01 4500 vs anchor 4000. K=1.125 makes
        #    the bar EXACTLY 4,500,000 -> override fires on >=; K=1.126
        #    just misses.
        w55 = parse_weights("revenue=.5,ttfd=.5,density=0,moat=0,founder=0,"
                            "synergy=0")
        orows, osummary = compute(products, order, scores, manifests, w55,
                                  ANCHOR_ID, parse_override_factor("1.125"))
        oflags = {r["product_id"]: r["anchor_flag"] for r in orows}
        if oflags.get("PRD-01") != "override" \
                or osummary["anchor"]["outcome"] != "overturned":
            failures.append("K=1.125 at-threshold: expected PRD-01 override "
                            "+ overturned, got %r / %r"
                            % (oflags.get("PRD-01"),
                               osummary["anchor"]["outcome"]))
        nrows, nsummary = compute(products, order, scores, manifests, w55,
                                  ANCHOR_ID, parse_override_factor("1.126"))
        nflags = {r["product_id"]: r["anchor_flag"] for r in nrows}
        if nflags.get("PRD-01") != "" \
                or nsummary["anchor"]["outcome"] != "anchor-holds":
            failures.append("K=1.126 just-below: expected no override, got "
                            "%r / %r" % (nflags.get("PRD-01"),
                                         nsummary["anchor"]["outcome"]))

        # 5) Determinism: a second cold load + recompute renders
        #    byte-identical outputs.
        _, p2, o2, s2, m2 = load_and_check(catalog, scores_dir, comp_dir,
                                           rubrics, restrict_ids=CLEAN_IDS)
        rows2, summary2 = compute(p2, o2, s2, m2, w, ANCHOR_ID, k)
        if render_matrix(rows2, {}) != rendered:
            failures.append("two runs produced different matrix bytes")
        if render_summary(summary2) != render_summary(summary):
            failures.append("two runs produced different summary bytes")

        # 6) approved_rank carry-over: a user-filled value in the existing
        #    out-file survives a re-run; untouched rows stay blank.
        out = tmp / "ranking-matrix.tsv"
        summ = tmp / "ranking-summary.json"
        write_outputs(rows, summary, out, summ)
        lines = out.read_text().split("\n")
        for i, line in enumerate(lines):
            if line.startswith("PRD-02\t"):
                cells = line.split("\t")
                cells[-1] = "1"  # user pins approved_rank at the gate
                lines[i] = "\t".join(cells)
        out.write_text("\n".join(lines))
        write_outputs(rows, summary, out, summ)  # re-run over the edit
        carried = read_approved_ranks(out)
        if carried != {"PRD-02": "1"}:
            failures.append("approved_rank carry-over failed: expected "
                            "{'PRD-02': '1'}, got %r" % carried)

        print("self-test: %d violations on full fixture, %d clean products, "
              "%d planted classes checked"
              % (len(violations), len(order), len(PLANTED)))
        if failures:
            print("SELF-TEST FAIL: %d assertion(s)" % len(failures))
            for msg in failures:
                print("  " + msg)
            return 1
        print("SELF-TEST OK: all %d planted violation classes caught; clean "
              "set matches the hand-computed matrix; banding, tie-break, "
              "override boundary, determinism, and approved_rank carry-over "
              "verified" % len(PLANTED))
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Competitive-ranking engine + validator (see module "
                    "docstring)")
    ap.add_argument("catalog", nargs="?")
    ap.add_argument("scores_dir", nargs="?")
    ap.add_argument("competitive_dir", nargs="?")
    ap.add_argument("--anchor", default=None, metavar="PRD-nn")
    ap.add_argument("--override-factor", default=DEFAULT_OVERRIDE_FACTOR,
                    dest="override_factor",
                    help="K in the anchor-override rule (default 1.10)")
    ap.add_argument("--weights", default=None,
                    help="key=value list or a weights JSON file "
                         "(default: config-locked weights)")
    ap.add_argument("--rubrics", default=None,
                    help="rubric-anchor override JSON")
    ap.add_argument("--out", default=None, help="matrix TSV path "
                    "(default: ranking-matrix.tsv next to the catalog)")
    ap.add_argument("--summary", default=None, help="summary JSON path "
                    "(default: ranking-summary.json next to the catalog)")
    ap.add_argument("--self-check", action="store_true", dest="self_check",
                    help="verify double-run byte-identity after writing")
    ap.add_argument("--config", default=None,
                    help="accepted for pipeline uniformity; no config keys "
                         "are read by this tool")
    ap.add_argument("--self-test", action="store_true", dest="self_test")
    args = ap.parse_args(argv)

    if args.self_test:
        return self_test()
    if not args.catalog or not args.scores_dir or not args.competitive_dir \
            or not args.anchor:
        ap.print_usage(sys.stderr)
        print("product_rank: need <catalog.tsv> <scores_dir> "
              "<competitive_dir> --anchor PRD-nn (or --self-test)",
              file=sys.stderr)
        return 2
    if not PRD_RE.match(args.anchor):
        print("product_rank: --anchor %r is not of form PRD-<nn>"
              % args.anchor, file=sys.stderr)
        return 2
    try:
        w_milli = dict(DEFAULT_WEIGHTS_MILLI) if args.weights is None \
            else parse_weights(args.weights)
        k_milli = parse_override_factor(args.override_factor)
        rubrics = load_rubrics(args.rubrics)
    except (OSError, ValueError) as exc:
        print("product_rank: input-contract violation: %s" % exc,
              file=sys.stderr)
        return 2
    cat_dir = os.path.dirname(os.path.abspath(args.catalog))
    out_path = args.out or os.path.join(cat_dir, "ranking-matrix.tsv")
    summary_path = args.summary or os.path.join(cat_dir,
                                                "ranking-summary.json")
    try:
        return run(args.catalog, args.scores_dir, args.competitive_dir,
                   args.anchor, w_milli, k_milli, rubrics, out_path,
                   summary_path, self_check=args.self_check)
    except (OSError, ValueError) as exc:
        print("product_rank: input-contract violation: %s" % exc,
              file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
