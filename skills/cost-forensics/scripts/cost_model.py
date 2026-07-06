#!/usr/bin/env python3
"""cost_model.py — deterministic unit-economics calculator for the
cost-forensics skill (stdlib-only; NO network and NO database access —
every measurement is an INPUT, collected beforehand with the read-only
snippets in references/measurement-snippets.md).

Implements steps 3-4 of the cost-forensics method (references/method.md):
given bounded-ingest DELTA measurements per source (snapshot -> ONE
controlled ingest of a known unit count -> snapshot), derive bytes-per-unit
and extrapolate to full cardinality with explicit sensitivity knobs.

Inputs:
  --measurements  TOML or JSON file (chosen by extension; `.example` copies
                  of either are accepted). Shape (TOML shown):

      [knobs]                        # all optional; defaults shown
      retention_versions = 1         # versions retained per object (>= 1)
      replication_factor = 1         # independent storage copies (>= 1)
      growth_rate_per_period = 0.0   # compounding growth per period (>= -1)
      periods = 0                    # projection horizon (integer >= 0)

      [[sources]]
      source = "acme-orders-db"      # unique label per measured source
      before_bytes = 1000000         # snapshot BEFORE the bounded ingest
      after_bytes  = 1500000         # snapshot AFTER (must exceed before)
      units_ingested = 1000          # units pushed through the write path
      [sources.dimensions]           # cardinalities to extrapolate to
      tenants = 200
      days = 50

  --config  optional engagement.toml — only the client slug is used (report
            header). Omitting it never blocks a run.

Model (per source):
  bytes_per_unit = (after_bytes - before_bytes) / units_ingested
  projected      = PRODUCT(dimension cardinalities) * bytes_per_unit
                   * retention_versions * replication_factor
  growth curve   = total projected * (1 + growth_rate_per_period) ** t
                   for t = 0..periods
Sensitivity: each knob varied one-at-a-time by +/- (--sens-pct * 1..
--sens-steps) percent of its baseline value, reporting the TOTAL at the
final period per variation. Every projection this tool emits carries the
resulting min..max sensitivity range.

Outputs: projection.json (sort_keys, rounded floats, no wall clock — two
runs over the same inputs are byte-identical) and cost-forensics.md (the
report table; MEASURED and EXTRAPOLATED sections are kept separate).

Usage:
  python3 cost_model.py --measurements measurements.toml
      [--config engagement.toml] [--out-json projection.json]
      [--out-md cost-forensics.md] [--sens-pct 25] [--sens-steps 2]
      [--quiet]
  python3 cost_model.py --self-test
Exit codes: 0 ok; 1 self-test failure; 2 input-contract violation.
"""
from __future__ import annotations

import argparse
import json
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "lib"))
from engagement_config import ConfigError, load_config  # noqa: E402

# ------------------------------------------------------------------ contract

KNOB_DEFAULTS = {
    "retention_versions": 1,
    "replication_factor": 1,
    "growth_rate_per_period": 0.0,
    "periods": 0,
}
DEFAULT_SENS_PCT = 25.0
DEFAULT_SENS_STEPS = 2


class MeasurementError(ValueError):
    """Raised for a missing or structurally invalid measurements file."""


def _num(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _product(vals) -> int:
    out = 1
    for v in vals:
        out *= v
    return out


# ------------------------------------------------------------------- loading

def load_measurements(path: Path) -> tuple[list[dict], dict]:
    if not path.is_file():
        raise MeasurementError(f"measurements file not found: {path}")
    name = path.name.lower()
    if name.endswith((".toml", ".toml.example")):
        with open(path, "rb") as fh:
            try:
                raw = tomllib.load(fh)
            except tomllib.TOMLDecodeError as e:
                raise MeasurementError(f"invalid TOML in {path}: {e}") from e
    elif name.endswith((".json", ".json.example")):
        try:
            raw = json.loads(path.read_text())
        except json.JSONDecodeError as e:
            raise MeasurementError(f"invalid JSON in {path}: {e}") from e
    else:
        raise MeasurementError(
            f"measurements must be a .toml or .json file, got: {path.name}")
    return validate_measurements(raw)


def validate_measurements(raw) -> tuple[list[dict], dict]:
    """Validate + normalize. Returns (sources sorted by name, knobs with
    defaults applied). Raises MeasurementError with an actionable message."""
    if not isinstance(raw, dict):
        raise MeasurementError("measurements root must be a table/object")

    knobs_raw = raw.get("knobs", {})
    if not isinstance(knobs_raw, dict):
        raise MeasurementError("'knobs' must be a table/object")
    unknown = sorted(set(knobs_raw) - set(KNOB_DEFAULTS))
    if unknown:
        raise MeasurementError(
            f"unknown knob(s) {unknown}; allowed: {sorted(KNOB_DEFAULTS)}")
    knobs = dict(KNOB_DEFAULTS)
    knobs.update(knobs_raw)
    for k in ("retention_versions", "replication_factor"):
        if not _num(knobs[k]) or knobs[k] < 1:
            raise MeasurementError(
                f"knob {k} must be a number >= 1, got {knobs[k]!r}")
    g = knobs["growth_rate_per_period"]
    if not _num(g) or g < -1:
        raise MeasurementError(
            f"knob growth_rate_per_period must be a number >= -1, got {g!r}")
    p = knobs["periods"]
    if isinstance(p, bool) or not isinstance(p, int) or p < 0:
        raise MeasurementError(
            f"knob periods must be an integer >= 0, got {p!r}")

    sources_raw = raw.get("sources")
    if not isinstance(sources_raw, list) or not sources_raw:
        raise MeasurementError(
            "measurements need at least one [[sources]] entry")
    seen: set[str] = set()
    sources: list[dict] = []
    for i, s in enumerate(sources_raw):
        ctx = f"[[sources]] entry #{i + 1}"
        if not isinstance(s, dict):
            raise MeasurementError(f"{ctx} must be a table/object")
        label = s.get("source")
        if not isinstance(label, str) or not label.strip():
            raise MeasurementError(f"{ctx}: 'source' must be a non-empty string")
        ctx = f"source {label!r}"
        if label in seen:
            raise MeasurementError(f"duplicate source name: {label!r}")
        seen.add(label)
        for fld in ("before_bytes", "after_bytes", "units_ingested"):
            if fld not in s:
                raise MeasurementError(f"{ctx}: missing required field {fld!r}")
            if not _num(s[fld]):
                raise MeasurementError(
                    f"{ctx}: {fld} must be a number, got {s[fld]!r}")
        before, after, units = (s["before_bytes"], s["after_bytes"],
                                s["units_ingested"])
        if before < 0:
            raise MeasurementError(f"{ctx}: before_bytes must be >= 0")
        if after <= before:
            raise MeasurementError(
                f"{ctx}: after_bytes ({after}) must exceed before_bytes "
                f"({before}) — a bounded ingest with no positive delta yields "
                f"no bytes-per-unit; re-measure (see references/method.md, "
                f"step 3)")
        if units <= 0:
            raise MeasurementError(f"{ctx}: units_ingested must be > 0")
        dims = s.get("dimensions")
        if not isinstance(dims, dict) or not dims:
            raise MeasurementError(
                f"{ctx}: needs a non-empty 'dimensions' table of "
                f"{{name: cardinality}}")
        for dname in sorted(dims):
            card = dims[dname]
            if isinstance(card, bool) or not isinstance(card, int) or card < 1:
                raise MeasurementError(
                    f"{ctx}: dimension {dname!r} cardinality must be an "
                    f"integer >= 1, got {card!r}")
        sources.append({
            "source": label,
            "before_bytes": before,
            "after_bytes": after,
            "units_ingested": units,
            "dimensions": {k: dims[k] for k in sorted(dims)},
        })
    sources.sort(key=lambda s: s["source"])
    return sources, knobs


# ------------------------------------------------------------------- engine

def _clamp_knob(knob: str, value: float) -> float:
    if knob in ("retention_versions", "replication_factor", "periods"):
        return max(value, 0.0)
    return max(value, -1.0)  # growth_rate_per_period


def _total_final(per: list[dict], knobs: dict) -> float:
    base = sum(p["full_cardinality"] * p["bytes_per_unit"] for p in per)
    return (base * knobs["retention_versions"] * knobs["replication_factor"]
            * (1 + knobs["growth_rate_per_period"]) ** knobs["periods"])


def compute(sources: list[dict], knobs: dict, sens_pct: float,
            sens_steps: int, meas_name: str) -> dict:
    """Pure arithmetic — deterministic by construction (no RNG, no clock)."""
    ret, rep = knobs["retention_versions"], knobs["replication_factor"]
    g, periods = knobs["growth_rate_per_period"], knobs["periods"]

    per = []
    for s in sources:
        delta = s["after_bytes"] - s["before_bytes"]
        bpu = delta / s["units_ingested"]
        card = _product(s["dimensions"].values())
        proj0 = card * bpu * ret * rep
        per.append({
            **s,
            "delta_bytes": delta,
            "bytes_per_unit": bpu,
            "full_cardinality": card,
            "projected_bytes": proj0,
            "projected_bytes_final_period": proj0 * (1 + g) ** periods,
        })

    total0 = sum(p["projected_bytes"] for p in per)
    total_final = total0 * (1 + g) ** periods
    curve = [{"period": t, "total_bytes": total0 * (1 + g) ** t}
             for t in range(periods + 1)]

    rows = []
    for knob in sorted(KNOB_DEFAULTS):
        base_v = knobs[knob]
        for step in range(-sens_steps, sens_steps + 1):
            if step == 0:
                continue
            offset = step * sens_pct
            value = _clamp_knob(knob, base_v * (1 + offset / 100.0))
            varied = dict(knobs)
            varied[knob] = value
            t_final = _total_final(per, varied)
            rows.append({
                "knob": knob,
                "offset_pct": float(offset),
                "value": value,
                "total_bytes_final_period": t_final,
                "delta_pct_vs_baseline":
                    ((t_final / total_final - 1) * 100.0) if total_final else 0.0,
            })
    sens_totals = [r["total_bytes_final_period"] for r in rows]

    return {
        "version": 1,
        "measurements_file": meas_name,
        "knobs": dict(knobs),
        "sensitivity_config": {"pct": float(sens_pct), "steps": int(sens_steps)},
        "sources": per,
        "totals": {
            "projected_bytes": total0,
            "projected_bytes_final_period": total_final,
            "sensitivity_min_final": min(sens_totals) if sens_totals else total_final,
            "sensitivity_max_final": max(sens_totals) if sens_totals else total_final,
        },
        "growth_curve": curve,
        "sensitivity": rows,
    }


# ------------------------------------------------------------------- output

def _rounded(x):
    if isinstance(x, float):
        return round(x, 6)
    if isinstance(x, dict):
        return {k: _rounded(v) for k, v in x.items()}
    if isinstance(x, list):
        return [_rounded(v) for v in x]
    return x


def dump_json(payload: dict) -> str:
    return json.dumps(_rounded(payload), sort_keys=True, indent=2) + "\n"


def _human(n: float) -> str:
    v = float(n)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB", "PiB"):
        if abs(v) < 1024 or unit == "PiB":
            return f"{v:,.2f} {unit}"
        v /= 1024
    return f"{v:,.2f} PiB"  # unreachable; keeps type checkers calm


def _b(n: float) -> str:
    return f"{n:,.0f}"


def render_markdown(payload: dict, client: str) -> str:
    k = payload["knobs"]
    t = payload["totals"]
    periods = k["periods"]
    L: list[str] = []
    L.append(f"# Cost forensics — {client or 'engagement'} — "
             f"unit-economics projection")
    L.append("")
    L.append(f"Measurements: `{payload['measurements_file']}` — deterministic "
             f"output of `cost_model.py` (no wall clock; reruns over the same "
             f"inputs are byte-identical).")
    L.append("")
    L.append(f"Knobs: retention_versions={k['retention_versions']}, "
             f"replication_factor={k['replication_factor']}, "
             f"growth_rate_per_period={k['growth_rate_per_period']}, "
             f"periods={periods}")
    L.append("")

    L.append("## MEASURED — bounded-ingest deltas")
    L.append("")
    L.append("One controlled ingest per source (snapshot → ingest → snapshot); "
             "raw snapshot outputs live in the audit appendix.")
    L.append("")
    L.append("| source | before (bytes) | after (bytes) | delta (bytes) "
             "| units ingested | bytes/unit |")
    L.append("|---|---:|---:|---:|---:|---:|")
    for s in payload["sources"]:
        L.append(f"| {s['source']} | {_b(s['before_bytes'])} "
                 f"| {_b(s['after_bytes'])} | {_b(s['delta_bytes'])} "
                 f"| {_b(s['units_ingested'])} | {s['bytes_per_unit']:,.2f} |")
    L.append("")

    L.append("## EXTRAPOLATED — full-cardinality projection")
    L.append("")
    L.append("`projected = Π(cardinalities) × bytes/unit × retention × "
             "replication` — a formula, not a measurement.")
    L.append("")
    L.append("| source | dimensions | cardinality | bytes/unit | projected "
             "(period 0) | human |")
    L.append("|---|---|---:|---:|---:|---:|")
    for s in payload["sources"]:
        dims = " × ".join(f"{n}={c}" for n, c in s["dimensions"].items())
        L.append(f"| {s['source']} | {dims} | {_b(s['full_cardinality'])} "
                 f"| {s['bytes_per_unit']:,.2f} | {_b(s['projected_bytes'])} "
                 f"| {_human(s['projected_bytes'])} |")
    L.append(f"| **total** | | | | **{_b(t['projected_bytes'])}** "
             f"| **{_human(t['projected_bytes'])}** |")
    L.append("")

    L.append(f"## EXTRAPOLATED — growth curve ({periods} period(s), "
             f"rate {k['growth_rate_per_period']})")
    L.append("")
    L.append("| period | total (bytes) | human |")
    L.append("|---:|---:|---:|")
    for row in payload["growth_curve"]:
        L.append(f"| {row['period']} | {_b(row['total_bytes'])} "
                 f"| {_human(row['total_bytes'])} |")
    L.append("")

    sc = payload["sensitivity_config"]
    L.append(f"## Sensitivity — total at final period "
             f"(each knob ±{sc['pct']:g}% × 1..{sc['steps']} step(s), "
             f"one at a time)")
    L.append("")
    L.append(f"Headline: **{_human(t['projected_bytes_final_period'])}** "
             f"({_b(t['projected_bytes_final_period'])} bytes), sensitivity "
             f"range **{_human(t['sensitivity_min_final'])} .. "
             f"{_human(t['sensitivity_max_final'])}**.")
    L.append("")
    L.append("| knob | offset | value | total at final period | vs baseline |")
    L.append("|---|---:|---:|---:|---:|")
    for r in payload["sensitivity"]:
        L.append(f"| {r['knob']} | {r['offset_pct']:+g}% | {r['value']:g} "
                 f"| {_b(r['total_bytes_final_period'])} "
                 f"| {r['delta_pct_vs_baseline']:+.2f}% |")
    L.append("")
    L.append("> Reporting rules (references/method.md, step 5): only the "
             "MEASURED table is backed by raw snapshot outputs; everything "
             "below it is EXTRAPOLATED and must be quoted with the "
             "sensitivity range above — never as a bare point estimate.")
    L.append("")
    return "\n".join(L)


# ----------------------------------------------------------------- self-test

_SELFTEST_TOML = """\
[knobs]
retention_versions = 2
replication_factor = 3
growth_rate_per_period = 0.5
periods = 2

[[sources]]
source = "selftest-db"
before_bytes = 1000
after_bytes = 2000
units_ingested = 10

[sources.dimensions]
a = 5
b = 4
"""


def _expect(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)


def self_test() -> int:
    """Hand-computed synthetic arithmetic:
      bytes/unit = (2000-1000)/10 = 100
      cardinality = 5*4 = 20
      projected(period 0) = 20*100 * retention 2 * replication 3 = 12000
      growth 0.5 over 2 periods -> [12000, 18000, 27000]
      sensitivity (pct 25, steps 2):
        retention +25%  -> 2.5  -> 20*100*2.5*3 * 1.5^2   = 33750
        replication -25%-> 2.25 -> 20*100*2*2.25 * 1.5^2  = 20250
        growth -50%     -> 0.25 -> 12000 * 1.25^2         = 18750
        periods +50%    -> 3.0  -> 12000 * 1.5^3          = 40500
    """
    import tempfile
    try:
        raw = tomllib.loads(_SELFTEST_TOML)
        sources, knobs = validate_measurements(raw)
        payload = compute(sources, knobs, 25.0, 2, "selftest.toml")

        s0 = payload["sources"][0]
        _expect(s0["bytes_per_unit"] == 100.0, "bytes_per_unit != 100")
        _expect(s0["full_cardinality"] == 20, "cardinality != 20")
        _expect(s0["projected_bytes"] == 12000.0, "projection != 12000")
        curve = [round(r["total_bytes"], 6) for r in payload["growth_curve"]]
        _expect(curve == [12000.0, 18000.0, 27000.0],
                f"growth curve mismatch: {curve}")
        _expect(round(payload["totals"]["projected_bytes_final_period"], 6)
                == 27000.0, "final total != 27000")

        def row(knob: str, off: float) -> dict:
            for r in payload["sensitivity"]:
                if r["knob"] == knob and r["offset_pct"] == off:
                    return r
            raise AssertionError(f"missing sensitivity row {knob} {off}")

        for knob, off, want in (
                ("retention_versions", 25.0, 33750.0),
                ("replication_factor", -25.0, 20250.0),
                ("growth_rate_per_period", -50.0, 18750.0),
                ("periods", 50.0, 40500.0)):
            got = row(knob, off)["total_bytes_final_period"]
            _expect(abs(got - want) < 1e-6,
                    f"sensitivity {knob} {off:+}%: got {got}, want {want}")
        _expect(len(payload["sensitivity"]) == 16, "expected 16 sens rows")

        # determinism: two fresh computations serialize byte-identically
        payload2 = compute(*validate_measurements(tomllib.loads(_SELFTEST_TOML)),
                           25.0, 2, "selftest.toml")
        _expect(dump_json(payload) == dump_json(payload2),
                "double run not byte-identical (json)")
        _expect(render_markdown(payload, "acme")
                == render_markdown(payload2, "acme"),
                "double run not byte-identical (md)")

        # TOML and JSON loaders agree on the same data
        with tempfile.TemporaryDirectory() as td:
            tp, jp = Path(td) / "m.toml", Path(td) / "m.json"
            tp.write_text(_SELFTEST_TOML)
            jp.write_text(json.dumps(raw))
            _expect(load_measurements(tp) == load_measurements(jp),
                    "TOML and JSON loaders disagree")

        # malformed input is rejected, never silently computed
        bad = tomllib.loads(_SELFTEST_TOML)
        bad["sources"][0]["after_bytes"] = 1000  # delta == 0
        try:
            validate_measurements(bad)
            raise AssertionError("nonpositive delta was not rejected")
        except MeasurementError:
            pass
    except AssertionError as e:
        print(f"self-test: FAIL: {e}", file=sys.stderr)
        return 1
    print("self-test: OK (unit economics, projection, growth, sensitivity, "
          "determinism, loader parity, rejection)")
    return 0


# --------------------------------------------------------------------- main

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Deterministic unit-economics calculator: bounded-ingest "
                    "deltas in, full-cardinality projection + sensitivity out. "
                    "No network or database access.")
    ap.add_argument("--measurements", help="measurements .toml or .json")
    ap.add_argument("--config", help="optional engagement.toml (client slug "
                                     "for the report header)")
    ap.add_argument("--out-json", default="projection.json")
    ap.add_argument("--out-md", default="cost-forensics.md")
    ap.add_argument("--sens-pct", type=float, default=DEFAULT_SENS_PCT,
                    help="sensitivity step size in percent (default 25)")
    ap.add_argument("--sens-steps", type=int, default=DEFAULT_SENS_STEPS,
                    help="sensitivity steps each side (default 2)")
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args(argv)

    if args.self_test:
        return self_test()
    if not args.measurements:
        ap.error("--measurements is required (or use --self-test)")
    if args.sens_pct <= 0:
        ap.error("--sens-pct must be > 0")
    if args.sens_steps < 1:
        ap.error("--sens-steps must be >= 1")

    client = ""
    try:
        if args.config:
            client = load_config(args.config).client
        meas_path = Path(args.measurements)
        sources, knobs = load_measurements(meas_path)
    except (MeasurementError, ConfigError) as e:
        print(f"cost_model: ERROR: {e}", file=sys.stderr)
        return 2

    payload = compute(sources, knobs, args.sens_pct, args.sens_steps,
                      meas_path.name)
    Path(args.out_json).write_text(dump_json(payload))
    Path(args.out_md).write_text(render_markdown(payload, client))

    if not args.quiet:
        t = payload["totals"]
        print(f"cost_model: {len(sources)} source(s); total projected "
              f"{_human(t['projected_bytes'])} at period 0, "
              f"{_human(t['projected_bytes_final_period'])} after "
              f"{knobs['periods']} period(s); sensitivity "
              f"{_human(t['sensitivity_min_final'])} .. "
              f"{_human(t['sensitivity_max_final'])}")
        print(f"cost_model: wrote {args.out_json} and {args.out_md}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
