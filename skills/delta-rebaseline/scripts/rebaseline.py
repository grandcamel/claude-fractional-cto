#!/usr/bin/env python3
"""Delta re-baseline: retainer-mode change tracking over spine + velocity.

Every other tool in this plugin is point-in-time ("where is this codebase
today?"). This skill answers the retainer question: after the client invested
in maturity work, did churn-waste actually move — before committing a bigger
tranche? It re-runs the two measurement tools on a cadence, freezes each run
as a dated snapshot, and reports what CHANGED between two snapshots. It
orchestrates; it never reimplements the underlying metrics.

Orchestrated tools (invoked as subprocesses with this same interpreter):
  ../../git-forensics/scripts/gen_commit_stats.py       canonical commit spine
  ../../velocity-baseline/scripts/velocity_baseline.py  DDR / churn-waste

Subcommands:
  snapshot   run spine (+ velocity unless --skip-velocity) into
             rebaseline/snapshots/<YYYY-MM-DD>/ and record snapshot.json
             (per-repo HEAD + origin shas, sha256 digest of engagement.toml,
             tool paths, spine totals, velocity summary). REFUSES when the
             config digest differs from the previous snapshot's — methodology
             drift invalidates deltas (the reconciliation rule); --force
             overrides and records the drift.
  delta      compare two snapshots: new canonical commits per repo (count +
             weeks touched), spine totals movement, per-repo and portfolio
             DDR / churn-waste movement in absolute percentage points, new
             weeks' source-vs-generated shares, plus a REQUIRED caveats block
             (recent-code inflation / right-censoring; blame_ref policy).
  list       table of existing snapshots (dates, shas, totals).

Outputs live under <engagement root>/rebaseline/ (override with --out).
Deterministic; Python 3.11+ stdlib only.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "lib"))
from engagement_config import find_config, load_config  # noqa: E402

SKILLS = Path(__file__).resolve().parents[2]
SPINE_TOOL = SKILLS / "git-forensics" / "scripts" / "gen_commit_stats.py"
VELOCITY_TOOL = SKILLS / "velocity-baseline" / "scripts" / "velocity_baseline.py"

SNAPSHOT_SCHEMA = "delta-rebaseline/snapshot.v1"
DELTA_SCHEMA = "delta-rebaseline/delta.v1"


def die(msg: str) -> None:
    print(f"FATAL: {msg}", file=sys.stderr)
    sys.exit(2)


def _run_tool(script: Path, *args: str) -> None:
    """Invoke an orchestrated tool with the same interpreter; fail loudly."""
    proc = subprocess.run([sys.executable, str(script), *args],
                          capture_output=True, text=True)
    if proc.returncode != 0:
        die(f"{script.name} failed (exit {proc.returncode}):\n"
            f"{proc.stderr.strip() or proc.stdout.strip()}")


def _git_sha(repo_path: Path, ref: str) -> str | None:
    out = subprocess.run(["git", "-C", str(repo_path), "rev-parse",
                          "--verify", ref],
                         capture_output=True, text=True)
    return out.stdout.strip() if out.returncode == 0 else None


def _base_dir(args, cfg) -> Path:
    return Path(args.out).resolve() if args.out else cfg.root / "rebaseline"


def _snapshots(base: Path) -> list[Path]:
    """Existing snapshot dirs (valid ISO-date name + snapshot.json), sorted
    by date (ISO dates sort lexicographically)."""
    d = base / "snapshots"
    out = []
    if d.is_dir():
        for c in sorted(d.iterdir()):
            if not c.is_dir() or not (c / "snapshot.json").is_file():
                continue
            try:
                date.fromisoformat(c.name)
            except ValueError:
                continue
            out.append(c)
    return out


def _resolve_snapshot(base: Path, token: str) -> Path:
    if token == "latest":
        snaps = _snapshots(base)
        if not snaps:
            die(f"no snapshots under {base / 'snapshots'}; run `snapshot` first")
        return snaps[-1]
    try:
        date.fromisoformat(token)
        p = base / "snapshots" / token
    except ValueError:
        p = Path(token)
    if not (p / "snapshot.json").is_file():
        die(f"snapshot not found: {p}")
    return p


def _meta(snap_dir: Path) -> dict:
    return json.loads((snap_dir / "snapshot.json").read_text())


# ---------------- movement helpers ----------------

def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _mv(a, b) -> dict:
    """{from, to, delta} — delta only when both sides are numeric."""
    return {"from": a, "to": b, "delta": (b - a) if _num(a) and _num(b) else None}


def _mv_pp(a, b) -> dict:
    """Rate movement in absolute percentage points."""
    d = round((b - a) * 100, 2) if _num(a) and _num(b) else None
    return {"from": a, "to": b, "delta_pp": d}


def _fnum(v) -> str:
    return "n/a" if v is None else f"{v}"


def _fdelta(v) -> str:
    return "n/a" if v is None else f"{v:+d}"


def _fpp(v) -> str:
    return "n/a" if v is None else f"{v:+.2f}"


# ---------------- snapshot ----------------

def cmd_snapshot(args) -> None:
    cfg_path = Path(args.config).resolve() if args.config else find_config()
    cfg = load_config(cfg_path)
    base = _base_dir(args, cfg)

    if args.date:
        try:
            snap_date = date.fromisoformat(args.date).isoformat()
        except ValueError:
            die(f"--date must be YYYY-MM-DD, got {args.date!r}")
    else:
        # Wall clock is used ONLY for this default; the resolved date is
        # written into snapshot.json so output paths stay explicit.
        snap_date = date.today().isoformat()

    selected = None
    if args.repos:
        selected = sorted(n.strip() for n in args.repos.split(",") if n.strip())
        for n in selected:
            cfg.repo(n)  # unknown names fail loudly (ConfigError)

    digest = hashlib.sha256(cfg_path.read_bytes()).hexdigest()

    # Reconciliation rule: a changed engagement.toml means changed methodology,
    # which invalidates every delta against older snapshots.
    prev_name = prev_digest = None
    prevs = [s for s in _snapshots(base) if s.name != snap_date]
    if prevs:
        prev_name = prevs[-1].name
        prev_digest = _meta(prevs[-1]).get("config_digest")
    mismatch = prev_digest is not None and prev_digest != digest
    if mismatch and not args.force:
        die(f"config digest mismatch vs previous snapshot {prev_name}: "
            f"{prev_digest[:12]} != {digest[:12]}. engagement.toml changed — "
            f"methodology drift invalidates deltas (reconciliation rule). "
            f"Re-establish a fresh baseline, or pass --force to snapshot "
            f"anyway and carry the drift warning into every delta.")
    if mismatch:
        print(f"WARNING: config digest differs from previous snapshot "
              f"{prev_name}; proceeding under --force. Deltas against older "
              f"snapshots are methodology-drifted.", file=sys.stderr)

    snap_dir = base / "snapshots" / snap_date
    if (snap_dir / "snapshot.json").is_file() and not args.force:
        die(f"snapshot {snap_date} already exists at {snap_dir}; "
            f"pass --force to overwrite")
    snap_dir.mkdir(parents=True, exist_ok=True)

    # 1. Canonical spine (always over every configured repo — it is cheap and
    #    the tool has no subset flag; --repos limits the velocity step only).
    _run_tool(SPINE_TOOL, "--config", str(cfg_path),
              "--out", str(snap_dir / "spine"))

    # 2. Velocity (DDR / churn-waste) unless this is a spine-only cadence.
    if not args.skip_velocity:
        vargs = ["all", "--config", str(cfg_path),
                 "--out", str(snap_dir / "velocity")]
        if args.repos:
            vargs += ["--repos", ",".join(selected)]
        _run_tool(VELOCITY_TOOL, *vargs)

    summary = json.loads((snap_dir / "spine" / "summary.json").read_text())
    total_commits = sum(v["commits"] for v in summary.values())
    total_ins = sum(v["ins"] for v in summary.values())
    total_dels = sum(v["dels"] for v in summary.values())

    repos_meta = {}
    for r in cfg.repos:
        origin_ref = f"refs/remotes/origin/{r.default_branch}"
        repos_meta[r.name] = {
            "path": str(r.path),
            "default_branch": r.default_branch,
            "head": _git_sha(r.path, "HEAD"),
            "origin_ref": origin_ref,
            "origin_sha": _git_sha(r.path, origin_ref),
        }

    vel_meta = None
    res_path = snap_dir / "velocity" / "results.json"
    if not args.skip_velocity and res_path.is_file():
        res = json.loads(res_path.read_text())
        vel_meta = {
            "blame_ref_policy": cfg.blame_ref,
            "portfolio": res["portfolio"],
            "per_repo": {
                name: {k: rr.get(k) for k in (
                    "durable_delivery_rate", "churn_waste_share",
                    "source_ins_total", "durable_source_lines",
                    "generated_ins_total")}
                for name, rr in res["repos"].items()},
        }

    meta = {
        "schema": SNAPSHOT_SCHEMA,
        "snapshot_date": snap_date,
        "client": cfg.client,
        "config_path": str(cfg_path),
        "config_digest": digest,
        "previous_snapshot": prev_name,
        "previous_config_digest": prev_digest,
        "config_digest_mismatch_forced": bool(mismatch),
        "blame_ref_policy": cfg.blame_ref,
        "date_field": cfg.date_field,
        "placeholder_cutoff": cfg.placeholder_cutoff,
        "repos_selected": selected,
        "skip_velocity": bool(args.skip_velocity),
        "tools": {"spine": str(SPINE_TOOL), "velocity": str(VELOCITY_TOOL)},
        "repos": repos_meta,
        "spine": {
            "per_repo": summary,
            "total_commits": total_commits,
            "total_ins": total_ins,
            "total_dels": total_dels,
            "total_net": total_ins - total_dels,
        },
        "velocity": vel_meta,
    }
    (snap_dir / "snapshot.json").write_text(
        json.dumps(meta, indent=1, sort_keys=True) + "\n")

    if vel_meta:
        vel_note = (f"portfolio DDR={vel_meta['portfolio']['durable_delivery_rate']} "
                    f"waste={vel_meta['portfolio']['churn_waste_share']}")
    else:
        vel_note = ("velocity skipped (spine-only)" if args.skip_velocity
                    else "velocity results missing")
    print(f"snapshot {snap_date}: {total_commits} canonical commits across "
          f"{len(summary)} repos; {vel_note} -> {snap_dir}")


# ---------------- delta ----------------

def _weekly_commits(snap_dir: Path, name: str) -> dict[str, int]:
    p = snap_dir / "spine" / "manifests" / f"{name}_weekly.json"
    if not p.is_file():
        return {}
    return {row["week"]: row["commits"] for row in json.loads(p.read_text())}


def _g(d, k):
    return d.get(k) if isinstance(d, dict) else None


def cmd_delta(args) -> None:
    cfg_path = Path(args.config).resolve() if args.config else find_config()
    cfg = load_config(cfg_path)
    base = _base_dir(args, cfg)
    from_dir = _resolve_snapshot(base, args.from_)
    to_dir = _resolve_snapshot(base, args.to)

    A, B = _meta(from_dir), _meta(to_dir)
    fd, td = A["snapshot_date"], B["snapshot_date"]
    sa = json.loads((from_dir / "spine" / "summary.json").read_text())
    sb = json.loads((to_dir / "spine" / "summary.json").read_text())

    # ---- spine movement ----
    repos = sorted(set(sa) | set(sb))
    per_repo = {}
    for name in repos:
        a, b = sa.get(name), sb.get(name)
        wa = _weekly_commits(from_dir, name)
        wb = _weekly_commits(to_dir, name)
        per_repo[name] = {
            "commits": _mv(_g(a, "commits"), _g(b, "commits")),
            "ins": _mv(_g(a, "ins"), _g(b, "ins")),
            "dels": _mv(_g(a, "dels"), _g(b, "dels")),
            "net": _mv(_g(a, "net"), _g(b, "net")),
            "weeks_touched_by_new_commits":
                sorted(w for w, c in wb.items() if c > wa.get(w, 0)),
            "new_weeks": sorted(set(wb) - set(wa)),
        }

    def tot(s, k):
        return sum(v[k] for v in s.values())

    spine_delta = {
        "total_commits": _mv(tot(sa, "commits"), tot(sb, "commits")),
        "total_ins": _mv(tot(sa, "ins"), tot(sb, "ins")),
        "total_dels": _mv(tot(sa, "dels"), tot(sb, "dels")),
        "per_repo": per_repo,
    }

    # ---- velocity movement (absolute percentage points) ----
    va, vb = A.get("velocity"), B.get("velocity")
    vel: dict = {"available": {"from": bool(va), "to": bool(vb)}}
    if va and vb:
        vel["portfolio"] = {
            "ddr": _mv_pp(_g(va["portfolio"], "durable_delivery_rate"),
                          _g(vb["portfolio"], "durable_delivery_rate")),
            "churn_waste": _mv_pp(_g(va["portfolio"], "churn_waste_share"),
                                  _g(vb["portfolio"], "churn_waste_share")),
        }
        names = sorted(set(va["per_repo"]) | set(vb["per_repo"]))
        vel["per_repo"] = {}
        for n in names:
            ra, rb = va["per_repo"].get(n), vb["per_repo"].get(n)
            vel["per_repo"][n] = {
                "ddr": _mv_pp(_g(ra, "durable_delivery_rate"),
                              _g(rb, "durable_delivery_rate")),
                "churn_waste": _mv_pp(_g(ra, "churn_waste_share"),
                                      _g(rb, "churn_waste_share")),
                "source_ins": _mv(_g(ra, "source_ins_total"),
                                  _g(rb, "source_ins_total")),
                "durable_source_lines": _mv(_g(ra, "durable_source_lines"),
                                            _g(rb, "durable_source_lines")),
            }
    else:
        vel["note"] = ("velocity not captured in one or both snapshots "
                       "(spine-only --skip-velocity cadence); DDR / "
                       "churn-waste movement unavailable — take a full "
                       "snapshot to re-measure.")

    # ---- new weeks: source vs generated insertions (from the to-snapshot) ----
    nw = {}
    for name in repos:
        weeks = per_repo[name]["new_weeks"]
        if not weeks:
            continue
        p = to_dir / "velocity" / f"numstat_{name}.json"
        if not p.is_file():
            nw[name] = {"weeks": weeks,
                        "note": "numstat not captured in the to-snapshot"}
            continue
        ns = json.loads(p.read_text())
        src = sum(ns.get(w, {}).get("src_ins", 0) for w in weeks)
        gen = sum(ns.get(w, {}).get("gen_ins", 0) for w in weeks)
        nw[name] = {"weeks": weeks, "src_ins": src, "gen_ins": gen,
                    "generated_share":
                        round(gen / (src + gen), 4) if (src + gen) else None}

    # ---- required caveats (auto-included, never optional) ----
    digest_match = A["config_digest"] == B["config_digest"]
    bra, brb = A.get("blame_ref_policy"), B.get("blame_ref_policy")
    blame_match = bra == brb
    caveats = [
        ("Recent-code inflation (right-censoring): young lines have not had "
         "time to die, so the newest weeks' DDR always reads high — survival "
         "is measured at the blame ref as of the snapshot. Never celebrate a "
         "DDR uptick driven purely by fresh code; compare matched-age windows "
         "when possible (windows of equal age at measurement time)."),
        (f"Blame-ref policy: deltas are only meaningful when both snapshots "
         f"used the same [canonical].blame_ref. from={bra!r}, to={brb!r} — "
         + ("match." if blame_match
            else "MISMATCH: these DDR deltas are not comparable.")),
        ("Churn-waste stays GROSS non-survival — an upper bound on true "
         "rework (refactor moves count as line deaths)."),
    ]
    if not digest_match:
        caveats.append(
            "Config digest MISMATCH between snapshots (methodology drift): "
            "engagement.toml changed between the two runs; treat every "
            "movement in this report as non-comparable until a fresh "
            "baseline is established.")

    obj = {
        "schema": DELTA_SCHEMA,
        "client": B.get("client"),
        "from": {"snapshot_date": fd, "path": str(from_dir),
                 "config_digest": A["config_digest"], "blame_ref": bra},
        "to": {"snapshot_date": td, "path": str(to_dir),
               "config_digest": B["config_digest"], "blame_ref": brb},
        "config_digest_match": digest_match,
        "blame_ref_match": blame_match,
        "spine": spine_delta,
        "velocity": vel,
        "new_weeks_source_vs_generated": nw,
        "caveats": caveats,
    }

    # ---- render markdown ----
    lines = [
        f"# Delta re-baseline: {fd} -> {td}",
        "",
        f"- Client: {B.get('client', '?')}",
        f"- From snapshot: {fd} (config digest `{A['config_digest'][:12]}`, "
        f"blame_ref `{bra}`)",
        f"- To snapshot: {td} (config digest `{B['config_digest'][:12]}`, "
        f"blame_ref `{brb}`)",
        f"- Config digest: "
        + ("match" if digest_match
           else "**MISMATCH — methodology drift, deltas unreliable**"),
        "",
        "## Spine movement (canonical commits)",
        "",
        "| repo | commits | delta | ins | dels | weeks touched by new commits "
        "| new weeks |",
        "|---|---|---|---|---|---|---|",
    ]
    for name in repos:
        r = per_repo[name]
        lines.append(
            f"| {name} "
            f"| {_fnum(r['commits']['from'])} -> {_fnum(r['commits']['to'])} "
            f"| {_fdelta(r['commits']['delta'])} "
            f"| {_fnum(r['ins']['from'])} -> {_fnum(r['ins']['to'])} "
            f"| {_fnum(r['dels']['from'])} -> {_fnum(r['dels']['to'])} "
            f"| {', '.join(r['weeks_touched_by_new_commits']) or '-'} "
            f"| {', '.join(r['new_weeks']) or '-'} |")
    tc = spine_delta["total_commits"]
    lines += [
        "",
        f"Portfolio: {_fnum(tc['from'])} -> {_fnum(tc['to'])} canonical "
        f"commits ({_fdelta(tc['delta'])}); "
        f"ins {_fnum(spine_delta['total_ins']['from'])} -> "
        f"{_fnum(spine_delta['total_ins']['to'])}; "
        f"dels {_fnum(spine_delta['total_dels']['from'])} -> "
        f"{_fnum(spine_delta['total_dels']['to'])}.",
        "",
        "## DDR / churn-waste movement (absolute pp)",
        "",
    ]
    if va and vb:
        lines += ["| scope | DDR | delta (pp) | churn-waste | delta (pp) |",
                  "|---|---|---|---|---|"]
        p = vel["portfolio"]
        lines.append(
            f"| portfolio "
            f"| {_fnum(p['ddr']['from'])} -> {_fnum(p['ddr']['to'])} "
            f"| {_fpp(p['ddr']['delta_pp'])} "
            f"| {_fnum(p['churn_waste']['from'])} -> "
            f"{_fnum(p['churn_waste']['to'])} "
            f"| {_fpp(p['churn_waste']['delta_pp'])} |")
        for n in sorted(vel["per_repo"]):
            rr = vel["per_repo"][n]
            lines.append(
                f"| {n} "
                f"| {_fnum(rr['ddr']['from'])} -> {_fnum(rr['ddr']['to'])} "
                f"| {_fpp(rr['ddr']['delta_pp'])} "
                f"| {_fnum(rr['churn_waste']['from'])} -> "
                f"{_fnum(rr['churn_waste']['to'])} "
                f"| {_fpp(rr['churn_waste']['delta_pp'])} |")
    else:
        lines.append(vel["note"])
    lines += ["", "## New weeks: source vs generated insertions", ""]
    if nw:
        lines += ["| repo | new weeks | src ins | gen ins | generated share |",
                  "|---|---|---|---|---|"]
        for name in sorted(nw):
            e = nw[name]
            if "note" in e:
                lines.append(f"| {name} | {', '.join(e['weeks'])} | n/a | n/a "
                             f"| {e['note']} |")
            else:
                lines.append(f"| {name} | {', '.join(e['weeks'])} "
                             f"| {e['src_ins']} | {e['gen_ins']} "
                             f"| {_fnum(e['generated_share'])} |")
    else:
        lines.append("(no new weeks between the two snapshots)")
    lines += ["",
              "## Required caveats (auto-included; keep in any client-facing "
              "copy)",
              ""]
    lines += [f"- {c}" for c in caveats]
    lines.append("")

    base.mkdir(parents=True, exist_ok=True)
    md_path = base / f"delta-{fd}-to-{td}.md"
    json_path = base / f"delta-{fd}-to-{td}.json"
    md_path.write_text("\n".join(lines))
    json_path.write_text(json.dumps(obj, indent=1, sort_keys=True) + "\n")

    if va and vb:
        w = vel["portfolio"]["churn_waste"]
        headline = (f"portfolio waste {_fnum(w['from'])} -> {_fnum(w['to'])} "
                    f"({_fpp(w['delta_pp'])} pp)")
    else:
        headline = "velocity movement unavailable (spine-only snapshot)"
    print(f"delta {fd} -> {td}: {_fdelta(tc['delta'])} canonical commits; "
          f"{headline}")
    print(f"wrote {md_path} and {json_path}")


# ---------------- list ----------------

def cmd_list(args) -> None:
    cfg_path = Path(args.config).resolve() if args.config else find_config()
    cfg = load_config(cfg_path)
    base = _base_dir(args, cfg)
    snaps = _snapshots(base)
    if not snaps:
        print(f"no snapshots under {base / 'snapshots'}")
        return
    print(f"{'date':<12} {'commits':>7} {'ddr':>7} {'waste':>7}  "
          f"{'digest':<12}  repos")
    for s in snaps:
        m = _meta(s)
        v = m.get("velocity")
        ddr = _g(_g(v, "portfolio"), "durable_delivery_rate")
        waste = _g(_g(v, "portfolio"), "churn_waste_share")
        repos = " ".join(
            f"{n}@{(i.get('head') or '?')[:7]}"
            for n, i in sorted(m.get("repos", {}).items()))
        print(f"{s.name:<12} {m['spine']['total_commits']:>7} "
              f"{('-' if ddr is None else ddr):>7} "
              f"{('-' if waste is None else waste):>7}  "
              f"{m['config_digest'][:12]}  {repos}")


# ---------------- CLI ----------------

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="rebaseline.py",
                                 description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p):
        p.add_argument("--config", help="engagement.toml path "
                                        "(default: nearest, walking upward)")
        p.add_argument("--out", help="rebaseline dir "
                                     "(default <engagement root>/rebaseline)")

    ps = sub.add_parser("snapshot",
                        help="run spine (+ velocity) into a dated snapshot")
    common(ps)
    ps.add_argument("--date", help="snapshot date YYYY-MM-DD (default: today; "
                                   "always recorded in snapshot.json so paths "
                                   "stay explicit)")
    ps.add_argument("--repos", help="comma-separated subset for the velocity "
                                    "step (blame is the slow step; the spine "
                                    "always covers every configured repo)")
    ps.add_argument("--skip-velocity", action="store_true",
                    help="spine-only snapshot (cheap weekly cadence)")
    ps.add_argument("--force", action="store_true",
                    help="proceed despite a config-digest mismatch or an "
                         "existing snapshot for the same date")

    pd = sub.add_parser("delta",
                        help="compare two snapshots and report movement")
    common(pd)
    pd.add_argument("--from", dest="from_", required=True, metavar="FROM",
                    help="snapshot date or path")
    pd.add_argument("--to", default="latest",
                    help="snapshot date, path, or 'latest' (default)")

    pl = sub.add_parser("list",
                        help="table of snapshots (dates, shas, totals)")
    common(pl)

    args = ap.parse_args(argv)
    try:
        {"snapshot": cmd_snapshot,
         "delta": cmd_delta,
         "list": cmd_list}[args.cmd](args)
    except (ValueError, RuntimeError, OSError) as e:
        print(f"FATAL: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
