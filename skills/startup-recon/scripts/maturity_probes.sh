#!/usr/bin/env bash
# maturity_probes.sh -- offline engineering-maturity probes for every repo in
# engagement.toml. No network and no gh: everything is derived from the local
# clones (git metadata + tracked files). Idempotent: rewrites
# <out>/probes.json and <out>/maturity-scorecard.md on every run.
# Every probe degrades gracefully (missing package.json etc. => "n/a").
set -euo pipefail

PROG="maturity_probes.sh"

usage() {
  cat <<'USAGE'
usage: maturity_probes.sh [--config PATH] [--out DIR]

Fully offline maturity probes (no gh, no network) over the local clones
listed in engagement.toml. Emits:
  <out>/probes.json              machine-readable probe results per repo
  <out>/maturity-scorecard.md    one table row per repo

Probes per repo:
  - tracked LOC (git ls-files + line counts, per-file cap guard) and
    primary languages by extension share
  - test file count + test/LOC ratio (globs: *test*, *spec*, __tests__)
  - CI workflow count (.github/workflows/*.yml|yaml)
  - tsconfig strict flags (strict, noImplicitAny, strictNullChecks)
  - typegen script presence (package.json scripts: gen/typegen/supabase gen)
  - migrations count (supabase/migrations, migrations/, db/migrate)
  - serverless/edge function count (supabase/functions/*, api/, functions/)
  - RLS heuristics in SQL: USING (true) count, bare auth.uid() vs
    (select auth.uid())
  - observability deps (sentry, posthog, datadog, opentelemetry, ...)
  - agent-guidance files (CLAUDE.md, .cursorrules, AGENTS.md,
    .github/copilot-instructions.md)
  - hand-maintained generated-type risk (largest types.ts-like file)
  - bot-authorship share from git log identities (% bot commits,
    distinct human identities)
  - lockfile / package-manager detection

options:
  --config PATH   engagement.toml (default: nearest one walking upward)
  --out DIR       output directory (default: ./recon)
  -h, --help      show this help
USAGE
}

die() { printf '%s\n' "[$PROG] ERROR: $*" >&2; exit 1; }

CONFIG=""
OUT="./recon"

while [ $# -gt 0 ]; do
  case "$1" in
    --config) CONFIG="${2:?--config needs a path}"; shift 2 ;;
    --out)    OUT="${2:?--out needs a dir}"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) die "unknown flag: $1 (see --help)" ;;
  esac
done

if [ -z "$CONFIG" ]; then
  d="$(pwd)"
  while :; do
    if [ -f "$d/engagement.toml" ]; then CONFIG="$d/engagement.toml"; break; fi
    [ "$d" = "/" ] && break
    d="$(dirname "$d")"
  done
  [ -n "$CONFIG" ] || die "no engagement.toml found upward from $(pwd); pass --config PATH"
fi
[ -f "$CONFIG" ] || die "config not found: $CONFIG"
command -v python3 >/dev/null 2>&1 || die "python3 (>=3.11 for tomllib) is required"
command -v git >/dev/null 2>&1 || die "git is required"

mkdir -p "$OUT"

exec python3 - "$CONFIG" "$OUT" <<'PYPROBES'
import json
import re
import subprocess
import sys
import tomllib
from datetime import datetime, timezone
from pathlib import Path

CFG = Path(sys.argv[1]).resolve()
OUT = Path(sys.argv[2])
OUT.mkdir(parents=True, exist_ok=True)

MAX_FILE_BYTES = 2_000_000  # per-file cap guard: skip giant/generated blobs

with open(CFG, "rb") as fh:
    RAW_CFG = tomllib.load(fh)
ROOT = CFG.parent

repos = []
for r in RAW_CFG.get("repos") or []:
    name = str(r.get("name") or "")
    p = str(r.get("path") or "")
    if not name or not p:
        continue
    pp = Path(p)
    repos.append((name, (pp if pp.is_absolute() else ROOT / pp)))
if not repos:
    sys.exit("maturity_probes: engagement.toml has no [[repos]] entries with name+path")


def git(repo, *args):
    p = subprocess.run(["git", "-C", str(repo), *args],
                       capture_output=True, text=True)
    if p.returncode != 0:
        msg = (p.stderr or "git failed").strip().splitlines()
        raise RuntimeError(msg[0] if msg else "git failed")
    return p.stdout


TEST_DIR = re.compile(r"(^|/)(tests?|__tests__|specs?)(/|$)", re.I)
TEST_FILE = re.compile(r"(^|[._-])(test|spec)s?[._-]|^test_", re.I)


def is_test_path(rel):
    base = rel.rsplit("/", 1)[-1]
    return bool(TEST_DIR.search(rel) or TEST_FILE.search(base))


BOT_NAME = re.compile(
    r"gpt-engineer|lovable|cursor|codex|devin|copilot|dependabot|renovate|\[bot\]",
    re.I)


def is_bot(name, email):
    if BOT_NAME.search(name) or BOT_NAME.search(email):
        return True
    e = email.strip().lower()
    if e.startswith("bot@") or ".bot@" in e or "+bot@" in e:
        return True
    # platform/service noreply identities count as bots; personal GitHub
    # noreply addresses (user@users.noreply.github.com) count as human.
    if "noreply" in e and not e.endswith("@users.noreply.github.com"):
        return True
    return False


STRICT_FLAGS = ("strict", "noImplicitAny", "strictNullChecks")


def parse_jsonc(text):
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    text = re.sub(r"^\s*//.*$", "", text, flags=re.M)
    text = re.sub(r",\s*([}\]])", r"\1", text)
    return json.loads(text)


TYPEGEN_CMD = re.compile(
    r"typegen|supabase\s+gen|gen[:._-]?types|types[:._-]?gen|graphql-codegen|openapi",
    re.I)
TYPEGEN_NAME = re.compile(r"(^|[:._-])gen", re.I)
OBS_MARKERS = ("sentry", "posthog", "datadog", "opentelemetry", "dd-trace",
               "newrelic", "honeycomb", "logrocket")
GUIDANCE_FILES = ("CLAUDE.md", ".cursorrules", "AGENTS.md",
                  ".github/copilot-instructions.md", ".cursor/rules")
LOCKFILES = (("pnpm-lock.yaml", "pnpm"), ("bun.lockb", "bun"),
             ("bun.lock", "bun"), ("yarn.lock", "yarn"),
             ("package-lock.json", "npm"), ("poetry.lock", "poetry"),
             ("uv.lock", "uv"), ("Pipfile.lock", "pipenv"),
             ("Cargo.lock", "cargo"), ("Gemfile.lock", "bundler"),
             ("go.sum", "go modules"))
TYPES_FILE = re.compile(r"(^|/)types\.ts$|types\.gen\.ts$|database\.types\.ts$|[._-]types\.ts$", re.I)


def probe(path):
    out = {
        "path": str(path), "error": None,
        "loc": "n/a", "languages": "n/a", "tests": "n/a",
        "ci_workflows": "n/a", "tsconfig": "n/a", "typegen_scripts": "n/a",
        "migrations": "n/a", "serverless_functions": "n/a", "rls": "n/a",
        "observability": "n/a", "agent_guidance": "n/a",
        "generated_type_risk": "n/a", "bot_share": "n/a",
        "package_manager": "n/a", "lockfiles": "n/a",
    }
    if not path.is_dir():
        out["error"] = "path does not exist"
        return out
    try:
        ls = git(path, "ls-files", "-z")
    except Exception as e:
        out["error"] = "not a readable git repo: " + str(e)
        return out
    files = [f for f in ls.split("\0") if f]

    # -- tracked LOC + language share + tests (per-file cap guard) --------
    lines_by_ext = {}
    total = counted = skipped = 0
    test_files = test_lines = 0
    for rel in files:
        fp = path / rel
        try:
            if fp.stat().st_size > MAX_FILE_BYTES:
                skipped += 1
                continue
            blob = fp.read_bytes()
        except OSError:
            skipped += 1
            continue
        if b"\0" in blob[:8192]:  # binary
            skipped += 1
            continue
        n = blob.count(b"\n")
        if blob and not blob.endswith(b"\n"):
            n += 1
        counted += 1
        total += n
        ext = Path(rel).suffix.lower() or "(none)"
        lines_by_ext[ext] = lines_by_ext.get(ext, 0) + n
        if is_test_path(rel):
            test_files += 1
            test_lines += n
    out["loc"] = {"tracked_files": len(files), "counted_files": counted,
                  "skipped_large_or_binary": skipped, "total_lines": total,
                  "per_file_cap_bytes": MAX_FILE_BYTES}
    top = sorted(lines_by_ext.items(), key=lambda kv: (-kv[1], kv[0]))[:5]
    out["languages"] = [
        {"ext": e, "lines": n,
         "share_pct": round(100.0 * n / total, 1) if total else 0.0}
        for e, n in top]
    out["tests"] = {"test_files": test_files, "test_lines": test_lines,
                    "test_loc_ratio": round(test_lines / total, 4) if total else 0.0}

    # -- CI workflows ------------------------------------------------------
    out["ci_workflows"] = sum(
        1 for f in files
        if f.startswith(".github/workflows/") and f.endswith((".yml", ".yaml")))

    # -- tsconfig strict flags ---------------------------------------------
    ts_files = [f for f in files if re.search(r"(^|/)tsconfig[^/]*\.json$", f)]
    if ts_files:
        flags = {k: None for k in STRICT_FLAGS}
        parsed_any = False
        for f in sorted(ts_files, key=lambda x: (x.count("/"), x)):
            try:
                data = parse_jsonc((path / f).read_text(errors="replace"))
                co = (data or {}).get("compilerOptions") or {}
                parsed_any = True
            except Exception:
                continue
            for k in STRICT_FLAGS:
                if k in co and flags[k] is None:
                    flags[k] = bool(co[k])
        ts_out = {"files": ts_files, "parsed": parsed_any}
        ts_out.update(flags)
        out["tsconfig"] = ts_out

    # -- typegen scripts + JS observability deps ---------------------------
    pkg_files = [f for f in files
                 if f.rsplit("/", 1)[-1] == "package.json"
                 and "node_modules" not in f]
    obs = set()
    if pkg_files:
        typegen = []
        for f in pkg_files:
            try:
                pkg = json.loads((path / f).read_text(errors="replace"))
            except Exception:
                continue
            if not isinstance(pkg, dict):
                continue
            scripts = pkg.get("scripts") or {}
            if isinstance(scripts, dict):
                for sname, scmd in scripts.items():
                    if TYPEGEN_NAME.search(str(sname)) or TYPEGEN_CMD.search(str(scmd)):
                        typegen.append((str(sname) + ": " + str(scmd))[:120])
            for sect in ("dependencies", "devDependencies", "peerDependencies"):
                deps = pkg.get(sect) or {}
                if isinstance(deps, dict):
                    for dep in deps:
                        dl = str(dep).lower()
                        for marker in OBS_MARKERS:
                            if marker in dl:
                                obs.add(str(dep))
        out["typegen_scripts"] = typegen  # [] = package.json exists, none found

    # -- python observability deps ----------------------------------------
    for f in files:
        base = f.rsplit("/", 1)[-1].lower()
        if (base.startswith("requirements") and base.endswith(".txt")) \
                or base == "pyproject.toml":
            try:
                txt = (path / f).read_text(errors="replace").lower()
            except OSError:
                continue
            for marker in OBS_MARKERS:
                if marker in txt:
                    obs.add(marker)
    out["observability"] = sorted(obs)

    # -- migrations ---------------------------------------------------------
    mig_files = []
    mig_dirs = set()
    for f in files:
        m = re.search(r"(^|/)(migrations|db/migrate)/", f)
        if m:
            mig_files.append(f)
            mig_dirs.add(f[:m.end(2)].lstrip("/"))
    out["migrations"] = {"count": len(mig_files), "dirs": sorted(mig_dirs)}

    # -- serverless / edge functions ----------------------------------------
    sup_fns = set()
    api_files = 0
    fn_entries = set()
    for f in files:
        m = re.match(r"supabase/functions/([^/]+)/", f)
        if m and m.group(1) != "_shared":
            sup_fns.add(m.group(1))
        if re.match(r"(api|pages/api|src/pages/api)/", f):
            api_files += 1
        m = re.match(r"(netlify/functions|functions)/([^/]+)", f)
        if m:
            fn_entries.add(m.group(2))
    out["serverless_functions"] = {
        "supabase_functions": sorted(sup_fns),
        "api_route_files": api_files,
        "functions_dir_entries": len(fn_entries),
        "count": len(sup_fns) + api_files + len(fn_entries),
    }

    # -- RLS heuristics over tracked SQL ------------------------------------
    sql_files = [f for f in files if f.lower().endswith(".sql")]
    using_true = bare = wrapped = 0
    for f in sql_files:
        try:
            txt = (path / f).read_text(errors="replace")
        except OSError:
            continue
        using_true += len(re.findall(r"\busing\s*\(\s*true\s*\)", txt, re.I))
        all_uid = len(re.findall(r"\bauth\.uid\s*\(\s*\)", txt, re.I))
        wr = len(re.findall(r"\(\s*select\s+auth\.uid\s*\(\s*\)", txt, re.I))
        wrapped += wr
        bare += max(all_uid - wr, 0)
    out["rls"] = {"sql_files": len(sql_files), "using_true": using_true,
                  "auth_uid_bare": bare, "auth_uid_wrapped": wrapped}

    # -- agent-guidance files ------------------------------------------------
    out["agent_guidance"] = [g for g in GUIDANCE_FILES if (path / g).exists()]

    # -- hand-maintained generated-type risk ---------------------------------
    biggest = None
    for f in files:
        if not TYPES_FILE.search(f):
            continue
        try:
            sz = (path / f).stat().st_size
        except OSError:
            continue
        if biggest is None or sz > biggest[1]:
            biggest = (f, sz)
    if biggest:
        try:
            nl = (path / biggest[0]).read_bytes().count(b"\n")
        except OSError:
            nl = 0
        out["generated_type_risk"] = {"file": biggest[0], "bytes": biggest[1],
                                      "lines": nl}

    # -- bot-authorship share -------------------------------------------------
    try:
        log = git(path, "log", "--format=%an|%ae")
    except Exception:
        pass  # empty repo etc. -> stays "n/a"
    else:
        total_c = bot_c = 0
        humans = set()
        bots = set()
        for line in log.splitlines():
            if not line.strip():
                continue
            an, _, ae = line.partition("|")
            total_c += 1
            if is_bot(an, ae):
                bot_c += 1
                bots.add(an.strip() + " <" + ae.strip() + ">")
            else:
                humans.add((an.strip().lower(), ae.strip().lower()))
        out["bot_share"] = {
            "total_commits": total_c, "bot_commits": bot_c,
            "bot_commit_pct": round(100.0 * bot_c / total_c, 1) if total_c else 0.0,
            "distinct_human_identities": len(humans),
            "bot_identities": sorted(bots),
        }

    # -- lockfile / package-manager -------------------------------------------
    tracked = set(files)
    found = [(lock, mgr) for lock, mgr in LOCKFILES if lock in tracked]
    if not found:  # nested fallback (monorepo packages)
        for lock, mgr in LOCKFILES:
            if any(f.endswith("/" + lock) for f in files):
                found.append((lock + " (nested)", mgr))
    out["lockfiles"] = [lock for lock, _ in found]
    out["package_manager"] = found[0][1] if found else "unknown"
    return out


results = {}
for name, path in repos:
    results[name] = probe(path)

doc = {
    "schema": "startup-recon.probes/v1",
    "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "client": str(RAW_CFG.get("client") or ROOT.name),
    "config": str(CFG),
    "repo_count": len(repos),
    "repos": results,
}
(OUT / "probes.json").write_text(json.dumps(doc, indent=2) + "\n")


def row_cells(r):
    def dget(v, key, fmt=str):
        return fmt(v[key]) if isinstance(v, dict) else "-"

    loc_s = dget(r["loc"], "total_lines", lambda x: format(x, ","))
    lang_s = "-"
    if isinstance(r["languages"], list) and r["languages"]:
        t = r["languages"][0]
        ext = t["ext"].lstrip(".") or "none"
        lang_s = ext + " " + str(int(round(t["share_pct"]))) + "%"
    tf_s = dget(r["tests"], "test_files")
    tr_s = dget(r["tests"], "test_loc_ratio", lambda x: format(x, ".3f"))
    ci_s = str(r["ci_workflows"]) if r["ci_workflows"] != "n/a" else "-"
    ts = r["tsconfig"]
    if isinstance(ts, dict):
        s = ts.get("strict")
        ts_s = "strict" if s else ("loose" if s is False else "?")
    else:
        ts_s = "-"
    tg = r["typegen_scripts"]
    tg_s = str(len(tg)) if isinstance(tg, list) else "-"
    mig_s = dget(r["migrations"], "count")
    fns_s = dget(r["serverless_functions"], "count")
    rls = r["rls"]
    if isinstance(rls, dict) and rls["sql_files"]:
        ut_s = str(rls["using_true"])
        bu_s = str(rls["auth_uid_bare"])
    else:
        ut_s = bu_s = "-"
    obs = r["observability"]
    obs_s = str(len(obs)) if isinstance(obs, list) else "-"
    ag = r["agent_guidance"]
    ag_s = str(len(ag)) if isinstance(ag, list) else "-"
    bs = r["bot_share"]
    bot_s = dget(bs, "bot_commit_pct", lambda x: str(int(round(x))) + "%")
    hu_s = dget(bs, "distinct_human_identities")
    pm_s = str(r["package_manager"]) if r["package_manager"] != "n/a" else "-"
    return [loc_s, lang_s, tf_s, tr_s, ci_s, ts_s, tg_s, mig_s, fns_s,
            ut_s, bu_s, obs_s, ag_s, bot_s, hu_s, pm_s]


hdr = ["Repo", "LOC", "Top lang", "Test files", "Test/LOC", "CI wf",
       "TS strict", "Typegen", "Migrations", "Fns", "USING(true)",
       "bare uid()", "Obs deps", "Agent files", "Bot %", "Humans", "Pkg mgr"]
md = ["# Maturity scorecard", "",
      "Client: `" + doc["client"] + "` -- generated " + doc["generated_at"]
      + " (offline probes; detail in `probes.json`)", "",
      "| " + " | ".join(hdr) + " |",
      "|" + "---|" * len(hdr)]
for name, r in results.items():
    if r["error"]:
        cells = ["(error: " + r["error"] + ")"] + ["-"] * (len(hdr) - 2)
    else:
        cells = row_cells(r)
    md.append("| " + " | ".join([name] + cells) + " |")
md += [
    "",
    "Notes:",
    "- LOC counts tracked text files only; files over "
    + str(MAX_FILE_BYTES) + " bytes or binary are skipped "
    "(`loc.skipped_large_or_binary` in probes.json).",
    "- Test/LOC = test lines / total tracked lines "
    "(test globs: *test*, *spec*, __tests__).",
    "- Bot % classifies commit identities against agent/platform patterns "
    "(gpt-engineer, lovable, cursor, codex, devin, copilot, dependabot, "
    "renovate, [bot], bot@, non-personal noreply addresses). Personal "
    "`@users.noreply.github.com` addresses count as human.",
    "- USING(true) / bare uid(): permissive-RLS heuristics over tracked .sql. "
    "`USING (true)` policies are effectively public; bare `auth.uid()` "
    "(vs `(select auth.uid())`) is also re-evaluated per row (perf smell).",
    "- `-` = probe not applicable for that repo (e.g. no package.json, no SQL).",
]
(OUT / "maturity-scorecard.md").write_text("\n".join(md) + "\n")

sys.stderr.write("[maturity_probes.sh] wrote " + str(OUT / "probes.json")
                 + " and " + str(OUT / "maturity-scorecard.md")
                 + " (" + str(len(repos)) + " repo(s))\n")
PYPROBES
