"""Tests for the schema-drift-audit skill on a fully synthetic engagement.

Fixture ground truth (repo "app"):

  migrations (applied in filename order):
    0001_init.sql     create table_a, table_b, table_c
    0002_more.sql     create table_e; create function fn_used (reads table_a)
    0003_cleanup.sql  drop table_c; delete from table_a   -> destructive x2
    0004_rename.sql   rename table_b -> table_b2; duplicate CREATE fn_used

  final schema: tables {table_a, table_b2, table_e}, functions {fn_used}

  TS call sites:
    src/a.ts:1    .from('table_a')   resolved
    src/a.ts:2    .rpc('fn_used')    resolved
    src/bad.ts:1  .from('table_c')   phantom (dropped)
    src/bad.ts:2  .from('table_d')   phantom (never created)
    src/raw.ts:1  `select ... from table_a` template literal -> resolved
    src/dyn.ts:2  .from(name)        dynamic (excluded from the rate)

  resolution: 3 resolved / 5 literal = 0.6
  dead schema: table_b2, table_e (table_a + fn_used are referenced)
  types file lists table_a + stale table_c ->
    missing_from_types = {fn_used, table_b2, table_e}
    stale_in_types     = {table_c}
  types file mtime is forced older than the migrations -> stale: True

Repo "svc" uses the plain `migrations/` default dir: one table, one resolved
call site, no types file.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = (REPO_ROOT / "skills" / "schema-drift-audit" / "scripts"
          / "schema_drift.py")

MIG_MTIME = 1_700_000_000     # fixed epochs: deterministic staleness output
TYPES_MTIME = 1_600_000_000   # older than every migration -> stale


def _write(base: Path, rel: str, content: str) -> Path:
    p = base / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(textwrap.dedent(content))
    return p


def _build_app_repo(root: Path) -> Path:
    repo = root / "app"
    m = {}
    m["0001"] = _write(repo, "supabase/migrations/0001_init.sql", """\
        create table public.table_a (
          id uuid primary key
        );
        create table table_b (id uuid primary key);
        create table table_c (id uuid primary key);
        """)
    m["0002"] = _write(repo, "supabase/migrations/0002_more.sql", """\
        create table table_e (id uuid primary key);
        create or replace function fn_used()
        returns integer
        language plpgsql
        as $$
        begin
          return (select count(*) from table_a);
        end;
        $$;
        """)
    m["0003"] = _write(repo, "supabase/migrations/0003_cleanup.sql", """\
        drop table if exists table_c;
        delete from table_a where id is null;
        """)
    m["0004"] = _write(repo, "supabase/migrations/0004_rename.sql", """\
        alter table table_b rename to table_b2;
        create or replace function fn_used()
        returns integer
        language plpgsql
        as $$
        begin
          return (select count(*) from table_a);
        end;
        $$;
        """)
    _write(repo, "src/a.ts", """\
        const rows = await db.from('table_a').select('*')
        const out = await db.rpc('fn_used')
        """)
    _write(repo, "src/bad.ts", """\
        await db.from('table_c').select('*')
        await db.from('table_d').insert({ id: 1 })
        """)
    _write(repo, "src/dyn.ts", """\
        const name = pickTable()
        await db.from(name).select('*')
        """)
    _write(repo, "src/raw.ts",
           "const q = `select id from table_a where id = 1`\n")
    types = _write(repo, "src/integrations/supabase/types.ts", """\
        export type Database = {
          public: {
            Tables: {
              table_a: {
                Row: { id: string }
              }
              table_c: {
                Row: { id: string }
              }
            }
            Views: {
              [_ in never]: never
            }
            Functions: {
              [_ in never]: never
            }
          }
        }
        """)
    for p in m.values():
        os.utime(p, (MIG_MTIME, MIG_MTIME))
    os.utime(types, (TYPES_MTIME, TYPES_MTIME))
    return repo


def _build_svc_repo(root: Path) -> Path:
    repo = root / "svc"
    mig = _write(repo, "migrations/0001_init.sql",
                 "create table solo_t (id integer primary key);\n")
    _write(repo, "src/main.ts",
           "await db.from('solo_t').select('*')\n")
    os.utime(mig, (MIG_MTIME, MIG_MTIME))
    return repo


@pytest.fixture
def engagement(tmp_path):
    root = tmp_path / "analysis"
    root.mkdir()
    app = _build_app_repo(tmp_path)
    svc = _build_svc_repo(tmp_path)
    (root / "engagement.toml").write_text(textwrap.dedent(f"""\
        client = "testco"
        seed = 7

        [[repos]]
        name = "app"
        path = "{app}"

        [[repos]]
        name = "svc"
        path = "{svc}"
        """))
    return root


def _run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SCRIPT), *args],
                          capture_output=True, text=True)


def _audit(root: Path, *extra: str) -> dict:
    r = _run("--config", str(root / "engagement.toml"), *extra)
    assert r.returncode == 0, r.stderr + r.stdout
    return json.loads((root / "schema-audit" / "drift.json").read_text())


def test_final_schema_replay(engagement):
    app = _audit(engagement)["repos"]["app"]
    # drop removes table_c; rename leaves only table_b2
    assert app["final_schema"]["tables"] == ["table_a", "table_b2", "table_e"]
    assert app["final_schema"]["views"] == []
    assert app["final_schema"]["functions"] == ["fn_used"]
    assert app["migrations"]["dir"] == "supabase/migrations"


def test_phantom_references_detected_exactly(engagement):
    app = _audit(engagement)["repos"]["app"]
    phantoms = {p["name"]: p for p in app["phantom_references"]}
    assert set(phantoms) == {"table_c", "table_d"}
    assert phantoms["table_c"]["sites"] == ["src/bad.ts:1"]
    assert phantoms["table_d"]["sites"] == ["src/bad.ts:2"]
    assert phantoms["table_c"]["namespace"] == "relation"


def test_resolution_rate_and_dynamic_accounting(engagement):
    app = _audit(engagement)["repos"]["app"]
    cs = app["call_sites"]
    # literal: table_a + fn_used + table_c + table_d + raw-sql table_a
    assert cs["literal"] == 5
    assert cs["dynamic"] == 1
    assert cs["total"] == 6
    assert cs["by_method"] == {"from": 3, "rpc": 1, "sql": 1}
    res = app["resolution"]
    assert res["resolved_sites"] == 3
    assert res["phantom_sites"] == 2
    assert res["rate"] == 0.6
    (dyn,) = app["dynamic_call_sites"]
    assert (dyn["file"], dyn["line"], dyn["method"]) == ("src/dyn.ts", 2,
                                                         "from")


def test_dead_schema_candidates(engagement):
    app = _audit(engagement)["repos"]["app"]
    dead = {d["name"]: d for d in app["dead_schema"]}
    # table_a referenced by TS, fn_used called via .rpc -> neither is dead
    assert set(dead) == {"table_b2", "table_e"}
    assert dead["table_b2"]["kind"] == "table"
    assert dead["table_b2"]["touched_by_functions"] == []
    assert "not definitive" in app["dead_schema_note"]


def test_types_file_drift_and_staleness(engagement):
    app = _audit(engagement)["repos"]["app"]
    t = app["types_file"]
    assert t["path"] == "src/integrations/supabase/types.ts"
    assert t["objects"]["tables"] == ["table_a", "table_c"]
    missing = [d["name"] for d in t["missing_from_types"]]
    assert missing == ["fn_used", "table_b2", "table_e"]
    stale = [d["name"] for d in t["stale_in_types"]]
    assert stale == ["table_c"]
    st = t["staleness"]
    assert st["method"] == "mtime"     # synthetic dirs are not git repos
    assert st["stale"] is True


def test_migration_sprawl_stats(engagement):
    app = _audit(engagement)["repos"]["app"]
    mig = app["migrations"]
    assert mig["count"] == 4
    mig_dir = engagement.parent / "app" / "supabase" / "migrations"
    expected_lines = sum(len(p.read_text().splitlines())
                         for p in mig_dir.glob("*.sql"))
    assert mig["total_lines"] == expected_lines
    assert mig["destructive_ops"] == {"drop": 1, "delete": 1, "truncate": 0,
                                      "total": 2}
    assert mig["rename_chains"] == [["table_b", "table_b2"]]
    (dup,) = mig["duplicate_creates"]
    assert (dup["name"], dup["kind"], dup["count"]) == ("fn_used",
                                                        "function", 2)
    assert dup["files"] == ["supabase/migrations/0002_more.sql",
                            "supabase/migrations/0004_rename.sql"]
    assert mig["out_of_order_prefixes"] == {"count": 0, "files": []}


def test_deterministic_double_run(engagement):
    _audit(engagement)
    out = engagement / "schema-audit"
    first_json = (out / "drift.json").read_bytes()
    first_md = (out / "schema-drift.md").read_bytes()
    _audit(engagement)
    assert (out / "drift.json").read_bytes() == first_json
    assert (out / "schema-drift.md").read_bytes() == first_md


def test_repos_subset(engagement):
    drift = _audit(engagement, "--repos", "svc")
    assert list(drift["repos"]) == ["svc"]
    svc = drift["repos"]["svc"]
    assert svc["migrations"]["dir"] == "migrations"   # default-dir fallback
    assert svc["final_schema"]["tables"] == ["solo_t"]
    assert svc["resolution"]["rate"] == 1.0
    assert svc["dead_schema"] == []
    assert svc["types_file"] is None
    assert drift["portfolio"]["repos"] == 1
    # unknown repo names fail loudly
    r = _run("--config", str(engagement / "engagement.toml"),
             "--repos", "nope")
    assert r.returncode != 0
    assert "nope" in r.stderr


def test_portfolio_summary(engagement):
    drift = _audit(engagement)
    port = drift["portfolio"]
    assert port["repos"] == 2
    assert port["call_sites_literal"] == 6      # app 5 + svc 1
    assert port["resolved_sites"] == 4          # app 3 + svc 1
    assert port["resolution_rate"] == round(4 / 6, 4)
    assert port["phantom_objects"] == 2
    assert port["dead_schema_objects"] == 2
    md = (engagement / "schema-audit" / "schema-drift.md").read_text()
    assert "table_c" in md and "table_d" in md
    assert "Phantom references" in md
