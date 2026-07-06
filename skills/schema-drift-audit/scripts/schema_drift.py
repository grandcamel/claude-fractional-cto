#!/usr/bin/env python3
"""Schema drift audit: phantom references, dead schema, stale generated types,
migration sprawl.

AI-assisted codebases drift: code keeps calling tables/functions no migration
ever created (or that a later migration dropped), hand-maintained generated
types files go stale, and migration directories sprawl. This tool makes that
failure mode a repeatable, read-only audit over every repo in the engagement
config.

Per repo it extracts three inventories and diffs them:
  1. TS/JS call sites — `.from('table')` / `.rpc('fn')` plus best-effort raw
     `from <table>` references inside SQL-looking template literals. Call
     sites whose argument is not a string literal are counted separately as
     `dynamic` (regex cannot resolve them; see references/method.md).
  2. The FINAL schema object set — CREATE TABLE / VIEW / MATERIALIZED VIEW /
     FUNCTION, DROP, and ALTER ... RENAME TO statements replayed over the
     migrations directory in filename order. A dropped object is not in the
     final set; a renamed table appears only under its final name.
  3. The generated-types file object list (Tables/Views/Functions keys of a
     Supabase-style types.ts), when configured or detected.

Findings (drift.json + schema-drift.md under <root>/schema-audit/):
  - phantom references — call sites naming objects absent from the final
    schema (the headline finding; spot-check before client reporting).
  - dead schema — final-schema objects no call site references (candidates
    only: external consumers may exist).
  - types-file drift — final schema vs generated types, both directions, plus
    a staleness check (git commit dates when available, else file mtimes).
  - migration sprawl — file/line counts, destructive ops (DROP / DELETE /
    TRUNCATE), rename chains, duplicate CREATEs for the same object,
    out-of-order numeric filename prefixes.
  - resolution rate — resolved literal call sites / literal call sites: the
    extractor-quality metric to publish next to every finding.

Usage:
  schema_drift.py --config engagement.toml [--repos a,b]
                  [--types-file GLOB] [--migrations-dir PATH] [--out DIR]

Deterministic: files walked in sorted order, every list sorted, JSON dumped
with sort_keys — two runs over the same tree are byte-identical. Stdlib only.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "lib"))
from engagement_config import Config, ConfigError, Repo, load_config  # noqa: E402

MIGRATION_DIR_CANDIDATES = ("supabase/migrations", "migrations", "db/migrate")
TYPES_FILE_CANDIDATES = (
    "**/integrations/supabase/types.ts",
    "**/database.types.ts",
    "**/supabase.types.ts",
    "**/types/supabase.ts",
    "**/types/database.ts",
)
CODE_EXT = {".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs"}
SKIP_DIRS = {"node_modules", "dist", "build", "out", ".next", ".git",
             "vendor", "coverage", ".svelte-kit", ".turbo"}

# ---------------- regexes (regex, not AST — limits in references/method.md) --

_QUAL = r"(?:\"?[A-Za-z0-9_]+\"?\.)?"          # optional schema qualifier
_NAME = r"\"?([A-Za-z0-9_]+)\"?"

DDL_CREATE = re.compile(
    r"\bcreate\s+(?:or\s+replace\s+)?(table|view|materialized\s+view|function)"
    r"\s+(?:if\s+not\s+exists\s+)?" + _QUAL + _NAME, re.I)
DDL_DROP = re.compile(
    r"\bdrop\s+(table|view|materialized\s+view|function)\s+"
    r"(?:if\s+exists\s+)?" + _QUAL + _NAME, re.I)
DDL_RENAME = re.compile(
    r"\balter\s+table\s+(?:if\s+exists\s+)?(?:only\s+)?" + _QUAL + _NAME +
    r"\s+rename\s+to\s+" + _NAME, re.I)

DESTRUCTIVE = {
    "drop": re.compile(r"\bdrop\s+(?=\w)", re.I),
    "delete": re.compile(r"\bdelete\s+from\b", re.I),
    "truncate": re.compile(r"\btruncate\b", re.I),
}

# `(?<!Array)` keeps Array.from(...) out of the dynamic-call-site bucket.
CALL_HEAD = re.compile(r"(?<!Array)\.(from|rpc)\s*\(")
LITERAL_NAME = re.compile(r"[A-Za-z0-9_.]+")

TEMPLATE_LITERAL = re.compile(r"`([^`]*)`", re.S)
SQLISH = re.compile(r"\b(select|insert|update|delete)\b", re.I)
RAW_TABLE_REFS = (
    re.compile(r"\b(?:from|join)\s+" + _QUAL + _NAME, re.I),
    re.compile(r"\binsert\s+into\s+" + _QUAL + _NAME, re.I),
    re.compile(r"\bupdate\s+" + _QUAL + _NAME + r"\s+set\b", re.I),
)
SQL_KEYWORDS = {
    "all", "and", "as", "case", "cross", "distinct", "else", "end", "full",
    "group", "inner", "join", "lateral", "left", "limit", "not", "null",
    "offset", "on", "only", "or", "order", "outer", "returning", "right",
    "select", "set", "then", "union", "unnest", "using", "values", "when",
    "where",
}

FUNC_START = re.compile(
    r"\bcreate\s+(?:or\s+replace\s+)?function\s+" + _QUAL + _NAME + r"\s*\(",
    re.I)
DOLLAR_QUOTE = re.compile(r"\$(\w*)\$")
BODY_WRITE = (
    re.compile(r"\binsert\s+into\s+" + _QUAL + _NAME, re.I),
    re.compile(r"\bupdate\s+" + _QUAL + _NAME + r"\s+set\b", re.I),
    re.compile(r"\bdelete\s+from\s+" + _QUAL + _NAME, re.I),
)
BODY_READ = (
    re.compile(r"\bfrom\s+" + _QUAL + _NAME, re.I),
    re.compile(r"\bjoin\s+" + _QUAL + _NAME, re.I),
)
CTE_NAMES = re.compile(r"(?:\bwith|,)\s+\"?(\w+)\"?\s+as\s*\(", re.I)


def _line_of(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


# ---------------- migrations: replay DDL to the final schema ----------------

def find_migrations_dir(repo_path: Path, override: str | None) -> Path | None:
    cands = [override] if override else list(MIGRATION_DIR_CANDIDATES)
    for c in cands:
        d = repo_path / c
        if d.is_dir():
            return d
    return None


def migration_files(mig_dir: Path) -> list[Path]:
    return sorted(p for p in mig_dir.rglob("*.sql") if p.is_file())


def replay_migrations(repo_path: Path, files: list[Path]) -> dict:
    """Apply CREATE/DROP/RENAME in filename order; return the final object
    set plus the raw material for the sprawl stats."""
    relations: dict[str, str] = {}      # name -> table|view|materialized view
    functions: set[str] = set()
    creates: dict[tuple[str, str], dict] = {}   # (namespace, name) -> stats
    rename_events: list[dict] = []

    for f in files:
        rel = f.relative_to(repo_path).as_posix()
        text = f.read_text(errors="ignore")
        events = []
        for m in DDL_CREATE.finditer(text):
            kind = re.sub(r"\s+", " ", m.group(1).lower())
            events.append((m.start(), "create", kind, m.group(2).lower(), None))
        for m in DDL_DROP.finditer(text):
            kind = re.sub(r"\s+", " ", m.group(1).lower())
            events.append((m.start(), "drop", kind, m.group(2).lower(), None))
        for m in DDL_RENAME.finditer(text):
            events.append((m.start(), "rename", "table",
                           m.group(1).lower(), m.group(2).lower()))
        for _, op, kind, name, new in sorted(events):
            ns = "function" if kind == "function" else "relation"
            if op == "create":
                c = creates.setdefault((ns, name),
                                       {"count": 0, "kind": kind, "files": []})
                c["count"] += 1
                c["files"].append(rel)
                if ns == "function":
                    functions.add(name)
                else:
                    relations[name] = kind
            elif op == "drop":
                if ns == "function":
                    functions.discard(name)
                else:
                    relations.pop(name, None)
            else:  # rename (tables/views share the relation namespace)
                rename_events.append({"file": rel, "from": name, "to": new})
                relations[new] = relations.pop(name, "table")

    # rename chains: a -> b -> c collapses into one chain [a, b, c]
    open_chains: dict[str, list[str]] = {}
    chains: list[list[str]] = []
    for ev in rename_events:
        old, new = ev["from"], ev["to"]
        if old in open_chains:
            chain = open_chains.pop(old)
            chain.append(new)
        else:
            chain = [old, new]
            chains.append(chain)
        open_chains[new] = chain

    return {
        "relations": relations,
        "functions": functions,
        "creates": creates,
        "rename_events": rename_events,
        "rename_chains": sorted(chains),
    }


def sprawl_stats(repo_path: Path, files: list[Path], replay: dict) -> dict:
    total_lines = 0
    destructive = {k: 0 for k in DESTRUCTIVE}
    for f in files:
        text = f.read_text(errors="ignore")
        total_lines += len(text.splitlines())
        for k, rx in DESTRUCTIVE.items():
            destructive[k] += len(rx.findall(text))
    destructive["total"] = sum(destructive.values())

    # out-of-order numeric prefixes: applied order is filename order, so a
    # numerically-smaller prefix after a larger one means the naming scheme
    # lies about application order (classic mixed-width timestamp bug).
    out_of_order = []
    running_max = None
    for f in files:
        m = re.match(r"(\d+)", f.name)
        if not m:
            continue
        n = int(m.group(1))
        if running_max is not None and n < running_max:
            out_of_order.append(f.relative_to(repo_path).as_posix())
        running_max = n if running_max is None else max(running_max, n)

    duplicates = [
        {"name": name, "kind": c["kind"], "count": c["count"],
         "files": c["files"]}
        for (_, name), c in sorted(replay["creates"].items(),
                                   key=lambda kv: kv[0])
        if c["count"] > 1
    ]
    return {
        "count": len(files),
        "total_lines": total_lines,
        "destructive_ops": destructive,
        "duplicate_creates": duplicates,
        "rename_chains": replay["rename_chains"],
        "renames": replay["rename_events"],
        "out_of_order_prefixes": {"count": len(out_of_order),
                                  "files": out_of_order},
    }


# ---------------- plpgsql bodies: which tables each function touches --------

def function_bodies(files: list[Path]) -> dict[str, str]:
    """function name -> dollar-quoted body (last definition wins)."""
    bodies: dict[str, str] = {}
    for f in files:
        text = f.read_text(errors="ignore")
        for m in FUNC_START.finditer(text):
            dq = DOLLAR_QUOTE.search(text, m.end())
            if not dq:
                continue
            close = text.find(dq.group(0), dq.end())
            if close < 0:
                continue
            bodies[m.group(1).lower()] = text[dq.end():close]
    return bodies


def tables_touched_by_functions(files: list[Path], functions: set[str],
                                relations: set[str]) -> dict[str, set[str]]:
    """relation -> set of final-schema functions whose body reads/writes it.
    Used to annotate dead-schema candidates (a table only an RPC touches is
    not dead if that RPC is called)."""
    touched: dict[str, set[str]] = defaultdict(set)
    for name, body in function_bodies(files).items():
        if name not in functions:
            continue
        ctes = {m.group(1).lower() for m in CTE_NAMES.finditer(body)}
        for rx in BODY_WRITE + BODY_READ:
            for m in rx.finditer(body):
                t = m.group(1).lower()
                if t in relations and t not in ctes:
                    touched[t].add(name)
    return touched


# ---------------- TS/JS call sites -------------------------------------------

def iter_code_files(repo_path: Path, cfg: Config,
                    exclude: set[Path]) -> list[Path]:
    out = []
    for p in sorted(repo_path.rglob("*")):
        if not p.is_file() or p.suffix.lower() not in CODE_EXT:
            continue
        if p.name.endswith(".d.ts"):
            continue
        relp = p.relative_to(repo_path)
        if any(part in SKIP_DIRS for part in relp.parts[:-1]):
            continue
        if cfg.is_generated(relp.as_posix()):
            continue
        if p.resolve() in exclude:
            continue
        out.append(p)
    return out


def extract_call_sites(repo_path: Path, cfg: Config,
                       exclude: set[Path]) -> tuple[list[dict], list[dict]]:
    """Returns (literal_sites, dynamic_sites). Literal sites carry the
    resolvable object name; dynamic sites carry the argument snippet only."""
    literal: list[dict] = []
    dynamic: list[dict] = []
    for f in iter_code_files(repo_path, cfg, exclude):
        rel = f.relative_to(repo_path).as_posix()
        text = f.read_text(errors="ignore")
        for m in CALL_HEAD.finditer(text):
            method = m.group(1).lower()
            line = _line_of(text, m.start())
            j = m.end()
            while j < len(text) and text[j] in " \t\r\n":
                j += 1
            if j < len(text) and text[j] in "'\"`":
                q = text[j]
                k = text.find(q, j + 1)
                name = text[j + 1:k] if k != -1 else ""
                if name and LITERAL_NAME.fullmatch(name):
                    literal.append({"file": rel, "line": line,
                                    "method": method,
                                    "object": name.split(".")[-1].lower()})
                    continue
            close = text.find(")", j)
            arg = text[j:close] if close != -1 else text[j:j + 60]
            arg = " ".join(arg.split())[:60]
            dynamic.append({"file": rel, "line": line, "method": method,
                            "arg": arg})
        # best-effort: raw table refs inside SQL-looking template literals
        for tm in TEMPLATE_LITERAL.finditer(text):
            body = tm.group(1)
            if not SQLISH.search(body):
                continue
            base = tm.start(1)
            seen_pos: set[int] = set()
            for rx in RAW_TABLE_REFS:
                for rm in rx.finditer(body):
                    p = rm.start(1)
                    if p in seen_pos:
                        continue
                    seen_pos.add(p)
                    name = rm.group(1).lower()
                    if name in SQL_KEYWORDS:
                        continue
                    after = body[rm.end(1):].lstrip("\"")
                    if after.lstrip().startswith("("):
                        continue  # set-returning function, not a table
                    literal.append({"file": rel,
                                    "line": _line_of(text, base + p),
                                    "method": "sql", "object": name})
    literal.sort(key=lambda s: (s["file"], s["line"], s["method"],
                                s["object"]))
    dynamic.sort(key=lambda s: (s["file"], s["line"], s["method"]))
    return literal, dynamic


# ---------------- generated types file ---------------------------------------

def find_types_file(repo_path: Path, override: str | None) -> Path | None:
    globs = [override] if override else list(TYPES_FILE_CANDIDATES)
    for g in globs:
        hits = sorted(p for p in repo_path.glob(g)
                      if p.is_file()
                      and not (set(p.relative_to(repo_path).parts[:-1])
                               & SKIP_DIRS))
        if hits:
            return hits[0]
    return None


def _block_keys(text: str, open_brace: int) -> set[str]:
    """Top-level `name: {` keys inside the brace block starting at
    text[open_brace] == '{'. Generated types files do not put braces inside
    strings, so plain depth tracking is sufficient."""
    keys: set[str] = set()
    key_re = re.compile(r"[\"']?([A-Za-z_][A-Za-z0-9_]*)[\"']?\s*:\s*\{")
    depth, i, n = 0, open_brace, len(text)
    while i < n:
        c = text[i]
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                break
        elif depth == 1:
            m = key_re.match(text, i)
            if m:
                keys.add(m.group(1).lower())
                i = m.end() - 1   # jump to the child '{'; subtree is skipped
                continue
        i += 1
    return keys


def parse_types_file(text: str) -> dict[str, set[str]]:
    blocks = {"Tables": set(), "Views": set(), "Functions": set()}
    for label, acc in blocks.items():
        for m in re.finditer(rf"\b{label}\s*:\s*\{{", text):
            acc |= _block_keys(text, m.end() - 1)
    return {"tables": blocks["Tables"], "views": blocks["Views"],
            "functions": blocks["Functions"]}


# ---------------- staleness ---------------------------------------------------

def _git_last_commit_iso(repo_path: Path, target: Path) -> str | None:
    try:
        out = subprocess.run(
            ["git", "-C", str(repo_path), "log", "-1", "--format=%cI",
             "--", str(target)],
            capture_output=True, text=True)
    except OSError:
        return None
    if out.returncode != 0:
        return None
    return out.stdout.strip() or None


def _mtime_iso(path: Path) -> str:
    return datetime.fromtimestamp(path.stat().st_mtime,
                                  timezone.utc).isoformat(timespec="seconds")


def staleness(repo_path: Path, types_path: Path,
              mig_files: list[Path]) -> dict:
    """types file older than the latest migration => hand-maintained types
    have not been regenerated since the schema last changed."""
    t_git = _git_last_commit_iso(repo_path, types_path)
    m_git = None
    if mig_files:
        m_git = _git_last_commit_iso(repo_path, mig_files[0].parent)
    if t_git and m_git:
        method, t_iso, m_iso = "git", t_git, m_git
    else:
        method = "mtime"
        t_iso = _mtime_iso(types_path)
        m_iso = (max(_mtime_iso(f) for f in mig_files) if mig_files else t_iso)
    stale = datetime.fromisoformat(t_iso) < datetime.fromisoformat(m_iso)
    return {"method": method, "types_last_modified": t_iso,
            "migrations_last_modified": m_iso, "stale": stale}


# ---------------- per-repo audit ---------------------------------------------

DEAD_SCHEMA_NOTE = ("candidates, not definitive: only in-repo call sites were "
                    "scanned; external consumers (other services, BI tools, "
                    "cron SQL) may reference these objects")


def audit_repo(cfg: Config, repo: Repo, migrations_dir: str | None,
               types_glob: str | None) -> dict:
    mig_dir = find_migrations_dir(repo.path, migrations_dir)
    if mig_dir is None:
        looked = migrations_dir or ", ".join(MIGRATION_DIR_CANDIDATES)
        return {"error": f"no migrations dir found (looked for: {looked})"}
    mig_files = migration_files(mig_dir)
    replay = replay_migrations(repo.path, mig_files)
    relations: dict[str, str] = replay["relations"]
    functions: set[str] = replay["functions"]

    types_path = find_types_file(repo.path, types_glob)
    exclude = {types_path.resolve()} if types_path else set()
    literal, dynamic = extract_call_sites(repo.path, cfg, exclude)

    # resolution: .from()/raw-sql against relations, .rpc() against functions
    referenced: set[tuple[str, str]] = set()
    resolved_sites, phantom_sites = 0, []
    for s in literal:
        ns = "function" if s["method"] == "rpc" else "relation"
        ok = (s["object"] in functions if ns == "function"
              else s["object"] in relations)
        referenced.add((ns, s["object"]))
        if ok:
            resolved_sites += 1
        else:
            phantom_sites.append(s)

    phantoms: dict[tuple[str, str], list[str]] = defaultdict(list)
    for s in phantom_sites:
        ns = "function" if s["method"] == "rpc" else "relation"
        phantoms[(ns, s["object"])].append(f"{s['file']}:{s['line']}")
    phantom_refs = [
        {"name": name, "namespace": ns, "count": len(sites),
         "sites": sorted(sites)}
        for (ns, name), sites in sorted(phantoms.items(),
                                        key=lambda kv: (kv[0][1], kv[0][0]))
    ]

    touched = tables_touched_by_functions(mig_files, functions,
                                          set(relations))
    dead = []
    for name, kind in sorted(relations.items()):
        if ("relation", name) not in referenced:
            dead.append({"name": name, "kind": kind,
                         "touched_by_functions": sorted(touched.get(name,
                                                                    ()))})
    for name in sorted(functions):
        if ("function", name) not in referenced:
            dead.append({"name": name, "kind": "function",
                         "touched_by_functions": []})
    dead.sort(key=lambda d: d["name"])

    types_report = None
    if types_path:
        types_objs = parse_types_file(types_path.read_text(errors="ignore"))
        types_from = types_objs["tables"] | types_objs["views"]
        missing = ([{"name": n, "kind": relations[n]}
                    for n in sorted(relations) if n not in types_from]
                   + [{"name": n, "kind": "function"}
                      for n in sorted(functions)
                      if n not in types_objs["functions"]])
        stale_entries = ([{"name": n, "kind": "table"}
                          for n in sorted(types_objs["tables"])
                          if n not in relations]
                         + [{"name": n, "kind": "view"}
                            for n in sorted(types_objs["views"])
                            if n not in relations]
                         + [{"name": n, "kind": "function"}
                            for n in sorted(types_objs["functions"])
                            if n not in functions])
        missing.sort(key=lambda d: d["name"])
        stale_entries.sort(key=lambda d: d["name"])
        types_report = {
            "path": types_path.relative_to(repo.path).as_posix(),
            "objects": {k: sorted(v) for k, v in types_objs.items()},
            "missing_from_types": missing,
            "stale_in_types": stale_entries,
            "staleness": staleness(repo.path, types_path, mig_files),
        }

    by_method = defaultdict(int)
    for s in literal:
        by_method[s["method"]] += 1
    n_literal = len(literal)
    return {
        "migrations": {
            "dir": mig_dir.relative_to(repo.path).as_posix(),
            **sprawl_stats(repo.path, mig_files, replay),
        },
        "final_schema": {
            "tables": sorted(n for n, k in relations.items()
                             if k == "table"),
            "views": sorted(n for n, k in relations.items() if k == "view"),
            "materialized_views": sorted(n for n, k in relations.items()
                                         if k == "materialized view"),
            "functions": sorted(functions),
        },
        "call_sites": {
            "total": n_literal + len(dynamic),
            "literal": n_literal,
            "dynamic": len(dynamic),
            "by_method": dict(sorted(by_method.items())),
        },
        "resolution": {
            "resolved_sites": resolved_sites,
            "phantom_sites": len(phantom_sites),
            "rate": (round(resolved_sites / n_literal, 4)
                     if n_literal else None),
        },
        "phantom_references": phantom_refs,
        "dead_schema": dead,
        "dead_schema_note": DEAD_SCHEMA_NOTE,
        "dynamic_call_sites": dynamic,
        "types_file": types_report,
    }


# ---------------- report ------------------------------------------------------

def render_markdown(result: dict) -> str:
    L = [f"# Schema drift audit — {result['client']}", "",
         "Read-only regex extraction (not AST). Spot-check phantom findings "
         "per `references/method.md` before any client-facing report.", ""]
    port = result["portfolio"]
    L += ["## Portfolio",
          f"- repos audited: {port['repos']}",
          f"- literal call sites: {port['call_sites_literal']} "
          f"(+{port['call_sites_dynamic']} dynamic, unresolvable by regex)",
          f"- resolution rate: {port['resolution_rate']}",
          f"- phantom objects: {port['phantom_objects']} · dead-schema "
          f"candidates: {port['dead_schema_objects']}", ""]
    for name, r in result["repos"].items():
        L.append(f"## {name}")
        if "error" in r:
            L += [f"- ERROR: {r['error']}", ""]
            continue
        mig = r["migrations"]
        cs = r["call_sites"]
        res = r["resolution"]
        rate = res["rate"]
        L += [f"- migrations: {mig['count']} files, {mig['total_lines']} "
              f"lines in `{mig['dir']}`",
              f"- final schema: {len(r['final_schema']['tables'])} tables, "
              f"{len(r['final_schema']['views'])} views, "
              f"{len(r['final_schema']['materialized_views'])} matviews, "
              f"{len(r['final_schema']['functions'])} functions",
              f"- call sites: {cs['literal']} literal ("
              + ", ".join(f"{k}={v}" for k, v in cs["by_method"].items())
              + f") + {cs['dynamic']} dynamic",
              f"- resolution rate: {rate} ({res['resolved_sites']}/"
              f"{cs['literal']} literal sites resolve to a final-schema "
              f"object)", ""]
        L.append("### Phantom references (headline)")
        if r["phantom_references"]:
            for p in r["phantom_references"]:
                L.append(f"- `{p['name']}` ({p['namespace']}) — "
                         f"{p['count']} site(s): " + ", ".join(p["sites"]))
        else:
            L.append("- none")
        L += ["", "### Dead schema (" + DEAD_SCHEMA_NOTE + ")"]
        if r["dead_schema"]:
            for d in r["dead_schema"]:
                extra = (" · touched by: " +
                         ", ".join(d["touched_by_functions"])
                         if d["touched_by_functions"] else "")
                L.append(f"- `{d['name']}` ({d['kind']}){extra}")
        else:
            L.append("- none")
        L += ["", "### Types-file drift"]
        t = r["types_file"]
        if t is None:
            L.append("- no generated-types file detected (pass --types-file "
                     "GLOB if one exists)")
        else:
            st = t["staleness"]
            L += [f"- file: `{t['path']}` — stale: **{st['stale']}** "
                  f"({st['method']}: types {st['types_last_modified']} vs "
                  f"migrations {st['migrations_last_modified']})",
                  "- in final schema but missing from types: "
                  + (", ".join(f"`{d['name']}`"
                               for d in t["missing_from_types"]) or "none"),
                  "- in types but not in final schema (stale entries): "
                  + (", ".join(f"`{d['name']}`"
                               for d in t["stale_in_types"]) or "none")]
        L += ["", "### Migration sprawl"]
        d = mig["destructive_ops"]
        L.append(f"- destructive ops: {d['total']} "
                 f"(drop={d['drop']}, delete={d['delete']}, "
                 f"truncate={d['truncate']})")
        L.append("- rename chains: "
                 + (", ".join(" → ".join(f"`{n}`" for n in c)
                              for c in mig["rename_chains"]) or "none"))
        L.append("- duplicate CREATEs: "
                 + (", ".join(f"`{x['name']}` x{x['count']}"
                              for x in mig["duplicate_creates"]) or "none"))
        ooo = mig["out_of_order_prefixes"]
        L.append(f"- out-of-order filename prefixes: {ooo['count']}"
                 + (" (" + ", ".join(ooo["files"]) + ")"
                    if ooo["files"] else ""))
        L.append("")
    return "\n".join(L).rstrip() + "\n"


# ---------------- CLI ---------------------------------------------------------

def select_repos(cfg: Config, names_csv: str | None) -> list[Repo]:
    if not names_csv:
        return list(cfg.repos)
    return [cfg.repo(n.strip()) for n in names_csv.split(",") if n.strip()]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--config", help="path to engagement.toml "
                                     "(default: nearest, walking upward)")
    ap.add_argument("--repos", help="comma-separated subset of repo names")
    ap.add_argument("--types-file",
                    help="glob (relative to each repo root) for the "
                         "generated-types file; overrides auto-detection")
    ap.add_argument("--migrations-dir",
                    help="migrations dir relative to each repo root "
                         "(default: first existing of "
                         + ", ".join(MIGRATION_DIR_CANDIDATES) + ")")
    ap.add_argument("--out", help="output dir (default <root>/schema-audit)")
    args = ap.parse_args(argv)

    try:
        cfg = load_config(args.config)
        repos = select_repos(cfg, args.repos)
        out = Path(args.out) if args.out else cfg.root / "schema-audit"
        out.mkdir(parents=True, exist_ok=True)

        result = {
            "generated_by": "schema-drift-audit skill / schema_drift.py",
            "client": cfg.client,
            "repos": {},
            "portfolio": {},
        }
        tot_lit = tot_dyn = tot_res = tot_phantom_objs = tot_dead = 0
        for repo in repos:
            r = audit_repo(cfg, repo, args.migrations_dir, args.types_file)
            result["repos"][repo.name] = r
            if "error" in r:
                print(f"{repo.name}: ERROR {r['error']}", file=sys.stderr)
                continue
            tot_lit += r["call_sites"]["literal"]
            tot_dyn += r["call_sites"]["dynamic"]
            tot_res += r["resolution"]["resolved_sites"]
            tot_phantom_objs += len(r["phantom_references"])
            tot_dead += len(r["dead_schema"])
            print(f"{repo.name}: {r['call_sites']['literal']} literal sites "
                  f"(+{r['call_sites']['dynamic']} dynamic), resolution "
                  f"{r['resolution']['rate']}, "
                  f"{len(r['phantom_references'])} phantom object(s), "
                  f"{len(r['dead_schema'])} dead-schema candidate(s)")
        result["portfolio"] = {
            "repos": len(repos),
            "call_sites_literal": tot_lit,
            "call_sites_dynamic": tot_dyn,
            "resolved_sites": tot_res,
            "resolution_rate": (round(tot_res / tot_lit, 4)
                                if tot_lit else None),
            "phantom_objects": tot_phantom_objs,
            "dead_schema_objects": tot_dead,
        }
        (out / "drift.json").write_text(
            json.dumps(result, indent=1, sort_keys=True) + "\n")
        (out / "schema-drift.md").write_text(render_markdown(result))
        print(f"wrote {out / 'drift.json'} and {out / 'schema-drift.md'}")
    except (ConfigError, ValueError, RuntimeError) as e:
        print(f"FATAL: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
