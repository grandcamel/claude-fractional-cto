"""Tests for the spec-gap-invest skill (validator + scenario engine).

Everything synthetic — no client-derived fixture data (see the hygiene gate
in CI). The optional signature-parity test against a private original engine
activates only when SPEC_GAP_INVEST_ORIGINAL_ENGINE points at it.
"""
from __future__ import annotations

import importlib.util
import inspect
import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = REPO_ROOT / "skills" / "spec-gap-invest" / "scripts"
GRC = SCRIPTS / "gap_register_check.py"
ENGINE = SCRIPTS / "investment_model.py"

COLUMNS = ["gap_id", "component_id", "layer", "platform", "variant",
           "status", "spec_ref", "evidence", "evidence_note", "scope_class",
           "effort_wk_p50", "effort_wk_p90", "basis", "deps",
           "maturity_items", "phase_hint", "commercial_weight"]


def _run(script: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(script), *args],
                          capture_output=True, text=True)


def _load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def grc_mod():
    return _load(GRC, "sgi_grc")


@pytest.fixture(scope="module")
def engine_mod():
    return _load(ENGINE, "sgi_engine")


# ---------------------------------------------------------------- fixtures

REGISTRY_6 = {
    "version": 1,
    "components": [
        {"id": "L1-SRC-01", "name": "Source adapters", "layer": 1,
         "platform": "core-api", "variant": "both", "status": "specced"},
        {"id": "L2-QUE-01", "name": "Job-queue fabric", "layer": 2,
         "platform": "core-api", "variant": "both", "status": "specced"},
        {"id": "L3-GRA-01", "name": "Entity graph", "layer": 3,
         "platform": "operator-app", "variant": "both", "status": "specced"},
        {"id": "L4-API-01", "name": "Usage-report exporter", "layer": 4,
         "platform": "core-api", "variant": "A", "status": "specced"},
        {"id": "L5-UIX-01", "name": "Operator console", "layer": 5,
         "platform": "operator-app", "variant": "B", "status": "specced"},
        {"id": "L7-FND-01", "name": "Descoped foundation item", "layer": 7,
         "platform": "foundation", "variant": "both", "status": "descoped",
         "descope_rationale": "synthetic descope"},
    ],
}

REGISTER_ROWS_6 = [
    # gap_id, comp, layer, platform, variant, status, spec_ref, evidence,
    # note, scope, p50, p90, basis, deps, maturity, phase, weight
    ["GAP-L1-SRC-01", "L1-SRC-01", "1", "core-api", "both", "met",
     "sections/S1.md#adapters", "acme-app:src/main.ts",
     "Adapters already ship.", "", "", "", "", "", "3", "p1", "4"],
    ["GAP-L2-QUE-01", "L2-QUE-01", "2", "core-api", "both", "partial",
     "sections/S1.md#queue", "acme-worker:src/job.ts",
     "Queue exists, retries absent.", "M", "2", "4", "analog:queue@0.5x",
     "", "1", "p1", "4"],
    ["GAP-L3-GRA-01", "L3-GRA-01", "3", "operator-app", "both", "absent",
     "sections/S2.md#graph", "absent:entity graph linkage",
     "No linkage anywhere.", "M", "3", "6", "analog:queue@1x",
     "GAP-L2-QUE-01", "2", "p2", "5"],
    ["GAP-L4-API-01", "L4-API-01", "4", "core-api", "A", "absent",
     "sections/S3.md#exporter", "absent:usage report export scheduler",
     "No export path anywhere.", "S", "1.5", "3", "analog:queue@0.3x",
     "", "2", "p2", "3"],
    ["GAP-L5-UIX-01", "L5-UIX-01", "5", "operator-app", "B", "partial",
     "sections/S3.md#console", "acme-app:src/main.ts",
     "Console shell only.", "S", "2", "4", "analog:queue@0.4x",
     "", "1", "p2", "3"],
    ["GAP-L7-FND-01", "L7-FND-01", "7", "foundation", "both", "descoped",
     "sections/S4.md#descoped", "",
     "Descoped at target scale.", "", "", "", "", "", "", "p3", "1"],
]


@pytest.fixture
def sgi_engagement(tmp_path):
    """Analysis root with engagement.toml, two mini repos, a 6-component
    registry and a clean register that covers it exactly once."""
    root = tmp_path / "analysis"
    root.mkdir()
    for repo, rel in (("acme-app", "src/main.ts"), ("acme-worker", "src/job.ts")):
        p = root / "repos" / repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("export const x = 1\n")
    (root / "engagement.toml").write_text(textwrap.dedent("""\
        client = "testco"
        seed = 777

        [[repos]]
        name = "acme-app"
        path = "repos/acme-app"

        [[repos]]
        name = "acme-worker"
        path = "repos/acme-worker"
        """))
    (root / "registry.json").write_text(json.dumps(REGISTRY_6, indent=1))
    tsv = "\t".join(COLUMNS) + "\n" + "\n".join(
        "\t".join(r) for r in REGISTER_ROWS_6) + "\n"
    (root / "register.tsv").write_text(tsv)
    return root


def _write_engine_inputs(root: Path):
    weekly = []
    for i in range(10):
        week = "2026-W%02d" % (i + 1)
        weekly.append({"repo": "acme-app", "week": week,
                       "ins": 120 + 9 * (i % 4), "dels": 40 + 5 * (i % 3),
                       "commits": 4})
        weekly.append({"repo": "acme-worker", "week": week,
                       "ins": 70 + 6 * (i % 3), "dels": 15 + 4 * (i % 2),
                       "commits": 2})
    (root / "weekly.json").write_text(json.dumps(weekly))
    (root / "items.json").write_text(json.dumps({"version": 1, "items": [
        {"id": 1, "name": "ci gate", "phase": "P1", "lever": "devops-sre",
         "effort_wk_p50": 1.0, "effort_wk_p90": 2.0},
        {"id": 2, "name": "smoke tests", "phase": "P2",
         "lever": "architecture", "effort_wk_p50": 1.5, "effort_wk_p90": 3.0},
    ]}))
    (root / "claims.json").write_text(json.dumps({"version": 1, "claims": [
        {"claim": "Structured CI gates reduce churn waste in agent-authored repos.",
         "source_chain": ["synthetic-study-a"], "status": "admitted",
         "votes": {"for": 3, "against": 0, "abstain": 0},
         "verified_where": "synthetic-panel",
         "effect_interval": {"low": 0.10, "high": 0.30,
                             "unit": "fraction-churn-waste-reduction"}},
        {"claim": "Initial agent-workflow adoption increases implementation time.",
         "source_chain": ["synthetic-study-b"], "status": "admitted",
         "votes": {"for": 2, "against": 1, "abstain": 0},
         "verified_where": "synthetic-panel",
         "effect_interval": {"low": 0.05, "high": 0.30,
                             "unit": "fraction-implementation-time-increase"}},
    ]}))


# ------------------------------------------------------- validator: self-test

def test_validator_self_test_passes():
    r = _run(GRC, "--self-test")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "SELF-TEST OK" in r.stdout


def test_clean_synthetic_register_passes(sgi_engagement):
    root = sgi_engagement
    r = _run(GRC, str(root / "register.tsv"),
             "--registry", str(root / "registry.json"),
             "--config", str(root / "engagement.toml"))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "OK:" in r.stdout and "6 components" in r.stdout


# ------------------------------------------- validator: per-violation classes

def _rows(cells_list):
    return [(i + 2, cells) for i, cells in enumerate(cells_list)]


def _mutate(base_rows, gap_id, **overrides):
    out = []
    for cells in base_rows:
        cells = list(cells)
        if cells[0] == gap_id:
            for col, val in overrides.items():
                cells[COLUMNS.index(col)] = val
        out.append(cells)
    return out


def _violations(grc_mod, cells_list, registry, root):
    repo_paths = {"acme-app": root / "repos" / "acme-app",
                  "acme-worker": root / "repos" / "acme-worker"}
    return grc_mod.check_register(_rows(cells_list), registry,
                                  header=list(COLUMNS), repo_paths=repo_paths)


def _classes(violations):
    return {v.split("]")[0].lstrip("[") for v in violations}


def test_clean_rows_have_zero_violations(grc_mod, sgi_engagement):
    v = _violations(grc_mod, REGISTER_ROWS_6, REGISTRY_6, sgi_engagement)
    assert v == []


@pytest.mark.parametrize("vclass,mutate", [
    ("schema", lambda rows: _mutate(rows, "GAP-L2-QUE-01", status="bogus")),
    ("schema", lambda rows: _mutate(rows, "GAP-L2-QUE-01", scope_class="")),  # band guard
    ("schema", lambda rows: _mutate(rows, "GAP-L2-QUE-01", deps="GAP-NOPE-01")),
    ("fk", lambda rows: rows + [["GAP-L9-XXX-99", "L9-XXX-99", "9",
                                 "core-api", "both", "absent", "s.md#x",
                                 "absent:x", "n", "S", "1", "2", "", "", "",
                                 "p1", "1"]]),
    ("coverage", lambda rows: rows + [list(rows[0])]),                        # duplicate
    ("coverage", lambda rows: rows[1:]),                                      # missing
    ("evidence-path", lambda rows: _mutate(rows, "GAP-L2-QUE-01",
                                           evidence="acme-app:src/gone.ts")),
    ("escaping", lambda rows: _mutate(rows, "GAP-L3-GRA-01",
                                      evidence="absent:graph;linkage terms")),
    ("deps-cycle", lambda rows: _mutate(
        _mutate(rows, "GAP-L2-QUE-01", deps="GAP-L3-GRA-01"),
        "GAP-L3-GRA-01", deps="GAP-L2-QUE-01")),
    ("effort-p90-lt-p50", lambda rows: _mutate(rows, "GAP-L2-QUE-01",
                                               effort_wk_p50="4",
                                               effort_wk_p90="2")),
    ("maturity-range", lambda rows: _mutate(rows, "GAP-L2-QUE-01",
                                            maturity_items="1,25")),
])
def test_planted_violation_class_caught(grc_mod, sgi_engagement, vclass, mutate):
    rows = [list(r) for r in REGISTER_ROWS_6]
    v = _violations(grc_mod, mutate(rows), REGISTRY_6, sgi_engagement)
    assert vclass in _classes(v), "expected [%s] in %s" % (vclass, v)


def test_registry_driven_enums(grc_mod, sgi_engagement):
    """Variants/phase hints/maturity range come from the registry, not code."""
    registry = dict(REGISTRY_6, variants=["ops", "dev", "both"],
                    phase_hints=["w1", "w2"], maturity_item_range=[1, 40])
    rows = [list(r) for r in REGISTER_ROWS_6]
    # existing A/B/p1/p2/p3 values are now invalid...
    v = _violations(grc_mod, rows, registry, sgi_engagement)
    assert any("variant" in x for x in v) and any("phase_hint" in x for x in v)
    # ...and item 25 is now legal
    rows = _mutate(rows, "GAP-L2-QUE-01", maturity_items="25")
    v = _violations(grc_mod, rows, registry, sgi_engagement)
    assert "maturity-range" not in _classes(v)


# ------------------------------------------------------------------- engine

def test_engine_self_test_byte_identical():
    r = _run(ENGINE, "--self-test")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "byte-identical" in r.stdout


def test_engine_public_contract_signatures_frozen(engine_mod):
    assert str(inspect.signature(engine_mod.toposort_check)) == "(tasks)"
    assert (str(inspect.signature(engine_mod.schedule))
            == "(tasks, efforts, rate_fn, start_week, streams=2, cap=260)")


ORIGINAL_ENGINE = os.environ.get("SPEC_GAP_INVEST_ORIGINAL_ENGINE", "")


@pytest.mark.skipif(not ORIGINAL_ENGINE,
                    reason="set SPEC_GAP_INVEST_ORIGINAL_ENGINE to the "
                           "original engine path to check signature parity")
def test_engine_signature_parity_with_original(engine_mod):
    orig = _load(Path(ORIGINAL_ENGINE), "sgi_engine_original")
    for fn in ("schedule", "toposort_check"):
        assert (inspect.signature(getattr(engine_mod, fn))
                == inspect.signature(getattr(orig, fn))), fn


def test_engine_schedule_and_toposort_behaviour(engine_mod):
    tasks = [
        {"id": "b", "deps": {"a"}, "priority": (1, "b")},
        {"id": "a", "deps": set(), "priority": (1, "a")},
    ]
    engine_mod.toposort_check(tasks)
    completed, makespan = engine_mod.schedule(
        tasks, {"a": 1.0, "b": 1.0}, lambda w: 1.0, 0)
    assert makespan is not None and completed["a"] < completed["b"]
    with pytest.raises(ValueError, match="cycle"):
        engine_mod.toposort_check([
            {"id": "a", "deps": {"b"}, "priority": (1, "a")},
            {"id": "b", "deps": {"a"}, "priority": (1, "b")},
        ])


# ------------------------------------------------------------ end-to-end

def test_end_to_end_pipeline(sgi_engagement):
    root = sgi_engagement
    _write_engine_inputs(root)

    # register validates against the 6-component registry
    r = _run(GRC, str(root / "register.tsv"),
             "--registry", str(root / "registry.json"),
             "--config", str(root / "engagement.toml"))
    assert r.returncode == 0, r.stdout + r.stderr

    common = ["--config", str(root / "engagement.toml"),
              "--weekly", str(root / "weekly.json"),
              "--register", str(root / "register.tsv"),
              "--items", str(root / "items.json"),
              "--sims", "60", "--horizon", "12", "--ext-horizon", "24",
              "--quiet"]

    # engine run with 2 admitted claims -> scenario-fan.json
    out1 = root / "scenario-fan.json"
    r1 = _run(ENGINE, *common, "--claims", str(root / "claims.json"),
              "--out", str(out1))
    assert r1.returncode == 0, r1.stdout + r1.stderr
    doc = json.loads(out1.read_text())
    assert not doc["confidence"]["all_placeholder"]
    assert doc["confidence"]["churn_source"] == "admitted"
    assert doc["confidence"]["dip_source"] == "admitted"
    assert doc["seed"] == 777  # seed came from engagement.toml
    # variants derived from the register's A/B tags
    assert sorted(doc["scenarios"]["no-investment"]) == ["A", "B"]
    a = doc["scenarios"]["maturity-investment"]["A"]
    assert "bull" in a and a["bull"]["placeholder"] is True  # no admitted speedup
    assert set(a["gaps_scheduled"]) == {"GAP-L2-QUE-01", "GAP-L3-GRA-01",
                                        "GAP-L4-API-01"}
    b = doc["scenarios"]["maturity-investment"]["B"]
    assert set(b["gaps_scheduled"]) == {"GAP-L2-QUE-01", "GAP-L3-GRA-01",
                                        "GAP-L5-UIX-01"}
    fan = a["cumulative_durable_loc"]
    assert len(fan["p50"]) == 12
    assert all(x <= y for x, y in zip(fan["p10"], fan["p90"]))

    # deterministic: second cold run is byte-identical
    out2 = root / "scenario-fan-2.json"
    r2 = _run(ENGINE, *common, "--claims", str(root / "claims.json"),
              "--out", str(out2))
    assert r2.returncode == 0, r2.stdout + r2.stderr
    assert out1.read_bytes() == out2.read_bytes()

    # PLACEHOLDER mode: claims file absent => degraded, labeled, still runs
    out3 = root / "scenario-fan-placeholder.json"
    r3 = _run(ENGINE, *common, "--claims", str(root / "no-claims.json"),
              "--out", str(out3))
    assert r3.returncode == 0, r3.stdout + r3.stderr
    doc3 = json.loads(out3.read_text())
    assert doc3["confidence"]["all_placeholder"] is True
    mi = doc3["scenarios"]["maturity-investment"]["A"]
    assert mi["placeholder"] is True
    assert "PLACEHOLDER" in mi["confidence_label"]
    # no-investment stays measured-baseline (no effect sizes involved)
    assert doc3["scenarios"]["no-investment"]["A"]["placeholder"] is False
