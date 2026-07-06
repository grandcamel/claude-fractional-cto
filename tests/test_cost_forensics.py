"""Tests for the cost-forensics skill: deterministic unit-economics
calculator (cost_model.py) on synthetic measurements with hand-computed
expectations. No client-derived data — synthetic acme-style fixtures only."""
from __future__ import annotations

import json
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
COST_MODEL = (PLUGIN_ROOT / "skills" / "cost-forensics" / "scripts"
              / "cost_model.py")
TEMPLATE = (PLUGIN_ROOT / "skills" / "cost-forensics" / "templates"
            / "measurements.toml.example")

# Hand-computed synthetic fixture:
#   acme-orders-db:      delta 500,000 / 1,000 units  -> 500 bytes/unit
#                        cardinality 200*50 = 10,000
#                        projected = 10,000*500*3*2   = 30,000,000
#   acme-assets-bucket:  delta 800,000 / 400 units    -> 2,000 bytes/unit
#                        cardinality 200*10 = 2,000
#                        projected = 2,000*2,000*3*2  = 24,000,000
#   totals: 54,000,000 at period 0; growth 0.10 over 2 periods
#           -> curve [54,000,000, 59,400,000, 65,340,000]
MEASUREMENTS_TOML = textwrap.dedent("""\
    [knobs]
    retention_versions = 3
    replication_factor = 2
    growth_rate_per_period = 0.1
    periods = 2

    [[sources]]
    source = "acme-orders-db"
    before_bytes = 1000000
    after_bytes = 1500000
    units_ingested = 1000

    [sources.dimensions]
    tenants = 200
    days = 50

    [[sources]]
    source = "acme-assets-bucket"
    before_bytes = 5000000
    after_bytes = 5800000
    units_ingested = 400

    [sources.dimensions]
    tenants = 200
    assets_per_tenant = 10
    """)


def run_model(meas: Path, outdir: Path, *extra: str):
    outdir.mkdir(parents=True, exist_ok=True)
    out_json = outdir / "projection.json"
    out_md = outdir / "cost-forensics.md"
    r = subprocess.run(
        [sys.executable, str(COST_MODEL), "--measurements", str(meas),
         "--out-json", str(out_json), "--out-md", str(out_md), "--quiet",
         *extra],
        capture_output=True, text=True)
    return r, out_json, out_md


@pytest.fixture
def measurements(tmp_path):
    p = tmp_path / "measurements.toml"
    p.write_text(MEASUREMENTS_TOML)
    return p


@pytest.fixture
def payload(measurements, tmp_path):
    r, out_json, _ = run_model(measurements, tmp_path / "out")
    assert r.returncode == 0, r.stderr
    return json.loads(out_json.read_text())


# ---------------------------------------------------------- unit economics

def test_bytes_per_unit_and_projection(payload):
    by_name = {s["source"]: s for s in payload["sources"]}
    assert list(by_name) == ["acme-assets-bucket", "acme-orders-db"]  # sorted

    orders = by_name["acme-orders-db"]
    assert orders["delta_bytes"] == 500000
    assert orders["bytes_per_unit"] == 500.0
    assert orders["full_cardinality"] == 10000            # 200 * 50
    assert orders["projected_bytes"] == pytest.approx(30_000_000.0)

    assets = by_name["acme-assets-bucket"]
    assert assets["bytes_per_unit"] == 2000.0
    assert assets["full_cardinality"] == 2000              # 200 * 10
    assert assets["projected_bytes"] == pytest.approx(24_000_000.0)

    assert payload["totals"]["projected_bytes"] == pytest.approx(54_000_000.0)


def test_retention_replication_multipliers(measurements, tmp_path):
    """With retention=1 and replication=1 the projection is the bare
    cardinality product; the 3x2 knobs multiply it by exactly 6."""
    neutral = tmp_path / "neutral.toml"
    neutral.write_text(MEASUREMENTS_TOML
                       .replace("retention_versions = 3",
                                "retention_versions = 1")
                       .replace("replication_factor = 2",
                                "replication_factor = 1"))
    r, out_json, _ = run_model(neutral, tmp_path / "neutral-out")
    assert r.returncode == 0, r.stderr
    base = json.loads(out_json.read_text())

    by_name = {s["source"]: s for s in base["sources"]}
    assert by_name["acme-orders-db"]["projected_bytes"] == pytest.approx(
        5_000_000.0)                                       # 10,000 * 500
    assert base["totals"]["projected_bytes"] == pytest.approx(9_000_000.0)

    r2, out_json2, _ = run_model(measurements, tmp_path / "knobbed-out")
    assert r2.returncode == 0, r2.stderr
    knobbed = json.loads(out_json2.read_text())
    assert knobbed["totals"]["projected_bytes"] == pytest.approx(
        6 * base["totals"]["projected_bytes"])             # x3 retention x2 repl


def test_growth_compounding(payload):
    curve = payload["growth_curve"]
    assert [row["period"] for row in curve] == [0, 1, 2]
    want = [54_000_000.0, 59_400_000.0, 65_340_000.0]      # 54e6 * 1.1^t
    for row, expected in zip(curve, want):
        assert row["total_bytes"] == pytest.approx(expected)
    assert payload["totals"]["projected_bytes_final_period"] == pytest.approx(
        65_340_000.0)
    # per-source growth uses the same compounding
    by_name = {s["source"]: s for s in payload["sources"]}
    assert by_name["acme-orders-db"]["projected_bytes_final_period"] == (
        pytest.approx(36_300_000.0))                       # 30e6 * 1.21


# ------------------------------------------------------------- sensitivity

def test_sensitivity_rows(payload):
    rows = payload["sensitivity"]
    # 4 knobs x (2 steps each side) with defaults --sens-pct 25 --sens-steps 2
    assert len(rows) == 16

    def row(knob, off):
        matches = [r for r in rows
                   if r["knob"] == knob and r["offset_pct"] == off]
        assert len(matches) == 1, f"row {knob} {off} missing/duplicated"
        return matches[0]

    # retention 3 -> 3.75: total_final = 65,340,000 * 3.75/3 = 81,675,000
    r = row("retention_versions", 25.0)
    assert r["value"] == pytest.approx(3.75)
    assert r["total_bytes_final_period"] == pytest.approx(81_675_000.0)
    assert r["delta_pct_vs_baseline"] == pytest.approx(25.0)

    # replication 2 -> 1.0: total_final halves to 32,670,000
    r = row("replication_factor", -50.0)
    assert r["value"] == pytest.approx(1.0)
    assert r["total_bytes_final_period"] == pytest.approx(32_670_000.0)

    # growth 0.10 -> 0.15: 54e6 * 1.15^2 = 71,415,000
    r = row("growth_rate_per_period", 50.0)
    assert r["value"] == pytest.approx(0.15)
    assert r["total_bytes_final_period"] == pytest.approx(71_415_000.0)

    # periods 2 -> 3.0: 54e6 * 1.1^3
    r = row("periods", 50.0)
    assert r["value"] == pytest.approx(3.0)
    assert r["total_bytes_final_period"] == pytest.approx(
        54_000_000.0 * 1.1 ** 3)

    # the headline range brackets the baseline
    t = payload["totals"]
    assert (t["sensitivity_min_final"]
            <= t["projected_bytes_final_period"]
            <= t["sensitivity_max_final"])


# ------------------------------------------------------------- determinism

def test_deterministic_double_run(measurements, tmp_path):
    r1, json1, md1 = run_model(measurements, tmp_path / "run1")
    r2, json2, md2 = run_model(measurements, tmp_path / "run2")
    assert r1.returncode == 0 and r2.returncode == 0
    assert json1.read_bytes() == json2.read_bytes()
    assert md1.read_bytes() == md2.read_bytes()


def test_self_test_exits_zero():
    r = subprocess.run([sys.executable, str(COST_MODEL), "--self-test"],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "OK" in r.stdout


# ------------------------------------------------------------- input guard

def test_malformed_missing_field_rejected(tmp_path):
    bad = tmp_path / "bad.toml"
    bad.write_text(MEASUREMENTS_TOML.replace("units_ingested = 1000\n", ""))
    r, *_ = run_model(bad, tmp_path / "out")
    assert r.returncode == 2
    assert "units_ingested" in r.stderr
    assert "acme-orders-db" in r.stderr


def test_malformed_nonpositive_delta_rejected(tmp_path):
    bad = tmp_path / "bad.toml"
    bad.write_text(MEASUREMENTS_TOML.replace("after_bytes = 1500000",
                                             "after_bytes = 1000000"))
    r, *_ = run_model(bad, tmp_path / "out")
    assert r.returncode == 2
    assert "after_bytes" in r.stderr


def test_malformed_unknown_knob_rejected(tmp_path):
    bad = tmp_path / "bad.toml"
    bad.write_text(MEASUREMENTS_TOML.replace("retention_versions",
                                             "retention_verions"))
    r, *_ = run_model(bad, tmp_path / "out")
    assert r.returncode == 2
    assert "unknown knob" in r.stderr


# ----------------------------------------------------------- formats & docs

def test_json_measurements_match_toml(measurements, tmp_path):
    import tomllib
    data = tomllib.loads(MEASUREMENTS_TOML)
    as_json = tmp_path / "measurements.json"
    as_json.write_text(json.dumps(data))

    r1, json1, _ = run_model(measurements, tmp_path / "from-toml")
    r2, json2, _ = run_model(as_json, tmp_path / "from-json")
    assert r1.returncode == 0 and r2.returncode == 0
    p1, p2 = json.loads(json1.read_text()), json.loads(json2.read_text())
    assert p1["totals"] == p2["totals"]
    assert p1["sources"] == p2["sources"]
    assert p1["sensitivity"] == p2["sensitivity"]


def test_shipped_template_is_valid(tmp_path):
    r, out_json, _ = run_model(TEMPLATE, tmp_path / "out")
    assert r.returncode == 0, r.stderr
    payload = json.loads(out_json.read_text())
    assert payload["totals"]["projected_bytes"] > 0


def test_report_separates_measured_from_extrapolated(measurements, tmp_path):
    r, _, out_md = run_model(measurements, tmp_path / "out")
    assert r.returncode == 0, r.stderr
    md = out_md.read_text()
    assert "MEASURED" in md and "EXTRAPOLATED" in md
    assert md.index("MEASURED") < md.index("EXTRAPOLATED")
    assert "Sensitivity" in md
    # both sources and the headline totals appear in the report
    assert "acme-orders-db" in md and "acme-assets-bucket" in md
    assert "54,000,000" in md and "65,340,000" in md
