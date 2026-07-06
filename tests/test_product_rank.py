"""Tests for the product-rank skill on synthetic fixtures.

Everything is generated on the fly (acme-style) — no client-derived data.

TTFD ground truth (2 streams, rate 1.0, priority (phase_hint,
-commercial_weight, gap_id); default fallback band 2.0,4.0):

  PRD-01 comps C-01,C-02,C-03: A=GAP-C-01 (absent 2/4), B=GAP-C-02 (absent
    3/6, dep A), C=GAP-C-03 (partial 1/2). p50: wk0 A+C run, C done @1.0,
    A done @2.0; B ready wk2, 3wk -> 5.0. p90: C @2.0, A @4.0, B wk4+6 ->
    10.0.
  PRD-02 comp C-04 (met): empty closure -> 0 / 0.0 / 0.0.
  PRD-03 comps C-05 (descoped OWN -> fallback 2.0/4.0), C-06 (absent 4/8,
    deps C-04 met + C-05). p50 6.0; p90 12.0.
  PRD-04 comp C-07 (absent 2/2, dep GAP-C-05 descoped NOT own ->
    satisfied): 1 / 2.0 / 2.0.
  PRD-05 comp C-08 (partial, blank efforts -> fallback band): 2.0 / 4.0.

Rank ground truth (default weights 250/250/150/150/100/100 millis):
  PRD-01: 250*4+250*5+150*5+150*3+100*4+100*3 = 4150 -> 4.150 rank 1
  PRD-02: 250*5+250*3+150*3+150*4+100*4+100*5 = 3950 -> rank 2 (anchor)
  PRD-06: 250*4+250*4+150*2+150*5+100*4+100*5 = 3950 -> rank 3 (tie broken
          by product_id asc)
  PRD-03: 250*2+250*1+150*5+150*2+100*3+100*2 = 2300 -> rank 4
  Anchor holds at K=1.10: 4150*1000 < 3950*1100 = 4,345,000.
"""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = REPO_ROOT / "skills" / "product-rank" / "scripts"
CHECK = SCRIPTS / "product_catalog_check.py"
TTFD = SCRIPTS / "product_ttfd.py"
RANK = SCRIPTS / "product_rank.py"
INVEST_MODEL = (REPO_ROOT / "skills" / "spec-gap-invest" / "scripts"
                / "investment_model.py")

needs_investment_model = pytest.mark.skipif(
    not INVEST_MODEL.exists(),
    reason="spec-gap-invest skill's investment_model.py not present yet "
           "(TTFD integration tests need its schedule()/toposort_check())")


def _load(script: Path):
    spec = importlib.util.spec_from_file_location(
        script.stem.replace("-", "_"), script)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


RANK_MOD = _load(RANK)  # pure constants/functions at import; no engine load


def _run(script: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(script), *args],
                          capture_output=True, text=True)


def _write_tsv(path: Path, header: list[str], rows: list[list[str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\t".join(header) + "\n"
                    + "\n".join("\t".join(r) for r in rows) + "\n")


# --------------------------------------------------------------------------
# catalog validator fixtures
# --------------------------------------------------------------------------

CATALOG_COLUMNS = [
    "product_id", "name", "one_liner", "buyer", "vertical", "platform",
    "variant_fit", "monetization_today", "standalone", "source",
    "component_ids", "evidence", "evidence_note",
    "ttfd_gap_count", "ttfd_wk_p50", "ttfd_wk_p90",
]


def catalog_row(pid: str, **over: str) -> list[str]:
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
    return [cells[c] for c in CATALOG_COLUMNS]


@pytest.fixture
def engagement(tmp_path):
    """Synthetic engagement root: engagement.toml + one repo + a doc +
    a component registry. Returns (root, registry_path)."""
    root = tmp_path / "eng"
    (root / "acme-app" / "src").mkdir(parents=True)
    (root / "acme-app" / "src" / "main.py").write_text("def main():\n    pass\n")
    (root / "docs").mkdir()
    (root / "docs" / "note.md").write_text("# note\n")
    (root / "engagement.toml").write_text(
        'client = "acme"\nseed = 1\n\n[[repos]]\nname = "acme-app"\n'
        'path = "acme-app"\n')
    registry = root / "registry.json"
    registry.write_text(json.dumps(
        {"components": [{"id": "C-01"}, {"id": "C-02"}]}, sort_keys=True))
    return root, registry


def _check(root: Path, registry: Path, catalog: Path, *extra: str):
    return _run(CHECK, str(catalog), "--registry", str(registry),
                "--config", str(root / "engagement.toml"), *extra)


def test_catalog_check_self_test():
    r = _run(CHECK, "--self-test")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "SELF-TEST OK" in r.stdout


def test_catalog_planted_violations_caught(engagement, tmp_path):
    root, registry = engagement
    catalog = tmp_path / "catalog.tsv"
    _write_tsv(catalog, CATALOG_COLUMNS, [
        catalog_row("PRD-01"),
        catalog_row("PRD-01"),                                # dup
        catalog_row("PRD-02", component_ids="C-99"),          # bad FK
        catalog_row("PRD-03", evidence="registry:C-01;huh"),  # escaping
        catalog_row("PRD-04", evidence="acme-app:src/gone.py"),  # path
        catalog_row("PRD-05", evidence="registry:C-99"),      # registry-ref
        catalog_row("PRD-06", ttfd_wk_p50="6.0", ttfd_wk_p90="3.0"),  # ttfd
        catalog_row("PRD-07", buyer="everyone"),              # persona
        catalog_row("PRDX-08"),                               # bad id
    ])
    r = _check(root, registry, catalog, "--min", "1", "--max", "99")
    assert r.returncode == 1, r.stdout + r.stderr
    for tag in ("[dup-product-id]", "[component-fk]", "[escaping]",
                "[evidence-path]", "[registry-ref]", "[ttfd]",
                "[buyer-persona]", "[schema]"):
        assert tag in r.stdout, "missing %s in:\n%s" % (tag, r.stdout)


def test_catalog_clean_passes_and_pre_ttfd_modes(engagement, tmp_path):
    root, registry = engagement
    rows = [catalog_row("PRD-01",
                        evidence="acme-app:src/main.py:main;registry:C-01"),
            catalog_row("PRD-02", evidence="doc:docs/note.md"),
            catalog_row("PRD-03", ttfd_gap_count="0", ttfd_wk_p50="0.0",
                        ttfd_wk_p90="0.0")]
    filled = tmp_path / "filled.tsv"
    _write_tsv(filled, CATALOG_COLUMNS, rows)
    r = _check(root, registry, filled, "--min", "1", "--max", "99")
    assert r.returncode == 0, r.stdout + r.stderr

    # filled ttfd cells are a violation under --pre-ttfd...
    r2 = _check(root, registry, filled, "--min", "1", "--max", "99",
                "--pre-ttfd")
    assert r2.returncode == 1 and "[ttfd]" in r2.stdout

    # ...blanked cells pass under --pre-ttfd but fail strict mode
    blank = tmp_path / "blank.tsv"
    _write_tsv(blank, CATALOG_COLUMNS,
               [r[:13] + ["", "", ""] for r in rows])
    assert _check(root, registry, blank, "--min", "1", "--max", "99",
                  "--pre-ttfd").returncode == 0
    r3 = _check(root, registry, blank, "--min", "1", "--max", "99")
    assert r3.returncode == 1 and "[ttfd]" in r3.stdout


def test_catalog_row_band_is_cli_tunable(engagement, tmp_path):
    root, registry = engagement
    catalog = tmp_path / "three.tsv"
    _write_tsv(catalog, CATALOG_COLUMNS,
               [catalog_row("PRD-%02d" % i) for i in (1, 2, 3)])
    r = _check(root, registry, catalog)  # default 15-30 band
    assert r.returncode == 1 and "[row-count]" in r.stdout
    assert _check(root, registry, catalog, "--min", "1").returncode == 0


def test_catalog_schema_json_locks_enums(engagement, tmp_path):
    root, registry = engagement
    schema = tmp_path / "schema.json"
    schema.write_text(json.dumps({"verticals": ["alpha-services"]}))
    catalog = tmp_path / "locked.tsv"
    _write_tsv(catalog, CATALOG_COLUMNS,
               [catalog_row("PRD-01", vertical="beta-services")])
    r = _check(root, registry, catalog, "--min", "1", "--max", "99",
               "--schema", str(schema))
    assert r.returncode == 1 and "vertical" in r.stdout

    ok = tmp_path / "locked-ok.tsv"
    _write_tsv(ok, CATALOG_COLUMNS,
               [catalog_row("PRD-01", vertical="alpha-services")])
    assert _check(root, registry, ok, "--min", "1", "--max", "99",
                  "--schema", str(schema)).returncode == 0


# --------------------------------------------------------------------------
# TTFD (skipped until the sibling spec-gap-invest skill ships its engine)
# --------------------------------------------------------------------------

REG_HEADER = ["gap_id", "status", "deps", "effort_wk_p50", "effort_wk_p90",
              "phase_hint", "commercial_weight"]
REG_ROWS = [
    ["GAP-C-01", "absent", "", "2", "4", "p1", "3"],
    ["GAP-C-02", "absent", "GAP-C-01", "3", "6", "p1", "2"],
    ["GAP-C-03", "partial", "", "1", "2", "p1", "1"],
    ["GAP-C-04", "met", "", "", "", "", ""],
    ["GAP-C-05", "descoped", "", "", "", "", ""],
    ["GAP-C-06", "absent", "GAP-C-04,GAP-C-05", "4", "8", "p1", "1"],
    ["GAP-C-07", "absent", "GAP-C-05", "2", "2", "p1", "1"],
    ["GAP-C-08", "partial", "", "", "", "p1", "1"],
]
TTFD_CAT_HEADER = ["product_id", "component_ids", "ttfd_gap_count",
                   "ttfd_wk_p50", "ttfd_wk_p90"]
TTFD_PRODUCTS = [
    ("PRD-01", "C-01,C-02,C-03"),
    ("PRD-02", "C-04"),
    ("PRD-03", "C-05,C-06"),
    ("PRD-04", "C-07"),
    ("PRD-05", "C-08"),
]
TTFD_EXPECTED = {  # hand-derived; traces in the module docstring
    "PRD-01": ("3", "5.0", "10.0"),
    "PRD-02": ("0", "0.0", "0.0"),
    "PRD-03": ("2", "6.0", "12.0"),
    "PRD-04": ("1", "2.0", "2.0"),
    "PRD-05": ("1", "2.0", "4.0"),
}


@pytest.fixture
def ttfd_fixture(tmp_path):
    register = tmp_path / "gap-register.tsv"
    catalog = tmp_path / "catalog.tsv"
    _write_tsv(register, REG_HEADER, REG_ROWS)
    _write_tsv(catalog, TTFD_CAT_HEADER,
               [[pid, comps, "", "", ""] for pid, comps in TTFD_PRODUCTS])
    return catalog, register


def _read_ttfd_cells(catalog: Path) -> dict[str, tuple[str, str, str]]:
    lines = catalog.read_text().rstrip("\n").split("\n")
    out = {}
    for line in lines[1:]:
        cells = line.split("\t")
        out[cells[0]] = (cells[2], cells[3], cells[4])
    return out


@needs_investment_model
def test_ttfd_self_test():
    r = _run(TTFD, "--self-test")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "SELF-TEST OK" in r.stdout


@needs_investment_model
def test_ttfd_fill_matches_hand_derived_makespans(ttfd_fixture):
    catalog, register = ttfd_fixture
    r = _run(TTFD, str(catalog), str(register), "--fill")
    assert r.returncode == 0, r.stdout + r.stderr
    assert _read_ttfd_cells(catalog) == TTFD_EXPECTED


@needs_investment_model
def test_ttfd_empty_closure_is_sellable_today(ttfd_fixture):
    catalog, register = ttfd_fixture
    assert _run(TTFD, str(catalog), str(register), "--fill").returncode == 0
    assert _read_ttfd_cells(catalog)["PRD-02"] == ("0", "0.0", "0.0")


@needs_investment_model
def test_ttfd_check_passes_then_catches_corruption(ttfd_fixture):
    catalog, register = ttfd_fixture
    assert _run(TTFD, str(catalog), str(register), "--fill").returncode == 0
    assert _run(TTFD, str(catalog), str(register), "--check").returncode == 0
    corrupted = catalog.read_text().replace("PRD-01\tC-01,C-02,C-03\t3\t5.0",
                                            "PRD-01\tC-01,C-02,C-03\t3\t4.0")
    catalog.write_text(corrupted)
    r = _run(TTFD, str(catalog), str(register), "--check")
    assert r.returncode == 1 and "PRD-01" in r.stdout


@needs_investment_model
def test_ttfd_explain_flags_fallback_band(ttfd_fixture):
    catalog, register = ttfd_fixture
    assert _run(TTFD, str(catalog), str(register), "--fill").returncode == 0
    r = _run(TTFD, str(catalog), str(register), "--explain", "PRD-03")
    assert r.returncode == 0, r.stdout + r.stderr
    # descoped OWN component enters at the fallback band, flagged
    assert "[fallback_effort]" in r.stdout and "GAP-C-05" in r.stdout
    r2 = _run(TTFD, str(catalog), str(register), "--explain", "PRD-05")
    assert "[fallback_effort]" in r2.stdout  # blank-effort open row


@needs_investment_model
def test_ttfd_fallback_band_is_cli_input(ttfd_fixture):
    catalog, register = ttfd_fixture
    r = _run(TTFD, str(catalog), str(register), "--fill",
             "--fallback-band", "1.0,2.0")
    assert r.returncode == 0, r.stdout + r.stderr
    cells = _read_ttfd_cells(catalog)
    assert cells["PRD-05"] == ("1", "1.0", "2.0")
    # PRD-03: E fallback 1wk -> done @1.0, F ready wk1, 4wk -> 5.0;
    # p90: E 2wk -> @2.0, F wk2..9 -> 10.0
    assert cells["PRD-03"] == ("2", "5.0", "10.0")


# --------------------------------------------------------------------------
# rank engine
# --------------------------------------------------------------------------

RANK_SCORES = {
    "revenue": {"PRD-01": 4, "PRD-02": 5, "PRD-03": 2, "PRD-06": 4},
    "moat": {"PRD-01": 3, "PRD-02": 4, "PRD-03": 2, "PRD-06": 5},
    "founder": {"PRD-01": 4, "PRD-02": 4, "PRD-03": 3, "PRD-06": 4},
    "synergy": {"PRD-01": 3, "PRD-02": 5, "PRD-03": 2, "PRD-06": 5},
}
RANK_PRODUCTS = [  # pid, name, gap_count, p50, p90
    ("PRD-01", "Alpha Widget", "3", "1.5", "3.0"),
    ("PRD-02", "Beacon Api", "2", "8.0", "16.0"),
    ("PRD-03", "Cargo Feed", "5", "30.0", "60.0"),
    ("PRD-06", "Fjord Data", "2", "6.0", "12.0"),
]
RANK_MANIFESTS = {  # pid -> (n named competitors, incumbency_band)
    "PRD-01": (2, "seed-indie"),   # -> s_density 5, s_ttfd 5
    "PRD-02": (4, "funded-gt5m"),  # -> 3, 3
    "PRD-03": (1, "none"),         # -> 5, 1
    "PRD-06": (6, "funded-gt5m"),  # -> 2, 4
}


def scan_md(pid: str, n: int, band: str) -> str:
    manifest = {
        "product_id": pid,
        "named_competitors": [
            {"name": "Comp %s-%d" % (pid[-2:], i),
             "url": "https://example.com/%s/%d" % (pid.lower(), i),
             "accessed": "2026-07-01"} for i in range(n)],
        "top_profiles": [],
        "incumbency_band": band,
        "market_size_proxy": {"value": "n/a", "source_url": "",
                              "accessed": ""},
        "search_coverage": ["synthetic"],
        "fetch_failures": [],
    }
    return ("# scan %s\n\nprose\n\n```scan-manifest\n" % pid
            + json.dumps(manifest, indent=1, sort_keys=True) + "\n```\n")


@pytest.fixture
def rank_fixture(tmp_path):
    """Clean 4-product fixture (catalog + scores + competitive)."""
    catalog = tmp_path / "product-catalog.tsv"
    _write_tsv(catalog, CATALOG_COLUMNS, [
        catalog_row(pid, name=name, ttfd_gap_count=gc, ttfd_wk_p50=p50,
                    ttfd_wk_p90=p90)
        for pid, name, gc, p50, p90 in RANK_PRODUCTS])
    scores_dir = tmp_path / "scores"
    for dim in ("revenue", "moat", "founder", "synergy"):
        rows = []
        for pid, score in sorted(RANK_SCORES[dim].items()):
            anchor = RANK_MOD.DEFAULT_RUBRICS[dim][score]
            rows.append([pid, str(score), anchor, "synthetic rationale",
                         "competitive/%s.md#competitors" % pid])
        _write_tsv(scores_dir / (dim + ".tsv"),
                   ["product_id", "score", "rubric_anchor", "rationale",
                    "evidence_refs"], rows)
    comp_dir = tmp_path / "competitive"
    comp_dir.mkdir()
    for pid, (n, band) in RANK_MANIFESTS.items():
        (comp_dir / (pid + ".md")).write_text(scan_md(pid, n, band))
    return catalog, scores_dir, comp_dir


def _matrix_rows(matrix: Path) -> dict[str, list[str]]:
    lines = matrix.read_text().rstrip("\n").split("\n")
    return {ln.split("\t")[0]: ln.split("\t") for ln in lines[1:]}


def test_rank_self_test():
    r = _run(RANK, "--self-test")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "SELF-TEST OK" in r.stdout


def test_rank_weights_validation(rank_fixture, tmp_path):
    catalog, scores_dir, comp_dir = rank_fixture
    base = [str(catalog), str(scores_dir), str(comp_dir),
            "--anchor", "PRD-02"]
    # sum != 1.0
    r = _run(RANK, *base, "--weights",
             "revenue=.5,ttfd=.6,density=0,moat=0,founder=0,synergy=0")
    assert r.returncode == 2 and "sum" in r.stderr
    # not milli-exact
    r2 = _run(RANK, *base, "--weights",
              "revenue=.3333,ttfd=.3333,density=.3334,moat=0,founder=0,"
              "synergy=0")
    assert r2.returncode == 2 and "milli" in r2.stderr
    # missing key
    r3 = _run(RANK, *base, "--weights", "revenue=1.0")
    assert r3.returncode == 2 and "missing weight" in r3.stderr
    # weights JSON file works
    wjson = tmp_path / "weights.json"
    wjson.write_text(json.dumps({"revenue": 0.25, "ttfd": 0.25,
                                 "density": 0.15, "moat": 0.15,
                                 "founder": 0.10, "synergy": 0.10}))
    assert _run(RANK, *base, "--weights", str(wjson)).returncode == 0


def test_rank_matrix_hand_computed_integer_milli_exact(rank_fixture):
    catalog, scores_dir, comp_dir = rank_fixture
    r = _run(RANK, str(catalog), str(scores_dir), str(comp_dir),
             "--anchor", "PRD-02")
    assert r.returncode == 0, r.stdout + r.stderr
    rows = _matrix_rows(catalog.parent / "ranking-matrix.tsv")

    # exact integer-milli composites, rendered to 3 decimals
    assert rows["PRD-01"][8] == "4.150" and rows["PRD-01"][9] == "1"
    assert rows["PRD-02"][8] == "3.950" and rows["PRD-02"][9] == "2"
    assert rows["PRD-06"][8] == "3.950" and rows["PRD-06"][9] == "3"
    assert rows["PRD-03"][8] == "2.300" and rows["PRD-03"][9] == "4"
    # tie PRD-02/PRD-06 broken by product_id asc
    # tool-banded dimensions in the matrix (s_ttfd col 3, s_density col 4)
    assert rows["PRD-01"][3] == "5" and rows["PRD-01"][4] == "5"
    assert rows["PRD-03"][3] == "1" and rows["PRD-03"][4] == "5"
    assert rows["PRD-06"][3] == "4" and rows["PRD-06"][4] == "2"
    # anchor flagged; anchor holds at K=1.10 even while ranked #2
    assert rows["PRD-02"][10] == "anchor" and rows["PRD-01"][10] == ""
    summary = json.loads((catalog.parent / "ranking-summary.json").read_text())
    assert summary["anchor"]["outcome"] == "anchor-holds"
    assert summary["anchor"]["overriders"] == []


def test_rank_anchor_override_boundary_cases(rank_fixture):
    catalog, scores_dir, comp_dir = rank_fixture
    # weights .5/.5 revenue+ttfd: challenger PRD-01 = 4500 millis, anchor
    # PRD-02 = 4000. K=1.125 puts the bar EXACTLY at 4500*1000 == 4000*1125
    # -> override fires on >=; K=1.126 is just above -> no override.
    base = [str(catalog), str(scores_dir), str(comp_dir), "--anchor",
            "PRD-02", "--weights",
            "revenue=.5,ttfd=.5,density=0,moat=0,founder=0,synergy=0"]
    r = _run(RANK, *base, "--override-factor", "1.125")
    assert r.returncode == 0, r.stdout + r.stderr
    rows = _matrix_rows(catalog.parent / "ranking-matrix.tsv")
    summary = json.loads((catalog.parent / "ranking-summary.json").read_text())
    assert rows["PRD-01"][10] == "override"
    assert summary["anchor"]["outcome"] == "overturned"
    assert summary["anchor"]["overriders"] == ["PRD-01"]

    r2 = _run(RANK, *base, "--override-factor", "1.126")
    assert r2.returncode == 0
    rows2 = _matrix_rows(catalog.parent / "ranking-matrix.tsv")
    summary2 = json.loads((catalog.parent / "ranking-summary.json").read_text())
    assert rows2["PRD-01"][10] == ""
    assert summary2["anchor"]["outcome"] == "anchor-holds"


def test_rank_override_requires_ttfd_condition(tmp_path):
    """A challenger that clears the composite bar but ships LATER than the
    anchor (s_ttfd below the anchor's) must NOT override."""
    catalog = tmp_path / "product-catalog.tsv"
    products = [("PRD-01", "Anchor Prod", "2", "8.0", "16.0"),   # s_ttfd 3
                ("PRD-02", "Slow Challenger", "5", "30.0", "60.0")]  # s_ttfd 1
    _write_tsv(catalog, CATALOG_COLUMNS, [
        catalog_row(pid, name=name, ttfd_gap_count=gc, ttfd_wk_p50=p50,
                    ttfd_wk_p90=p90)
        for pid, name, gc, p50, p90 in products])
    scores_dir = tmp_path / "scores"
    scores = {"revenue": {"PRD-01": 3, "PRD-02": 4},
              "moat": {"PRD-01": 3, "PRD-02": 3},
              "founder": {"PRD-01": 3, "PRD-02": 3},
              "synergy": {"PRD-01": 3, "PRD-02": 3}}
    for dim, vals in scores.items():
        rows = [[pid, str(s), RANK_MOD.DEFAULT_RUBRICS[dim][s], "r",
                 "competitive/%s.md#c" % pid] for pid, s in sorted(vals.items())]
        _write_tsv(scores_dir / (dim + ".tsv"),
                   ["product_id", "score", "rubric_anchor", "rationale",
                    "evidence_refs"], rows)
    comp_dir = tmp_path / "competitive"
    comp_dir.mkdir()
    for pid in ("PRD-01", "PRD-02"):
        (comp_dir / (pid + ".md")).write_text(scan_md(pid, 2, "none"))
    # revenue-only weights: challenger 4000 >= 1.10 x anchor 3000 = 3300,
    # but s_ttfd 1 < anchor's 3 -> anchor holds.
    r = _run(RANK, str(catalog), str(scores_dir), str(comp_dir),
             "--anchor", "PRD-01", "--weights",
             "revenue=1.0,ttfd=0,density=0,moat=0,founder=0,synergy=0")
    assert r.returncode == 0, r.stdout + r.stderr
    rows = _matrix_rows(tmp_path / "ranking-matrix.tsv")
    summary = json.loads((tmp_path / "ranking-summary.json").read_text())
    assert rows["PRD-02"][10] == ""
    assert summary["anchor"]["outcome"] == "anchor-holds"


def test_rank_approved_rank_carried_over_never_clobbered(rank_fixture):
    catalog, scores_dir, comp_dir = rank_fixture
    args = [str(catalog), str(scores_dir), str(comp_dir), "--anchor", "PRD-02"]
    assert _run(RANK, *args).returncode == 0
    matrix = catalog.parent / "ranking-matrix.tsv"
    # the user pins approved_rank=1 on PRD-06 at the gate
    lines = matrix.read_text().rstrip("\n").split("\n")
    for i, line in enumerate(lines):
        if line.startswith("PRD-06\t"):
            cells = line.split("\t")
            cells[-1] = "1"
            lines[i] = "\t".join(cells)
    matrix.write_text("\n".join(lines) + "\n")
    # a re-run (e.g. a Gate-P2 weight-sensitivity pass) must carry it over
    r = _run(RANK, *args)
    assert r.returncode == 0 and "carried over" in r.stdout
    rows = _matrix_rows(matrix)
    assert rows["PRD-06"][-1] == "1"
    assert rows["PRD-01"][-1] == "" and rows["PRD-02"][-1] == ""


def test_rank_double_run_byte_identical(rank_fixture):
    catalog, scores_dir, comp_dir = rank_fixture
    args = [str(catalog), str(scores_dir), str(comp_dir), "--anchor", "PRD-02"]
    matrix = catalog.parent / "ranking-matrix.tsv"
    summary = catalog.parent / "ranking-summary.json"
    assert _run(RANK, *args).returncode == 0
    first = (matrix.read_bytes(), summary.read_bytes())
    assert _run(RANK, *args).returncode == 0
    assert (matrix.read_bytes(), summary.read_bytes()) == first
    # and the built-in double-run self-check agrees
    r = _run(RANK, *args, "--self-check")
    assert r.returncode == 0 and "self-check OK" in r.stdout


def test_rank_violations_block_outputs(rank_fixture, tmp_path):
    catalog, scores_dir, comp_dir = rank_fixture
    # plant: missing scan file, unanchored score row, empty evidence_refs,
    # malformed manifest
    (comp_dir / "PRD-03.md").unlink()
    rev = scores_dir / "revenue.tsv"
    text = rev.read_text().replace(
        RANK_MOD.DEFAULT_RUBRICS["revenue"][4], "paraphrased anchor", 1)
    rev.write_text(text)
    moat = scores_dir / "moat.tsv"
    lines = moat.read_text().rstrip("\n").split("\n")
    cells = lines[1].split("\t")
    cells[-1] = ""
    lines[1] = "\t".join(cells)
    moat.write_text("\n".join(lines) + "\n")
    (comp_dir / "PRD-06.md").write_text(
        "# scan\n\n```scan-manifest\n{broken\n```\n")

    out = tmp_path / "fresh-matrix.tsv"
    summ = tmp_path / "fresh-summary.json"
    r = _run(RANK, str(catalog), str(scores_dir), str(comp_dir),
             "--anchor", "PRD-02", "--out", str(out), "--summary", str(summ))
    assert r.returncode == 1, r.stdout + r.stderr
    for tag in ("[missing-product]", "[unanchored]", "[evidence-refs]",
                "[manifest]"):
        assert tag in r.stdout, "missing %s in:\n%s" % (tag, r.stdout)
    # outputs must NOT be written on violations
    assert not out.exists() and not summ.exists()
