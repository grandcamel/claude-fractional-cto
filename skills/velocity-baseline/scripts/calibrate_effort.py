#!/usr/bin/env python3
"""Effort calibration: derive a durable-LOC-per-week effort unit from named
reference subsystems, fit XS-XL effort bands, and blind-price a holdout.

Mechanism (engagement-agnostic; the reference subsystems themselves are
engagement content and live in a --references TOML file, never in this repo):

  durable_loc    lines in tracked source files under the reference's globs at
                 the checked-out tree (every on-disk tracked line is a blame
                 survivor by definition; same is_source/is_generated filter as
                 velocity_baseline.py).
  active_weeks   ISO weeks with >=2 commits touching the globs on the
                 canonical ref, placeholder-cutoff commits excluded. Falls
                 back to >=1-commit weeks when the >=2 rule keeps fewer than
                 2 weeks or under 80% of the subsystem's commits
                 (trickle-built subsystems).
  weeks_used     known_weeks from the references file when supplied (ground
                 truth), else measured active_weeks.
  rate           durable_loc / weeks_used  (throughput at the repo's measured
                 DDR — survival already netted out).
  unit           median rate over the NON-held-out (fitting) references.
  bands XS-XL    durable-LOC ranges with break points fitted from quantiles
                 of the fitting references' durable_loc, converted to effort
                 weeks via the unit.
  holdout        every reference marked holdout = true is excluded from the
                 unit median AND from band fitting, then blind-priced:
                 predicted = durable_loc / unit; error factor =
                 max(predicted/actual, actual/predicted). The published
                 holdout error is the max over holdouts.
  widening rule  holdout error > 2x  =>  keep p50 estimates, set
                 p90 = p50 x error-ceiling (the holdout error rounded up).
                 Emitted as a machine-readable decision for the downstream
                 estimator.

References TOML schema (see templates/references.toml.example):
  [[reference]]
  name = "billing-core"      # unique
  repo = "acme-app"          # must exist in engagement.toml
  globs = ["src/billing/**"] # fnmatch globs over tracked paths
  spec_side = true           # optional: scoped from a written spec
  holdout = false            # >=1 reference must be true
  known_weeks = 6.0          # optional ground-truth calendar weeks

Outputs (deterministic; two runs on the same tree are byte-identical):
  <out>/calibration.json
  <out>/reference-subsystems.md
If <out>/results.json (from velocity_baseline.py assemble) exists, each row is
annotated with the repo DDR and a floor-normalized rate
(rate * floor_ddr / repo_ddr) for the waste-reduction scenario hook.
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import math
import subprocess
import sys
import tomllib
from collections import Counter
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "lib"))
from engagement_config import Config, Repo, load_config  # noqa: E402

MIN_WEEKS = 2          # the >=2-commit rule must keep at least this many weeks
MIN_COVERAGE = 0.80    # ... and at least this share of the subsystem's commits
WIDEN_THRESHOLD = 2.0  # holdout error factor beyond which p90 is widened
BAND_LABELS = ["XS", "S", "M", "L", "XL"]
BAND_QUANTILES = (0.2, 0.4, 0.6, 0.8)


def iso_week(d: date) -> str:
    y, w, _ = d.isocalendar()
    return f"{y}-W{w:02d}"


def git(repo_path: Path, *args: str) -> str:
    out = subprocess.run(["git", "-C", str(repo_path), *args],
                         capture_output=True, text=True)
    if out.returncode != 0:
        raise RuntimeError(f"git {' '.join(args[:3])} ... failed in "
                           f"{repo_path}: {out.stderr.strip()}")
    return out.stdout


def match_globs(path: str, globs: list[str]) -> bool:
    p = path.lstrip("./")
    return any(fnmatch.fnmatch(p, g) or fnmatch.fnmatch("/" + p, g)
               for g in globs)


def median(xs: list[float]) -> float:
    s = sorted(xs)
    n = len(s)
    return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2


def quantile(xs: list[float], q: float) -> float:
    """Linear-interpolation quantile over a sorted copy (deterministic)."""
    s = sorted(xs)
    if not s:
        raise ValueError("quantile of empty list")
    pos = q * (len(s) - 1)
    lo = int(math.floor(pos))
    hi = min(lo + 1, len(s) - 1)
    frac = pos - lo
    return s[lo] + (s[hi] - s[lo]) * frac


def round_sig(x: float, sig: int = 2) -> float:
    if x <= 0:
        return x
    exp = math.floor(math.log10(x))
    f = 10 ** (exp - sig + 1)
    return round(round(x / f) * f, 6)


def measure(cfg: Config, repo: Repo, globs: list[str]) -> dict:
    """Durable LOC + active author-weeks for one reference subsystem."""
    tracked = [f for f in git(repo.path, "ls-files").splitlines() if f]
    files = sorted(f for f in tracked
                   if cfg.is_source(f) and match_globs(f, globs))
    loc = 0
    for f in files:
        p = repo.path / f
        if p.is_file():
            with open(p, "rb") as fh:
                loc += sum(1 for _ in fh)

    log = git(repo.path, "log", *cfg.log_range_args(repo),
              "--pretty=@%aI%x09%cI", "--name-only")
    per_week: Counter = Counter()
    week, touched = None, False
    for line in log.splitlines():
        if line.startswith("@"):
            if week is not None and touched:
                per_week[week] += 1
            dates = line[1:].split("\t")
            iso = dates[0] if cfg.date_field == "author" else dates[-1]
            d = datetime.fromisoformat(iso).date()
            week = None if cfg.is_placeholder(d.isoformat()) else iso_week(d)
            touched = False
        elif week is not None and line.strip():
            if match_globs(line.strip(), globs):
                touched = True
    if week is not None and touched:
        per_week[week] += 1

    total = sum(per_week.values())
    dense = {w: n for w, n in per_week.items() if n >= 2}
    if (len(dense) >= MIN_WEEKS and total
            and sum(dense.values()) / total >= MIN_COVERAGE):
        rule, weeks = ">=2 commits/week", sorted(dense)
    else:
        rule, weeks = ">=1 commit/week (fallback)", sorted(per_week)
    return {"n_files": len(files), "durable_loc": loc, "commits": total,
            "active_weeks": len(weeks), "week_rule": rule,
            "week_span": f"{weeks[0]}..{weeks[-1]}" if weeks else "",
            "weekly_commits": dict(sorted(per_week.items()))}


def load_references(path: Path) -> list[dict]:
    with open(path, "rb") as fh:
        raw = tomllib.load(fh)
    refs = raw.get("reference") or []
    if not refs:
        raise ValueError(f"{path} has no [[reference]] entries")
    seen = set()
    out = []
    for r in refs:
        for key in ("name", "repo", "globs"):
            if key not in r:
                raise ValueError(f"[[reference]] entry missing {key!r}: {r}")
        if r["name"] in seen:
            raise ValueError(f"duplicate reference name {r['name']!r}")
        seen.add(r["name"])
        out.append({"name": r["name"], "repo": r["repo"],
                    "globs": list(r["globs"]),
                    "spec_side": bool(r.get("spec_side", False)),
                    "holdout": bool(r.get("holdout", False)),
                    "known_weeks": (float(r["known_weeks"])
                                    if "known_weeks" in r else None)})
    return out


def fit_bands(fitting: list[dict], unit: float) -> dict:
    locs = [r["durable_loc"] for r in fitting]
    breaks: list[float] = []
    for q in BAND_QUANTILES:
        v = round_sig(quantile(locs, q))
        if v > (breaks[-1] if breaks else 0):
            breaks.append(v)
    bands = {}
    lo = 0.0
    edges = breaks + [None]
    for label, hi in zip(BAND_LABELS, edges):
        members = [r["name"] for r in fitting
                   if r["durable_loc"] >= lo
                   and (hi is None or r["durable_loc"] < hi)]
        bands[label] = {
            "durable_loc_min": lo,
            "durable_loc_max": hi,
            "effort_wk": [round(lo / unit, 2),
                          round(hi / unit, 2) if hi is not None else None],
            "fitting_references": members,
        }
        if hi is None:
            break
        lo = hi
    return bands


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--config", help="path to engagement.toml")
    ap.add_argument("--references", required=True,
                    help="reference-subsystems TOML "
                         "(see templates/references.toml.example)")
    ap.add_argument("--out", help="output dir "
                                  "(default <root>/<dirs.tools>/velocity)")
    ap.add_argument("--floor-ddr", type=float, default=0.85,
                    help="waste floor used for floor-normalized rates "
                         "(default 0.85 = 15%% waste)")
    args = ap.parse_args(argv)

    try:
        cfg = load_config(args.config)
        refs = load_references(Path(args.references))
    except ValueError as e:
        print(f"FATAL: {e}", file=sys.stderr)
        return 1

    out = (Path(args.out) if args.out
           else cfg.root / cfg.dirs.get("tools", "docs/tools") / "velocity")
    out.mkdir(parents=True, exist_ok=True)

    fitting_refs = [r for r in refs if not r["holdout"]]
    holdout_refs = [r for r in refs if r["holdout"]]
    if len(holdout_refs) < 1:
        print("FATAL: mark at least one [[reference]] holdout = true — the "
              "blind-pricing check is mandatory before the unit is used for "
              "estimation", file=sys.stderr)
        return 1
    if len(fitting_refs) < 2:
        print("FATAL: need at least 2 non-held-out references to fit a unit",
              file=sys.stderr)
        return 1

    # optional DDR context from a prior velocity_baseline.py assemble run
    repo_ddr = {}
    results_path = out / "results.json"
    if results_path.is_file():
        vres = json.loads(results_path.read_text())
        for name, r in vres.get("repos", {}).items():
            if r.get("durable_delivery_rate"):
                repo_ddr[name] = r["durable_delivery_rate"]

    rows = []
    for ref in refs:
        try:
            repo = cfg.repo(ref["repo"])
            m = measure(cfg, repo, ref["globs"])
        except (ValueError, RuntimeError) as e:
            print(f"FATAL: reference {ref['name']!r}: {e}", file=sys.stderr)
            return 1
        if not m["durable_loc"] or not m["active_weeks"]:
            print(f"FATAL: reference {ref['name']!r} measured empty "
                  f"(loc={m['durable_loc']}, weeks={m['active_weeks']}); "
                  f"check its globs", file=sys.stderr)
            return 1
        weeks_used = ref["known_weeks"] or float(m["active_weeks"])
        basis = "known_weeks" if ref["known_weeks"] else "measured_active_weeks"
        row = {**ref, **m, "weeks_used": weeks_used, "weeks_basis": basis,
               "durable_loc_wk": round(m["durable_loc"] / weeks_used, 2)}
        ddr = repo_ddr.get(ref["repo"])
        if ddr:
            row["repo_ddr"] = ddr
            row["durable_loc_wk_floor"] = round(
                row["durable_loc_wk"] * args.floor_ddr / ddr, 2)
        rows.append(row)

    fitting = [r for r in rows if not r["holdout"]]
    holdouts = [r for r in rows if r["holdout"]]
    unit = round(median([r["durable_loc_wk"] for r in fitting]), 2)

    by_side = {}
    spec = [r["durable_loc_wk"] for r in fitting if r["spec_side"]]
    code = [r["durable_loc_wk"] for r in fitting if not r["spec_side"]]
    if spec and code:
        by_side = {"spec_side": round(median(spec), 2),
                   "code_side": round(median(code), 2)}

    bands = fit_bands(fitting, unit)

    holdout_rows = []
    for r in holdouts:
        predicted = round(r["durable_loc"] / unit, 2)
        actual = r["weeks_used"]
        err = round(max(predicted / actual, actual / predicted), 2)
        holdout_rows.append({"name": r["name"], "durable_loc": r["durable_loc"],
                             "predicted_weeks": predicted,
                             "actual_weeks": actual,
                             "actual_basis": r["weeks_basis"],
                             "error_factor": err})
    max_err = max(h["error_factor"] for h in holdout_rows)
    triggered = max_err > WIDEN_THRESHOLD
    error_ceiling = round(math.ceil(max_err * 100) / 100, 2)
    widening = {
        "rule": (f"holdout error > {WIDEN_THRESHOLD}x => keep p50 estimates, "
                 f"set p90 = p50 x error-ceiling"),
        "threshold": WIDEN_THRESHOLD,
        "holdout_error_factor": max_err,
        "triggered": triggered,
        "p90_multiplier": error_ceiling if triggered else None,
    }

    result = {
        "version": 1,
        "generated_by": "velocity-baseline skill / calibrate_effort.py",
        "client": cfg.client,
        "method": ("durable_loc = tracked on-disk source lines under the "
                   "reference globs (blame survivors by definition); "
                   "active_weeks = ISO weeks with >=2 commits touching the "
                   "globs (fallback >=1 when <2 weeks or <80% commit "
                   "coverage); weeks_used = known_weeks when supplied; "
                   "rate = durable_loc / weeks_used; unit = median rate over "
                   "fitting references; holdouts are blind-priced and the "
                   "error published."),
        "floor_ddr": args.floor_ddr,
        "unit": {"median_durable_loc_wk": unit,
                 "n_references": len(rows),
                 "n_fitting": len(fitting),
                 "n_holdout": len(holdouts),
                 **({"by_side": by_side} if by_side else {})},
        "bands": bands,
        "bands_note": ("break points fitted from quantiles of the fitting "
                       "references' durable_loc; bands with no fitting member "
                       "are extrapolation — price them with extra margin"),
        "holdout": {"references": holdout_rows, "max_error_factor": max_err},
        "widening": widening,
        "references": rows,
        "caveats": [
            "Rates are per calendar week the subsystem was actively touched, "
            "not per FTE-week; in a busy repo a subsystem gets a fraction of "
            "each week's attention, so rates are conservative.",
            "Survival is right-censored: recently written code has not had "
            "time to die, so young-subsystem rates are best-case.",
            "Floor-normalized rates rescale throughput to the configured "
            "waste floor; they are a scenario hook, not a measurement.",
            "Holdout error is published, never hidden: if it exceeds the "
            "threshold, p90 estimates must be widened per the emitted rule.",
        ],
    }
    (out / "calibration.json").write_text(json.dumps(result, indent=1) + "\n")

    md = ["# Reference subsystems — effort calibration", "",
          "Generated by the velocity-baseline skill (`calibrate_effort.py`). "
          "Deterministic; regenerate, do not hand-edit.", "",
          f"Unit: **{unit} durable LOC/week** (median over {len(fitting)} "
          f"fitting references; {len(holdouts)} held out).", "",
          "| reference | repo | held out | files | durable LOC | weeks | "
          "basis | rule | durable LOC/wk |",
          "|---|---|---|---:|---:|---:|---|---|---:|"]
    for r in rows:
        md.append(f"| {r['name']} | {r['repo']} | "
                  f"{'yes' if r['holdout'] else ''} | {r['n_files']} | "
                  f"{r['durable_loc']:,} | {r['weeks_used']:g} | "
                  f"{r['weeks_basis']} | {r['week_rule']} | "
                  f"{r['durable_loc_wk']:,} |")
    md += ["", "## Bands", "",
           "| band | durable LOC | effort (weeks) | fitting references |",
           "|---|---|---|---|"]
    for label, b in bands.items():
        hi = f"{b['durable_loc_max']:g}" if b["durable_loc_max"] else "inf"
        ewk_hi = (f"{b['effort_wk'][1]:g}" if b["effort_wk"][1] is not None
                  else "inf")
        md.append(f"| {label} | {b['durable_loc_min']:g}..{hi} | "
                  f"{b['effort_wk'][0]:g}..{ewk_hi} | "
                  f"{', '.join(b['fitting_references']) or '(extrapolation)'} |")
    md += ["", "## Holdout blind pricing", "",
           "| holdout | durable LOC | predicted wk | actual wk | error |",
           "|---|---:|---:|---:|---:|"]
    for h in holdout_rows:
        md.append(f"| {h['name']} | {h['durable_loc']:,} | "
                  f"{h['predicted_weeks']:g} | {h['actual_weeks']:g} | "
                  f"{h['error_factor']:g}x |")
    md += ["", f"Max holdout error: **{max_err:g}x** — widening "
           f"{'TRIGGERED: p90 = p50 x ' + format(error_ceiling, 'g') if triggered else 'not triggered'} "
           f"(rule: {widening['rule']}).", "", "## Caveats", ""]
    md += [f"- {c}" for c in result["caveats"]]
    (out / "reference-subsystems.md").write_text("\n".join(md) + "\n")

    print(f"calibration: {len(rows)} references ({len(fitting)} fitting + "
          f"{len(holdouts)} held out)")
    print(f"unit: median durable-LOC/wk = {unit}")
    print(f"holdout max error factor = {max_err}x; widening "
          f"{'TRIGGERED (p90 = p50 x ' + str(error_ceiling) + ')' if triggered else 'not triggered'}")
    print(f"wrote {out / 'calibration.json'} and "
          f"{out / 'reference-subsystems.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
