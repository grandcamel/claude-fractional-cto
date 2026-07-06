#!/usr/bin/env python3
"""investment_model.py — Stage-3 deterministic scenario engine (stdlib-only).

Forecasts cumulative durable output and gap-closure timelines under
{no-investment, maturity-investment (+ nested bull case)} scenarios, per
variant, by block-bootstrapping measured weekly delivery records.

PUBLIC CONTRACT (frozen — downstream skills import these BY PATH):
    toposort_check(tasks)
    schedule(tasks, efforts, rate_fn, start_week, streams=N_STREAMS, cap=CAP_WEEKS)
The product-rank skill (product decomposition / TTFD computation) loads this
module with importlib and calls both functions; their names, parameter names,
parameter order and defaults (streams=2, cap=260) must not change. Extend by
adding NEW functions, never by touching these signatures.

Inputs (all paths explicit; --config supplies the RNG seed):
  --config   engagement.toml — `seed` pins the single random.Random; repos
             listed there are NOT required to match the weekly records.
  --weekly   weekly-records JSON: a list of per-repo ISO-week records as
             produced by the velocity-baseline skill (tier1_weekly.json).
             Expected shape (extra keys ignored):
               [{"repo": "acme-app", "week": "2026-W01",
                 "ins": 1234, "dels": 210, "commits": 9, ...}, ...]
             Required: repo, week ("YYYY-Www"), ins. Optional: dels (enables
             the churn-waste proxy), commits.
  --register gap-register.tsv (Stage-2 output; validated by
             gap_register_check.py — this engine only defends the deps DAG).
  --items    maturity-items JSON: {"version":1,"items":[{"id":1,"name":...,
             "phase":"P1..P4|X","lever":...,"effort_wk_p50":...,
             "effort_wk_p90":...}]}. Items missing efforts run at a
             placeholder band (1.0/2.0 wk) and taint the base case.
  --claims   effect-sizes JSON per the velocity-baseline skill's
             refuted-claims registry schema
             (skills/velocity-baseline/templates/refuted-claims-schema.json):
             {"claims":[{"claim": "...", "status": "admitted|refuted|
             placeholder", "votes": {...}, "effect_interval": {"low": ...,
             "high": ..., "unit": "..."}, ...}]}. ONLY admitted claims can
             drive magnitudes. A missing/empty/corrupt file means
             all-placeholder mode — degraded, labeled, never a crash.
  --waste    optional JSON {repo: measured_churn_waste} (e.g. copied from the
             velocity-baseline results.json churn_waste_share values). Repos
             absent from it fall back to the dels/ins proxy clamped to
             [floor, 0.60].

Method:
  * Block-bootstrap per-repo weekly records (contiguous blocks of
    >= BLOCK_LEN=4 weeks, preserving autocorrelation) into simulated weekly
    insertion series. Weekly durable output = ins * (1 - W_repo).
  * BASE CASE gains enter ONLY via W-reduction toward the young-repo floor:
        W' = floor + (W - floor) * (1 - f_total)
    Speed-up multipliers are BULL-CASE ONLY. The base case carries a possible
    initial throughput dip during the maturity execution window; the dip
    multiplier comes from an admitted slowdown interval when one exists,
    otherwise from the placeholder default range.
  * Gap closure: partial|absent rows (variant-filtered) scheduled on
    N_STREAMS parallel streams honoring the deps DAG; in the
    maturity-investment scenario the maturity items are sequenced FIRST and
    their W-reduction applies only afterwards.
  * Extension summary: an `extension` block at --ext-horizon (default 156
    weeks, portfolio grain, variant-independent) computed from the SAME
    per-sim draws: base-vs-no-investment cumulative p50 crossover week,
    steady-state run-rates, p50 run-rate uplift.

MAGNITUDE DISCIPLINE: prose (the `claim` sentence, notes, source_chain) is
NEVER scraped for numbers. A claim contributes a magnitude only if its
`effect_interval.unit` is a key of the ENGINE_INTERVALS registry below (the
explicit extension point) AND the interval passes sanity checks. Admitted
claims with unregistered units count as direction/status evidence only and
are listed in `confidence.unregistered_admitted_units` so the operator can
extend the registry deliberately. Refuted claims never enter at all.

PLACEHOLDER DISCIPLINE: every scenario block carries `placeholder` +
`confidence_label`; anything derived from a non-admitted magnitude is tagged
"PLACEHOLDER — unverified effect size". Placeholder mode degrades labels, it
never blocks the run.

Determinism: seed from engagement.toml; ONE random.Random consumed in a fixed
order; sorted() around every dict/set iteration; output JSON sort_keys with
rounded floats and no wall-clock — two cold runs are byte-identical
(`--self-test` asserts it).

Usage:
  python3 investment_model.py --config engagement.toml --weekly W.json \\
      --register register.tsv --items items.json [--claims claims.json] \\
      [--waste waste.json] [--out scenario-fan.json] [--horizon 52]
      [--sims 500] [--ext-horizon 156] [--steady-start 60] [--floor 0.15]
      [--block-len 4] [--quiet]
  python3 investment_model.py --self-test
Exit codes: 0 ok; 1 self-test failure; 2 input-contract violation.
"""
from __future__ import annotations

import argparse
import csv
import datetime
import json
import math
import os
import random
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "lib"))
from engagement_config import ConfigError, load_config  # noqa: E402

# ------------------------------------------------------------------ constants

BLOCK_LEN = 4          # bootstrap block length in weeks (contract: >= 4)
N_STREAMS = 2          # parallel work streams for scheduling (frozen default)
CAP_WEEKS = 260        # scheduling horizon cap (frozen default); censoring point
FLOOR_WASTE = 0.15     # young-repo churn-waste floor (methodology default)
WASTE_PROXY_CAP = 0.60
DEFAULT_HORIZON = 52
DEFAULT_SIMS = 500
DEFAULT_EXT_HORIZON = 156
DEFAULT_STEADY_START = 60

PLACEHOLDER_LABEL = "PLACEHOLDER — unverified effect size"

PHASE_ORDER = {"P1": 1, "P2": 2, "P3": 3, "P4": 4, "X": 5}
PHASE_HINT_ORDER = {"p1": 1, "p2": 2, "p3": 3}
Z90 = 1.2815515655446004  # standard-normal 90th percentile

# Scope-class fallback effort bands (weeks) for partial/absent rows missing
# estimates. SCOPE_FALLBACK[""] is the published blank-scope band that the
# product-rank skill also quotes — keep it stable.
SCOPE_FALLBACK = {"XS": (0.5, 1.0), "S": (1.5, 3.0), "M": (4.0, 8.0),
                  "L": (8.0, 16.0), "XL": (16.0, 32.0), "": (2.0, 4.0)}

# Default (all-placeholder) effect ranges used when no admitted claim carries
# a registered magnitude. Conservative methodology anchors, unit fractions.
DEFAULT_W_REDUCTION_RANGE = (0.05, 0.25)   # fraction of (W - floor) reclaimed
DEFAULT_DIP_RANGE = (-0.20, -0.05)         # initial throughput dip
DEFAULT_SPEEDUP_RANGE = (0.05, 0.25)       # bull-case only

# ENGINE_INTERVALS — the ONLY bridge from claim JSON to engine magnitudes.
# Keys are `effect_interval.unit` strings; values are the engine channel the
# interval feeds. EXTENSION POINT: when a new admitted claim publishes its
# interval in one of these unit conventions, set that unit string here (or
# add a new unit -> channel mapping); the engine will pick the magnitude up
# from `effect_interval.low/high`. Never parse numbers out of prose fields.
# Sign conventions:
#   churn    -> unit fraction of reclaimable waste (W - floor) removed; >= 0
#   slowdown -> fractional implementation-TIME increase t >= 0; the base-case
#               dip multiplier is 1 / (1 + t)
#   speedup  -> fractional throughput gain (bull case only); a CI crossing
#               zero is allowed and honestly dilutes the average
ENGINE_INTERVALS = {
    "fraction-churn-waste-reduction": "churn",
    "fraction-rework-reduction": "churn",
    "fraction-implementation-time-increase": "slowdown",
    "fraction-throughput-speedup": "speedup",
}


# -------------------------------------------------------------------- loading

def load_weekly(path):
    with open(path) as f:
        rows = json.load(f)
    if not isinstance(rows, list) or not rows:
        raise ValueError("weekly-records JSON must be a non-empty list of "
                         "{repo, week, ins, ...} records")
    by_repo = {}
    for r in rows:
        by_repo.setdefault(r["repo"], []).append(r)
    for repo in by_repo:
        by_repo[repo].sort(key=lambda r: r["week"])
    return by_repo


def repo_waste(repo, weeks, measured, floor):
    """Measured waste when supplied (--waste); dels/ins proxy otherwise."""
    if repo in measured:
        return float(measured[repo]), "measured-baseline"
    ins = sum(w.get("ins", 0) for w in weeks)
    dels = sum(w.get("dels", 0) for w in weeks)
    proxy = (dels / ins) if ins > 0 else floor
    return min(max(proxy, floor), WASTE_PROXY_CAP), "dels-ins-proxy"


def load_register(path):
    with open(path) as f:
        rows = list(csv.DictReader(f, delimiter="\t"))
    if not rows:
        raise ValueError("gap register is empty")
    return rows


def load_claims(path, warnings):
    """Missing/empty/corrupt claims file => all-placeholder mode, never a crash."""
    if not path or not os.path.exists(path):
        warnings.append("claims file missing — running in all-placeholder mode")
        return [], "missing"
    try:
        with open(path) as f:
            doc = json.load(f)
    except (json.JSONDecodeError, OSError) as exc:
        warnings.append("claims file unreadable (%s) — all-placeholder mode" % exc)
        return [], "unreadable"
    claims = doc.get("claims", []) if isinstance(doc, dict) else []
    if not claims:
        warnings.append("claims file has no claims — all-placeholder mode")
        return [], "empty"
    return claims, "loaded"


def load_items(path, warnings):
    with open(path) as f:
        doc = json.load(f)
    items = doc.get("items", []) if isinstance(doc, dict) else []
    if not items:
        raise ValueError("maturity-items JSON has no items")
    out, placeholders = [], 0
    for it in items:
        placeholder = not it.get("effort_wk_p50")
        if placeholder:
            placeholders += 1
        out.append({
            "id": int(it["id"]),
            "name": it.get("name", "item-%s" % it["id"]),
            "phase": it.get("phase", "X"),
            "lever": it.get("lever", "unspecified"),
            "effort_wk_p50": float(it.get("effort_wk_p50") or 1.0),
            "effort_wk_p90": float(it.get("effort_wk_p90") or 2.0),
            "placeholder_effort": placeholder,
        })
    if placeholders:
        warnings.append("%d maturity items lacked effort estimates — "
                        "placeholder band 1.0/2.0 wk used" % placeholders)
    return out


# -------------------------------------------------------------------- effects

def claim_fraction(c):
    """Machine-usable (lo, hi) unit-fraction magnitude for a claim, or None.

    Reads ONLY effect_interval.low/high, and only when effect_interval.unit
    is registered in ENGINE_INTERVALS. Prose is never scraped.
    """
    iv = c.get("effect_interval") or {}
    if ENGINE_INTERVALS.get(iv.get("unit")) is None:
        return None
    try:
        lo, hi = float(iv["low"]), float(iv["high"])
    except (TypeError, ValueError, KeyError):
        return None
    if math.isnan(lo) or math.isnan(hi) or lo > hi or abs(lo) > 1.5 or abs(hi) > 1.5:
        return None
    return (lo, hi)


def classify_claims(claims):
    """Group usable claims by engine channel: churn | slowdown | speedup.

    Refuted claims are excluded entirely (never cited, never drawn from).
    Admitted claims with an unregistered unit are direction-only: they are
    reported in `unregistered` so the operator can extend ENGINE_INTERVALS.
    """
    grouped = {"churn": [], "slowdown": [], "speedup": []}
    unregistered = set()
    refuted = 0
    for c in claims:
        status = c.get("status", "placeholder")
        if status == "refuted":
            refuted += 1
            continue
        unit = (c.get("effect_interval") or {}).get("unit", "")
        kind = ENGINE_INTERVALS.get(unit)
        if kind is None:
            if status == "admitted":
                unregistered.add(unit or "<no effect_interval>")
            continue
        grouped[kind].append({
            "key": str(c.get("claim", "?")),
            "status": status,
            "interval": claim_fraction(c),
        })
    for kind in grouped:
        grouped[kind].sort(key=lambda e: e["key"])
    return grouped, sorted(unregistered), refuted


def _pick(entries):
    """Prefer admitted claims; fall back to placeholders. -> (subset, admitted?)."""
    admitted = [e for e in entries if e["status"] == "admitted"]
    if admitted:
        return admitted, True
    return entries, False


def channel_confidence(entries):
    """(source, magnitude_basis) for one engine channel."""
    if not entries:
        return "default-placeholder", "default-range (no claims)"
    subset, admitted = _pick(entries)
    source = "admitted" if admitted else "placeholder-claim"
    if any(e["interval"] for e in subset):
        return source, "claim-interval"
    return source, "default-range (direction-only claims)"


def draw_w_reduction(rng, entries, floor_range=DEFAULT_W_REDUCTION_RANGE):
    """Per-sim W-reduction fraction f_total in [0, 0.9]."""
    subset, _ = _pick(entries) if entries else ([], False)
    usable = [e for e in subset if e["interval"]]
    if usable:
        vals = [min(max(rng.uniform(*e["interval"]), 0.0), 1.0) for e in usable]
        return min(max(sum(vals) / len(vals), 0.0), 0.9)
    return rng.uniform(*floor_range)


def draw_dip(rng, entries):
    """Base-case initial throughput dip multiplier in [0.5, 1.0].

    A usable slowdown fraction t (time increase, >= 0) maps to throughput
    1/(1+t); the placeholder default range is throughput-signed (negative),
    mapping to 1+val.
    """
    subset, _ = _pick(entries) if entries else ([], False)
    usable = [e for e in subset if e["interval"]]
    if usable:
        lo, hi = usable[0]["interval"]
        t = max(rng.uniform(lo, hi), 0.0)
        return min(max(1.0 / (1.0 + t), 0.5), 1.0)
    val = rng.uniform(*DEFAULT_DIP_RANGE)
    return min(max(1.0 + min(val, 0.0), 0.5), 1.0)


def draw_speedup(rng, entries):
    """Bull-case-only speed-up multiplier >= 1.0 (average over usable claims)."""
    subset, _ = _pick(entries) if entries else ([], False)
    usable = [e for e in subset if e["interval"]]
    if usable:
        vals = [rng.uniform(*e["interval"]) for e in usable]
        val = sum(vals) / len(vals)
        return 1.0 + min(max(val, 0.0), 1.0)
    val = rng.uniform(*DEFAULT_SPEEDUP_RANGE)
    return 1.0 + min(max(val, 0.0), 1.0)


def reduced_waste(w, f_total, floor):
    """W-reduction toward the floor: W' = floor + (W - floor) * (1 - f_total)."""
    return floor + max(w - floor, 0.0) * (1.0 - f_total)


# ------------------------------------------------------------------ bootstrap

def block_indices(rng, n, horizon, block_len=BLOCK_LEN):
    """Source-row indices for a block bootstrap: contiguous runs of block_len
    weeks (final run truncated to fit the horizon). A series shorter than one
    block is treated as a single block."""
    if n <= 0:
        return []
    eff = min(block_len, n)
    out = []
    while len(out) < horizon:
        start = rng.randrange(0, n - eff + 1)
        out.extend(range(start, start + eff))
    return out[:horizon]


def bootstrap_ins(rng, weeks, horizon, block_len=BLOCK_LEN):
    idx = block_indices(rng, len(weeks), horizon, block_len)
    return [weeks[i].get("ins", 0) for i in idx]


# ------------------------------------------------------------ effort sampling

def lognormal_effort(rng, p50, p90):
    p50 = max(float(p50), 1e-6)
    p90 = max(float(p90), p50)
    sigma = (math.log(p90) - math.log(p50)) / Z90 if p90 > p50 else 0.0
    return rng.lognormvariate(math.log(p50), sigma) if sigma > 0 else p50


# ----------------------------------------------------------------- scheduling
# PUBLIC CONTRACT — see module docstring. Do not change these signatures.

def toposort_check(tasks):
    """Raise ValueError on a deps cycle (validator should have caught it; we defend)."""
    ids = {t["id"] for t in tasks}
    indeg = {t["id"]: 0 for t in tasks}
    children = {t["id"]: [] for t in tasks}
    for t in tasks:
        for d in t["deps"]:
            if d in ids:
                indeg[t["id"]] += 1
                children[d].append(t["id"])
    queue = sorted([i for i, d in indeg.items() if d == 0])
    seen = 0
    while queue:
        cur = queue.pop(0)
        seen += 1
        for ch in sorted(children[cur]):
            indeg[ch] -= 1
            if indeg[ch] == 0:
                queue.append(ch)
    if seen != len(tasks):
        raise ValueError("deps cycle detected among: %s"
                         % sorted(i for i, d in indeg.items() if d > 0))


def schedule(tasks, efforts, rate_fn, start_week, streams=N_STREAMS, cap=CAP_WEEKS):
    """Greedy list-scheduling on `streams` parallel streams.

    tasks: list of {id, deps:set, priority:tuple}; efforts: id -> effort-weeks.
    rate_fn(week)-> progress units per stream that week. A task is ready once
    all its in-set deps completed in a strictly earlier week (week
    granularity, deterministic).
    Returns (completed: id->fractional completion week, makespan or None if censored).
    """
    ids = {t["id"] for t in tasks}
    remaining = {t["id"]: efforts[t["id"]] for t in tasks}
    deps = {t["id"]: set(d for d in t["deps"] if d in ids) for t in tasks}
    prio = {t["id"]: t["priority"] for t in tasks}
    pending = set(ids)
    completed = {}
    active = [None] * streams

    def ready(week):
        return sorted((tid for tid in pending
                       if all(completed.get(d, math.inf) <= week for d in deps[tid])),
                      key=lambda tid: prio[tid])

    week = start_week
    while (pending or any(active)) and week < cap:
        rate = rate_fn(week)
        for s in range(streams):
            budget = 1.0  # fraction of this stream-week still unspent
            while budget > 1e-12:
                if active[s] is None:
                    cands = ready(week)
                    if not cands:
                        break
                    active[s] = cands[0]
                    pending.discard(cands[0])
                tid = active[s]
                if rate <= 1e-12:
                    break
                need_frac = remaining[tid] / rate
                if need_frac <= budget:
                    budget -= need_frac
                    remaining[tid] = 0.0
                    completed[tid] = week + (1.0 - budget)
                    active[s] = None
                else:
                    remaining[tid] -= rate * budget
                    budget = 0.0
        week += 1
    makespan = max(completed.values()) if completed and not pending and not any(active) else None
    return completed, makespan


# ------------------------------------------------------- register/items -> tasks

def gap_tasks(register, variant, warnings):
    """Schedulable gap tasks for a variant. Deps on rows outside the
    schedulable set (met/descoped/other-variant) are treated as satisfied."""
    tasks = []
    fallback_used = 0
    for row in register:
        if row.get("variant", "both") not in (variant, "both"):
            continue
        if row.get("status") not in ("partial", "absent"):
            continue
        p50 = (row.get("effort_wk_p50") or "").strip()
        p90 = (row.get("effort_wk_p90") or "").strip()
        placeholder_effort = False
        if not p50:
            lo, hi = SCOPE_FALLBACK.get((row.get("scope_class") or "").strip(),
                                        SCOPE_FALLBACK[""])
            p50, p90 = lo, hi
            placeholder_effort = True
            fallback_used += 1
        deps = set(d.strip() for d in (row.get("deps") or "").split(",") if d.strip())
        tasks.append({
            "id": row["gap_id"],
            "deps": deps,
            "p50": float(p50),
            "p90": float(p90 or p50),
            "placeholder_effort": placeholder_effort,
            "priority": (PHASE_HINT_ORDER.get((row.get("phase_hint") or "").strip(), 9),
                         -int(row.get("commercial_weight") or 0),
                         row["gap_id"]),
        })
    if fallback_used:
        warnings.append("%d gap rows lacked effort estimates (variant %s) — "
                        "scope-class fallback used" % (fallback_used, variant))
    toposort_check(tasks)
    return tasks


def maturity_tasks(items):
    return [{
        "id": "MAT-%02d" % it["id"],
        "deps": set(),
        "p50": it["effort_wk_p50"],
        "p90": it["effort_wk_p90"],
        "priority": (PHASE_ORDER.get(it["phase"], 99), it["phase"], it["id"]),
    } for it in sorted(items, key=lambda x: x["id"])]


def register_variants(register):
    """Distinct non-'both' variant tags, sorted; ['both'] when none exist."""
    tags = sorted({(row.get("variant") or "both").strip() for row in register}
                  - {"both", ""})
    return tags or ["both"]


# ----------------------------------------------------------- quantiles / dates

def quantile(sorted_vals, q):
    n = len(sorted_vals)
    if n == 0:
        return None
    pos = q * (n - 1)
    lo = int(math.floor(pos))
    hi = min(lo + 1, n - 1)
    frac = pos - lo
    return sorted_vals[lo] * (1 - frac) + sorted_vals[hi] * frac


def fan(series_per_sim, horizon):
    """series_per_sim: list of per-week lists -> {p10,p50,p90} arrays."""
    out = {"p10": [], "p50": [], "p90": []}
    for w in range(horizon):
        vals = sorted(s[w] for s in series_per_sim)
        out["p10"].append(round(quantile(vals, 0.10), 1))
        out["p50"].append(round(quantile(vals, 0.50), 1))
        out["p90"].append(round(quantile(vals, 0.90), 1))
    return out


def closure_quantiles(makespans, cap):
    """Makespans (None => censored at cap). Quantile dict + censored count."""
    censored = sum(1 for m in makespans if m is None)
    vals = sorted(cap if m is None else m for m in makespans)
    return {
        "p10_wk": round(quantile(vals, 0.10), 1),
        "p50_wk": round(quantile(vals, 0.50), 1),
        "p90_wk": round(quantile(vals, 0.90), 1),
        "censored_at_cap": censored,
    }


_WEEK_RE = re.compile(r"^(\d{4})-W(\d{2})$")


def week_to_date(iso_week):
    m = _WEEK_RE.match(iso_week or "")
    if not m:
        return None
    try:
        return datetime.date.fromisocalendar(int(m.group(1)), int(m.group(2)), 1)
    except ValueError:
        return None


def offset_to_date(start_date, weeks):
    if start_date is None or weeks is None:
        return None
    return (start_date + datetime.timedelta(weeks=weeks)).isoformat()


# --------------------------------------------------------------------- engine

def run_model(seed, weekly_path, register_path, claims_path, items_path,
              waste_path=None, horizon=DEFAULT_HORIZON, sims=DEFAULT_SIMS,
              ext_horizon=DEFAULT_EXT_HORIZON, steady_start=DEFAULT_STEADY_START,
              floor=FLOOR_WASTE, block_len=BLOCK_LEN):
    if block_len < 4:
        raise ValueError("block_len must be >= 4 (autocorrelation contract)")
    warnings = []
    by_repo = load_weekly(weekly_path)
    register = load_register(register_path)
    claims, claims_mode = load_claims(claims_path, warnings)
    items = load_items(items_path, warnings)
    grouped, unregistered, refuted_excluded = classify_claims(claims)
    if unregistered:
        warnings.append("admitted claims with units not in ENGINE_INTERVALS "
                        "(direction-only): %s" % ", ".join(unregistered))

    measured = {}
    if waste_path:
        with open(waste_path) as f:
            measured = json.load(f)

    repos = sorted(by_repo)
    waste, waste_basis = {}, {}
    for r in repos:
        waste[r], waste_basis[r] = repo_waste(r, by_repo[r], measured, floor)
    mean_ins = {r: sum(w.get("ins", 0) for w in by_repo[r]) / len(by_repo[r])
                for r in repos}
    base_mean_durable = sum(mean_ins[r] * (1 - waste[r]) for r in repos)
    if base_mean_durable <= 0:
        raise ValueError("baseline durable output is zero — check weekly ins values")

    mat_tasks = maturity_tasks(items)
    variants = register_variants(register)
    gtasks = {v: gap_tasks(register, v, warnings) for v in variants}

    # Confidence bookkeeping (mode-level: the claim set is fixed per run).
    churn_source, churn_basis = channel_confidence(grouped["churn"])
    dip_source, dip_basis = channel_confidence(grouped["slowdown"])
    speedup_source, speedup_basis = channel_confidence(grouped["speedup"])
    speedup_claims_used = sorted(e["key"] for e in grouped["speedup"]
                                 if e["interval"])
    any_placeholder_effort = any(it.get("placeholder_effort") for it in items)
    base_placeholder = (churn_source != "admitted"
                        or churn_basis != "claim-interval"
                        or dip_source != "admitted"
                        or any_placeholder_effort)
    bull_placeholder = base_placeholder or speedup_source != "admitted" \
        or speedup_basis != "claim-interval"

    rng = random.Random(seed)
    horizon = int(horizon)
    ext_horizon = int(ext_horizon)
    boot_len = max(horizon, ext_horizon, CAP_WEEKS)
    s0 = steady_start if steady_start < ext_horizon else max(1, ext_horizon // 2)
    s1 = ext_horizon

    scenarios = ("no-investment", "maturity-investment", "maturity-investment-bull")
    acc = {sc: {v: {"cum": [], "closure": [], "mat_done": []} for v in variants}
           for sc in scenarios}
    ext_no, ext_base = [], []
    ext_rate_no, ext_rate_base, ext_uplift = [], [], []

    for _ in range(sims):
        # --- draws in FIXED order (determinism) ---
        f_total = draw_w_reduction(rng, grouped["churn"])
        dip = draw_dip(rng, grouped["slowdown"])
        speedup = draw_speedup(rng, grouped["speedup"])
        mat_eff = {t["id"]: lognormal_effort(rng, t["p50"], t["p90"])
                   for t in mat_tasks}
        gap_eff = {}
        for v in variants:
            for t in sorted(gtasks[v], key=lambda x: x["id"]):
                if t["id"] not in gap_eff:
                    gap_eff[t["id"]] = lognormal_effort(rng, t["p50"], t["p90"])
        boot = {r: bootstrap_ins(rng, by_repo[r], boot_len, block_len)
                for r in repos}

        durable_base = [sum(boot[r][w] * (1 - waste[r]) for r in repos)
                        for w in range(boot_len)]
        capacity = [d / base_mean_durable for d in durable_base]

        # post-maturity portfolio factors (aggregate grain)
        d_now = base_mean_durable
        d_base_case = sum(mean_ins[r] * (1 - reduced_waste(waste[r], f_total, floor))
                          for r in repos)
        d_bull = sum(mean_ins[r] * (1 - floor) for r in repos)
        sf_base = d_base_case / d_now
        sf_bull = (d_bull / d_now) * speedup

        # --- maturity phase (variant-independent) ---
        _, t_mat = schedule(mat_tasks, mat_eff, lambda w: capacity[w] * dip, 0)
        t_mat_c = CAP_WEEKS if t_mat is None else t_mat
        mat_cut = min(int(math.ceil(t_mat_c)), CAP_WEEKS)

        # --- extension series (same draws; base-case factors only) ---
        tot_n = tot_b = 0.0
        ext_no_sim, ext_base_sim = [], []
        for w in range(ext_horizon):
            tot_n += durable_base[w]
            tot_b += durable_base[w] * (dip if w < mat_cut else sf_base)
            ext_no_sim.append(tot_n)
            ext_base_sim.append(tot_b)
        ext_no.append(ext_no_sim)
        ext_base.append(ext_base_sim)
        n_wks = s1 - s0 + 1
        rate_n = sum(durable_base[s0 - 1:s1]) / n_wks
        rate_b = sum(durable_base[w] * (dip if w < mat_cut else sf_base)
                     for w in range(s0 - 1, s1)) / n_wks
        ext_rate_no.append(rate_n)
        ext_rate_base.append(rate_b)
        ext_uplift.append(rate_b / rate_n - 1.0 if rate_n > 0 else 0.0)

        for v in variants:
            tasks = gtasks[v]

            # scenario 1: no-investment
            _, ms = schedule(tasks, gap_eff, lambda w: capacity[w], 0)
            cum, tot = [], 0.0
            for w in range(horizon):
                tot += durable_base[w]
                cum.append(tot)
            acc["no-investment"][v]["cum"].append(cum)
            acc["no-investment"][v]["closure"].append(ms)

            # scenario 2: maturity-investment (base: W-reduction only, dip window)
            def rate_base(w, cut=mat_cut):
                return capacity[w] * (dip if w < cut else sf_base)
            _, ms_b = schedule(tasks, gap_eff, rate_base, mat_cut)
            cum, tot = [], 0.0
            for w in range(horizon):
                tot += durable_base[w] * (dip if w < mat_cut else sf_base)
                cum.append(tot)
            acc["maturity-investment"][v]["cum"].append(cum)
            acc["maturity-investment"][v]["closure"].append(ms_b)
            acc["maturity-investment"][v]["mat_done"].append(t_mat_c)

            # scenario 3: bull (floor waste + speed-up; no dip — optimistic)
            def rate_bull(w, cut=mat_cut):
                return capacity[w] * (1.0 if w < cut else sf_bull)
            _, ms_u = schedule(tasks, gap_eff, rate_bull, mat_cut)
            cum, tot = [], 0.0
            for w in range(horizon):
                tot += durable_base[w] * (1.0 if w < mat_cut else sf_bull)
                cum.append(tot)
            acc["maturity-investment-bull"][v]["cum"].append(cum)
            acc["maturity-investment-bull"][v]["closure"].append(ms_u)

    # --- assemble output ---
    last_week = max(w["week"] for r in repos for w in by_repo[r])
    start_date = week_to_date(last_week)
    if start_date is not None:
        start_date += datetime.timedelta(weeks=1)

    def scenario_block(sc, v, placeholder, label):
        a = acc[sc][v]
        cq = closure_quantiles(a["closure"], CAP_WEEKS)
        block = {
            "confidence_label": label,
            "placeholder": placeholder,
            "gaps_scheduled": sorted(t["id"] for t in gtasks[v]),
            "cumulative_durable_loc": fan(a["cum"], horizon),
            "gap_closure": dict(cq, **{
                "p50_date": offset_to_date(start_date, cq["p50_wk"]),
                "p90_date": offset_to_date(start_date, cq["p90_wk"]),
            }),
        }
        if a["mat_done"]:
            vals = sorted(a["mat_done"])
            block["maturity_complete_wk"] = {
                "p10": round(quantile(vals, 0.10), 1),
                "p50": round(quantile(vals, 0.50), 1),
                "p90": round(quantile(vals, 0.90), 1),
            }
        return block

    base_label = ("measured-baseline bootstrap + calibrated efforts"
                  if not base_placeholder else PLACEHOLDER_LABEL)
    bull_label = ("bull-case — best published results, optimistic transfer"
                  + ("" if not bull_placeholder else " (%s)" % PLACEHOLDER_LABEL))

    ext_no_p50 = [quantile(sorted(s[w] for s in ext_no), 0.50)
                  for w in range(ext_horizon)]
    ext_base_p50 = [quantile(sorted(s[w] for s in ext_base), 0.50)
                    for w in range(ext_horizon)]
    crossover = next((w + 1 for w in range(ext_horizon)
                      if ext_base_p50[w] >= ext_no_p50[w]), None)
    rn, rb, ru = sorted(ext_rate_no), sorted(ext_rate_base), sorted(ext_uplift)
    extension = {
        "horizon_weeks": ext_horizon,
        "placeholder": base_placeholder,
        "confidence_label": base_label,
        "note": "maturity-base vs no-investment, portfolio grain, "
                "variant-independent; computed from the same seed/draws as "
                "the reported fan",
        "crossover_wk_p50": crossover,
        "steady_state_window_wks": [s0, s1],
        "steady_state_runrate_loc_wk_p50": {
            "no-investment": round(quantile(rn, 0.50), 1),
            "maturity-base": round(quantile(rb, 0.50), 1),
        },
        "runrate_uplift_p50": round(quantile(ru, 0.50), 4),
        "cumulative_durable_loc_final_p50": {
            "no-investment": round(ext_no_p50[-1], 1),
            "maturity-base": round(ext_base_p50[-1], 1),
        },
    }

    out = {
        "version": 1,
        "generated_by": "spec-gap-invest/scripts/investment_model.py",
        "seed": seed,
        "params": {
            "sims": sims, "horizon_weeks": horizon, "block_len": block_len,
            "n_streams": N_STREAMS, "floor_waste": floor,
            "cap_weeks": CAP_WEEKS, "ext_horizon_weeks": ext_horizon,
        },
        "baseline": {
            "repos": {r: {"waste": round(waste[r], 4),
                          "waste_basis": waste_basis[r],
                          "mean_weekly_ins": round(mean_ins[r], 1),
                          "weeks_observed": len(by_repo[r])} for r in repos},
            "portfolio_mean_weekly_durable_loc": round(base_mean_durable, 1),
            "start_week": last_week,
            "start_date": start_date.isoformat() if start_date else None,
        },
        "confidence": {
            "claims_mode": claims_mode,
            "all_placeholder": claims_mode != "loaded",
            "churn_source": churn_source,
            "churn_magnitude_basis": churn_basis,
            "dip_source": dip_source,
            "dip_magnitude_basis": dip_basis,
            "speedup_source": speedup_source,
            "speedup_magnitude_basis": speedup_basis,
            "speedup_claims_used": speedup_claims_used,
            "unregistered_admitted_units": unregistered,
            "refuted_claims_excluded": refuted_excluded,
            "placeholder_label": PLACEHOLDER_LABEL,
        },
        "scenarios": {
            "no-investment": {
                v: scenario_block("no-investment", v, False,
                                  "measured-baseline bootstrap + calibrated efforts")
                for v in variants},
            "maturity-investment": {
                v: dict(scenario_block("maturity-investment", v,
                                       base_placeholder, base_label),
                        bull=scenario_block("maturity-investment-bull", v,
                                            bull_placeholder, bull_label))
                for v in variants},
        },
        "extension": extension,
        "warnings": warnings,
    }
    return out


def serialize(result):
    return json.dumps(result, sort_keys=True, indent=1) + "\n"


# ------------------------------------------------------------------ self-test

def _write_selftest_inputs(td):
    """Synthetic scenario small enough to eyeball. Returns a path dict."""
    td = Path(td)
    (td / "engagement.toml").write_text(
        'client = "selftest"\nseed = 4242\n\n'
        '[[repos]]\nname = "stub"\npath = "."\n')
    weekly = []
    for i in range(12):
        week = "2026-W%02d" % (i + 1)
        weekly.append({"repo": "acme-app", "week": week,
                       "ins": 100 + 7 * (i % 5), "dels": 30 + 3 * (i % 4),
                       "commits": 3 + i % 3})
        weekly.append({"repo": "acme-worker", "week": week,
                       "ins": 60 + 5 * (i % 4), "dels": 12 + 2 * (i % 3),
                       "commits": 2 + i % 2})
    (td / "weekly.json").write_text(json.dumps(weekly))
    header = ("gap_id\tcomponent_id\tlayer\tplatform\tvariant\tstatus\t"
              "spec_ref\tevidence\tevidence_note\tscope_class\teffort_wk_p50\t"
              "effort_wk_p90\tbasis\tdeps\tmaturity_items\tphase_hint\t"
              "commercial_weight\n")
    rows = [
        "GAP-C-01\tC-01\t1\tcore\tboth\tpartial\ts.md#a\tabsent:x\tn\tM\t2\t4\tanalog:a\t\t1\tp1\t4",
        "GAP-C-02\tC-02\t2\tcore\tA\tabsent\ts.md#b\tabsent:y\tn\tM\t3\t6\tanalog:b\tGAP-C-01\t2\tp2\t5",
        "GAP-C-03\tC-03\t3\tcore\tB\tabsent\ts.md#c\tabsent:z\tn\tS\t1.5\t3\tanalog:c\t\t\tp2\t3",
        "GAP-C-04\tC-04\t4\tcore\tboth\tmet\ts.md#d\tabsent:w\tn\t\t\t\t\t\t\tp3\t2",
        "GAP-C-05\tC-05\t5\tcore\tboth\tdescoped\ts.md#e\t\tn\t\t\t\t\t\t\tp3\t1",
    ]
    (td / "register.tsv").write_text(header + "\n".join(rows) + "\n")
    (td / "items.json").write_text(json.dumps({"version": 1, "items": [
        {"id": 1, "name": "ci gate", "phase": "P1", "lever": "devops",
         "effort_wk_p50": 1.0, "effort_wk_p90": 2.0},
        {"id": 2, "name": "smoke tests", "phase": "P2", "lever": "architecture",
         "effort_wk_p50": 1.5, "effort_wk_p90": 3.0},
    ]}))
    (td / "claims.json").write_text(json.dumps({"version": 1, "claims": [
        {"claim": "Structured CI gates reduce churn waste in agent-authored repos.",
         "source_chain": ["synthetic-study-a"], "status": "admitted",
         "votes": {"for": 3, "against": 0, "abstain": 0},
         "verified_where": "synthetic-panel-round-1",
         "effect_interval": {"low": 0.10, "high": 0.30,
                             "unit": "fraction-churn-waste-reduction"}},
        {"claim": "Initial agent-workflow adoption increases implementation time.",
         "source_chain": ["synthetic-study-b"], "status": "admitted",
         "votes": {"for": 2, "against": 1, "abstain": 0},
         "verified_where": "synthetic-panel-round-1",
         "effect_interval": {"low": 0.05, "high": 0.30,
                             "unit": "fraction-implementation-time-increase"}},
        {"claim": "A refuted magnitude that must never enter the engine.",
         "source_chain": ["synthetic-study-c"], "status": "refuted",
         "votes": {"for": 0, "against": 3, "abstain": 0},
         "verified_where": "synthetic-panel-round-1",
         "effect_interval": {"low": 0.9, "high": 0.9,
                             "unit": "fraction-throughput-speedup"}},
    ]}))
    return {"weekly": td / "weekly.json", "register": td / "register.tsv",
            "items": td / "items.json", "claims": td / "claims.json"}


def self_test():
    import tempfile
    failures = []
    with tempfile.TemporaryDirectory() as td:
        p = _write_selftest_inputs(td)
        kw = dict(weekly_path=p["weekly"], register_path=p["register"],
                  claims_path=p["claims"], items_path=p["items"],
                  horizon=10, sims=40, ext_horizon=16, steady_start=8)
        a = serialize(run_model(4242, **kw))
        b = serialize(run_model(4242, **kw))
        if a.encode() != b.encode():
            failures.append("two runs are NOT byte-identical")
        doc = json.loads(a)
        if doc["confidence"]["all_placeholder"]:
            failures.append("admitted claims present but all_placeholder is true")
        if doc["confidence"]["refuted_claims_excluded"] != 1:
            failures.append("refuted claim was not excluded")
        if doc["confidence"]["speedup_source"] == "admitted":
            failures.append("refuted speedup claim leaked into speedup_source")
        variants = sorted(doc["scenarios"]["no-investment"])
        if variants != ["A", "B"]:
            failures.append("expected variants A/B from register, got %s" % variants)
        # placeholder mode: claims file absent => degraded, labeled, running
        kw2 = dict(kw, claims_path=str(Path(td) / "no-such-claims.json"))
        c = json.loads(serialize(run_model(4242, **kw2)))
        if not c["confidence"]["all_placeholder"]:
            failures.append("missing claims file did not trigger all-placeholder mode")
        if not c["scenarios"]["maturity-investment"]["A"]["placeholder"]:
            failures.append("placeholder flag not set on base case in placeholder mode")
    if failures:
        print("SELF-TEST FAIL: %d assertion(s)" % len(failures))
        for msg in failures:
            print("  " + msg)
        return 1
    print("SELF-TEST OK: byte-identical double run; refuted excluded; "
          "placeholder mode degrades without blocking")
    return 0


# ------------------------------------------------------------------------ CLI

def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Deterministic scenario engine (see module docstring)")
    ap.add_argument("--config", default=None,
                    help="engagement.toml (default: nearest one walking up)")
    ap.add_argument("--weekly", help="weekly-records JSON (velocity-baseline "
                                     "tier1_weekly.json shape)")
    ap.add_argument("--register", help="gap-register.tsv")
    ap.add_argument("--items", help="maturity-items JSON")
    ap.add_argument("--claims", default=None,
                    help="effect-sizes JSON (refuted-claims registry schema); "
                         "missing => all-placeholder mode")
    ap.add_argument("--waste", default=None,
                    help="optional JSON {repo: measured churn-waste}")
    ap.add_argument("--out", default="scenario-fan.json")
    ap.add_argument("--horizon", type=int, default=DEFAULT_HORIZON)
    ap.add_argument("--sims", type=int, default=DEFAULT_SIMS)
    ap.add_argument("--ext-horizon", type=int, default=DEFAULT_EXT_HORIZON)
    ap.add_argument("--steady-start", type=int, default=DEFAULT_STEADY_START)
    ap.add_argument("--floor", type=float, default=FLOOR_WASTE)
    ap.add_argument("--block-len", type=int, default=BLOCK_LEN)
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args(argv)

    if args.self_test:
        return self_test()
    if not args.weekly or not args.register or not args.items:
        ap.print_usage(sys.stderr)
        print("error: --weekly, --register and --items are required "
              "(or use --self-test)", file=sys.stderr)
        return 2

    try:
        cfg = load_config(args.config)
        result = run_model(cfg.seed, args.weekly, args.register, args.claims,
                           args.items, waste_path=args.waste,
                           horizon=args.horizon, sims=args.sims,
                           ext_horizon=args.ext_horizon,
                           steady_start=args.steady_start,
                           floor=args.floor, block_len=args.block_len)
    except ConfigError as exc:
        print("investment_model: config error: %s" % exc, file=sys.stderr)
        return 2
    except (OSError, ValueError, KeyError, json.JSONDecodeError) as exc:
        print("investment_model: input-contract violation: %s" % exc,
              file=sys.stderr)
        return 2

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(serialize(result))
    if not args.quiet:
        for w in result["warnings"]:
            print("warning: %s" % w, file=sys.stderr)
        print("wrote %s (sims=%d, horizon=%d, claims_mode=%s)"
              % (args.out, args.sims, args.horizon,
                 result["confidence"]["claims_mode"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
