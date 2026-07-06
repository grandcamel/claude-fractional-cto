"""Tests for the security-triage skill script.

Builds a synthetic vulnerable repo (extending the conftest write-files-and-
commit pattern locally) with one planted instance of each finding class, and
asserts detection, file attribution, masking, determinism and exit-code
semantics. All fixture data is synthetic -- nothing client-derived.
"""
from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "skills" / "security-triage" / "scripts" / "security_triage.py"

# ------------------------------------------------- planted secret values
# (all synthetic; chosen to dodge the scanner's known-fake allowlist so the
# planted instances are actually detected)

FAKE_AWS_KEY = "AKIAABCDEFGHIJKLMNOP"
FAKE_STRIPE = "sk_live_a1b2c3d4e5f6g7h8j9"
FAKE_DB_PASSWORD = "hunter2trombone"
FAKE_WORKFLOW_TOKEN = "svc-tok-9f8e7d6c5b4a3210"
FAKE_KEY_BODY = "c3ludGhldGljLWtleS1tYXRlcmlhbC1mb3ItdGVzdHMtb25seQ=="
FAKE_ENTROPY_BLOB = "V7g2kQ9pZxR4wN8mT1cJ6yH3sD5fL0aB"  # 32 distinct chars


def _b64u(obj) -> str:
    raw = json.dumps(obj, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


FAKE_SERVICE_JWT = (
    _b64u({"alg": "HS256", "typ": "JWT"}) + "."
    + _b64u({"iss": "supabase", "ref": "demo-project", "role": "service_role"})
    + ".ZmFrZXNpZ25hdHVyZQ")

PLANTED_SECRETS = (FAKE_AWS_KEY, FAKE_STRIPE, FAKE_DB_PASSWORD,
                   FAKE_WORKFLOW_TOKEN, FAKE_KEY_BODY, FAKE_ENTROPY_BLOB,
                   FAKE_SERVICE_JWT)


# ------------------------------------------------------- local git helpers
# (conftest pattern, extended locally: write files + commit)

def _git(repo: Path, *args: str, env_extra: dict | None = None) -> str:
    env = dict(os.environ, GIT_CONFIG_GLOBAL="/dev/null",
               GIT_CONFIG_SYSTEM="/dev/null", HOME=str(repo))
    if env_extra:
        env.update(env_extra)
    out = subprocess.run(["git", "-C", str(repo), *args],
                         capture_output=True, text=True, env=env)
    assert out.returncode == 0, f"git {args} failed: {out.stderr}"
    return out.stdout


def _commit(repo: Path, files: dict[str, str], message: str,
            date: str = "2026-01-05T10:00:00 +0000") -> None:
    for rel, content in files.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", message, "--quiet", env_extra={
        "GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date,
        "GIT_AUTHOR_NAME": "synthetic", "GIT_AUTHOR_EMAIL": "s@x.test",
        "GIT_COMMITTER_NAME": "synthetic", "GIT_COMMITTER_EMAIL": "s@x.test"})


# ------------------------------------------------------ vulnerable fixture

SETTINGS_TS = (
    'export const region = "eu-central-1";\n'
    f'export const AWS_ACCESS_KEY_ID = "{FAKE_AWS_KEY}";\n'
    f'export const STRIPE_API_KEY = "{FAKE_STRIPE}";\n'
    'export const DATABASE_URL = '
    f'"postgres://svc_admin:{FAKE_DB_PASSWORD}@db.internal.test:5432/appdb";\n'
    f'export const SUPABASE_SERVICE_KEY = "{FAKE_SERVICE_JWT}";\n')

CACHE_TS = f'export const cacheSeed = "{FAKE_ENTROPY_BLOB}";\n'

DEPLOY_KEY_PEM = ("-----BEGIN OPENSSH PRIVATE KEY-----\n"
                  f"{FAKE_KEY_BODY}\n"
                  "-----END OPENSSH PRIVATE KEY-----\n")

MIGRATION_SQL = textwrap.dedent("""\
    create table public.users (
      id uuid primary key,
      email text
    );
    alter table public.users enable row level security;
    create policy "users_all_access" on public.users
      for select using (true);

    create table public.orders (
      id uuid primary key,
      user_id uuid,
      total numeric
    );
    alter table public.orders enable row level security;
    create policy "orders_owner" on public.orders
      for select using (auth.uid() = user_id);

    create table public.events (
      id bigint primary key,
      payload jsonb
    );
    grant all on table public.events to anon;

    create or replace function public.purge_events()
    returns void
    language plpgsql
    security definer
    as $$
    begin
      delete from public.events;
    end;
    $$;
    """)

UNAUTH_FN = textwrap.dedent("""\
    Deno.serve(async (req) => {
      const body = await req.json();
      return new Response(JSON.stringify({ ok: true, got: body.event }), {
        headers: { "Content-Type": "application/json" },
      });
    });
    """)

AUTH_FN = textwrap.dedent("""\
    import { createClient } from "npm:@supabase/supabase-js@2";
    Deno.serve(async (req) => {
      const supabase = createClient(
        Deno.env.get("SUPABASE_URL"), Deno.env.get("SUPABASE_ANON_KEY"));
      const jwt = req.headers.get("Authorization")?.replace("Bearer ", "");
      const { data, error } = await supabase.auth.getUser(jwt);
      if (error) return new Response("denied", { status: 401 });
      return new Response(JSON.stringify({ id: data.user.id }));
    });
    """)

WORKFLOW_YML = textwrap.dedent(f"""\
    name: deploy
    on:
      push:
        branches: [main]
      pull_request_target:
        types: [opened]

    jobs:
      deploy:
        runs-on: ubuntu-latest
        env:
          SERVICE_TOKEN: "{FAKE_WORKFLOW_TOKEN}"
        steps:
          - uses: actions/checkout@v4
          - uses: some-vendor/deploy-action@v2
            with:
              api-key: ${{{{ secrets.DEPLOY_KEY }}}}
    """)

PACKAGE_JSON = ('{"name": "synthetic-app", "version": "0.0.1", '
                '"dependencies": {"left-pad": "^1.0.0"}}\n')


@pytest.fixture
def vulnerable_engagement(tmp_path):
    """Analysis root + one synthetic repo with one planted instance of each
    finding class. Returns the analysis root path."""
    repo = tmp_path / "vuln-app"
    repo.mkdir()
    _git(repo, "init", "--quiet", "-b", "main")
    _commit(repo, {
        "config/settings.ts": SETTINGS_TS,
        "config/cache.ts": CACHE_TS,
        "ops/deploy_key.pem": DEPLOY_KEY_PEM,
        "supabase/migrations/0001_init.sql": MIGRATION_SQL,
        "supabase/functions/public-webhook/index.ts": UNAUTH_FN,
        "supabase/functions/get-profile/index.ts": AUTH_FN,
        ".github/workflows/deploy.yml": WORKFLOW_YML,
        "package.json": PACKAGE_JSON,
        "src/app.ts": "export const version = 1;\n",
    }, "init")
    root = tmp_path / "analysis"
    root.mkdir()
    (root / "engagement.toml").write_text(textwrap.dedent(f"""\
        client = "vulnco"
        seed = 7

        [[repos]]
        name = "vuln-app"
        path = "{repo}"
        """))
    return root


def run_triage(root: Path, *extra: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--config",
         str(root / "engagement.toml"), *extra],
        capture_output=True, text=True)


def load_doc(root: Path) -> dict:
    return json.loads((root / "security" / "findings.json").read_text())


EXPECTED_CLASSES = {
    "secret.aws_access_key",
    "secret.generic_assignment",
    "secret.connection_string",
    "secret.supabase_service_role",
    "secret.private_key",
    "secret.high_entropy",
    "rls.permissive_policy",
    "rls.bare_auth_uid",
    "rls.table_without_policy",
    "rls.grant_all_broad_role",
    "rls.security_definer_no_search_path",
    "auth.unverified_surface",
    "ci.plaintext_secret",
    "ci.pull_request_target",
    "ci.unpinned_action",
    "deps.lockfile_missing",
    "deps.no_audit_tooling",
}


# ------------------------------------------------------------------ tests


def test_script_exists_and_compiles():
    assert SCRIPT.is_file()
    res = subprocess.run([sys.executable, "-m", "py_compile", str(SCRIPT)],
                         capture_output=True, text=True)
    assert res.returncode == 0, res.stderr


def test_every_planted_class_detected_with_file_attribution(
        vulnerable_engagement):
    res = run_triage(vulnerable_engagement)
    assert res.returncode == 0, res.stderr  # report, not a gate
    doc = load_doc(vulnerable_engagement)
    by_class: dict[str, list[dict]] = {}
    for f in doc["findings"]:
        by_class.setdefault(f["class"], []).append(f)
    assert set(by_class) == EXPECTED_CLASSES

    def one(cls: str) -> dict:
        assert len(by_class[cls]) == 1, by_class[cls]
        return by_class[cls][0]

    aws = one("secret.aws_access_key")
    assert aws["file"] == "config/settings.ts" and aws["line"] == 2
    assert one("secret.generic_assignment")["line"] == 3
    assert one("secret.connection_string")["line"] == 4
    assert one("secret.supabase_service_role")["line"] == 5
    assert one("secret.private_key")["file"] == "ops/deploy_key.pem"
    assert one("secret.high_entropy")["file"] == "config/cache.ts"

    mig = "supabase/migrations/0001_init.sql"
    assert one("rls.permissive_policy")["file"] == mig
    assert one("rls.bare_auth_uid")["file"] == mig
    nopol = one("rls.table_without_policy")
    assert nopol["file"] == mig and "events" in nopol["evidence"]
    assert one("rls.grant_all_broad_role")["file"] == mig
    sd = one("rls.security_definer_no_search_path")
    assert sd["file"] == mig and "purge_events" in sd["evidence"]

    unv = one("auth.unverified_surface")
    assert unv["file"] == "supabase/functions/public-webhook/index.ts"

    wf = ".github/workflows/deploy.yml"
    assert one("ci.plaintext_secret")["file"] == wf
    assert one("ci.pull_request_target")["file"] == wf
    unpinned = one("ci.unpinned_action")
    assert unpinned["file"] == wf
    assert "some-vendor/deploy-action@v2" in unpinned["evidence"]

    assert one("deps.lockfile_missing")["file"] == "package.json"
    assert one("deps.no_audit_tooling")["file"] == "package.json"

    # required finding shape on every row
    for f in doc["findings"]:
        assert set(f) == {"id", "repo", "file", "line", "class", "severity",
                          "likelihood", "proximity", "evidence", "remediation"}
        assert f["repo"] == "vuln-app"
        assert f["severity"] in ("high", "med", "low")
        assert f["likelihood"] in ("high", "med", "low")
        assert f["proximity"] and "at scale" not in f["proximity"]
        assert f["id"].startswith(f["class"].split(".")[0].upper() + "-")


def test_auth_surface_inventory(vulnerable_engagement):
    run_triage(vulnerable_engagement)
    inv = load_doc(vulnerable_engagement)["auth_surfaces"]["vuln-app"]
    assert inv["total"] == 2
    assert inv["auth_checked"] == ["supabase/functions/get-profile"]
    assert inv["unverified"] == ["supabase/functions/public-webhook"]


def test_secrets_masked_in_both_outputs(vulnerable_engagement):
    run_triage(vulnerable_engagement)
    sec = vulnerable_engagement / "security"
    findings_text = (sec / "findings.json").read_text()
    md_text = (sec / "security-triage.md").read_text()
    for secret in PLANTED_SECRETS:
        assert secret not in findings_text, f"unmasked secret in findings.json"
        assert secret not in md_text, f"unmasked secret in security-triage.md"
    # report still recommends the deep tools in the footer
    assert "gitleaks" in md_text and "trufflehog" in md_text


def test_findings_json_double_run_byte_identical(vulnerable_engagement):
    run_triage(vulnerable_engagement)
    first = (vulnerable_engagement / "security" / "findings.json").read_bytes()
    run_triage(vulnerable_engagement)
    second = (vulnerable_engagement / "security" / "findings.json").read_bytes()
    assert first == second


def test_fail_on_high_exits_nonzero(vulnerable_engagement):
    res = run_triage(vulnerable_engagement, "--fail-on", "high")
    assert res.returncode == 2
    # default remains a report, not a gate
    res = run_triage(vulnerable_engagement)
    assert res.returncode == 0


def test_history_scan_finds_committed_secret(vulnerable_engagement):
    res = run_triage(vulnerable_engagement, "--history")
    assert res.returncode == 0, res.stderr
    doc = load_doc(vulnerable_engagement)
    hist = [f for f in doc["findings"]
            if f["class"] == "secret.history.aws_access_key"]
    assert len(hist) == 1
    assert hist[0]["file"] == "config/settings.ts"
    assert FAKE_AWS_KEY not in json.dumps(doc)


def test_groups_flag_limits_probes(vulnerable_engagement):
    res = run_triage(vulnerable_engagement, "--groups", "rls")
    assert res.returncode == 0, res.stderr
    doc = load_doc(vulnerable_engagement)
    assert doc["groups"] == ["rls"]
    assert {f["class"].split(".")[0] for f in doc["findings"]} == {"rls"}
    assert "auth_surfaces" not in doc
    assert "dependency_posture" not in doc


def test_clean_repo_yields_empty_findings(synthetic_engagement):
    res = run_triage(synthetic_engagement)
    assert res.returncode == 0, res.stderr
    doc = load_doc(synthetic_engagement)
    assert doc["findings"] == []
    assert doc["counts"] == {"high": 0, "med": 0, "low": 0, "total": 0}
    md = (synthetic_engagement / "security" / "security-triage.md").read_text()
    assert "No findings." in md
