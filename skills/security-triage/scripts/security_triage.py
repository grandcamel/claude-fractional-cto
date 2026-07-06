#!/usr/bin/env python3
"""security_triage.py -- day-1 defensive security sweep over engagement repos.

Read-only triage over the local clones listed in engagement.toml. Five
flag-gated probe groups (default: all of them):

  secrets   pattern registry + Shannon-entropy heuristic over the working
            tree; optionally --history over a capped `git log -p`
  rls       RLS/policy lint over tracked SQL: permissive USING (true) /
            WITH CHECK (true), bare auth.uid() (vs (select auth.uid())),
            tables with no policy, GRANT ALL to anon/authenticated,
            SECURITY DEFINER functions without SET search_path
  auth      auth-surface inventory: serverless/edge functions + API route
            files, classified auth-checked vs unverified
  ci        workflow hygiene: plaintext secrets in .github/workflows,
            pull_request_target usage, unpinned third-party actions
  deps      dependency posture: lockfile presence/staleness, dependency
            counts, audit tooling; --run-audits invokes npm audit /
            pip-audit best-effort (counts only)

Every finding: {id, repo, file, line?, class, severity, likelihood,
proximity, evidence, remediation}. Secret matches are ALWAYS masked -- the
full value never appears in any output. IDs are deterministic (class +
path hash), ordering is deterministic, and findings.json is byte-identical
across reruns on an unchanged tree (json.dumps sort_keys).

This is a report, not a gate: exit 0 always, unless --fail-on SEVERITY is
given and a finding at or above that severity exists (then exit 2).

Usage:
  security_triage.py --config engagement.toml [--repos a,b] [--out DIR]
                     [--groups secrets,rls,auth,ci,deps]
                     [--history] [--history-cap N]
                     [--run-audits] [--fail-on {high,med,low}]

Outputs (default <engagement root>/security/):
  findings.json        machine-readable findings + inventories
  security-triage.md   human triage report (masked evidence only)

This skill DEEPENS the startup-recon maturity probes: the recon scorecard
counts USING (true) / bare auth.uid() occurrences per repo; this script
turns those counts into file:line findings and adds the policy-, surface-,
workflow- and dependency-level lint. Run startup-recon first.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import math
import re
import shutil
import subprocess
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "lib"))
from engagement_config import Config, ConfigError, Repo, load_config  # noqa: E402

PROG = "security_triage.py"
GROUPS = ("secrets", "rls", "auth", "ci", "deps")
SEV_RANK = {"low": 1, "med": 2, "high": 3}
MAX_FILE_BYTES = 1_000_000     # per-file cap guard (skip giant blobs)
MAX_LINE_CHARS = 2_000
HISTORY_BYTE_CAP = 20_000_000  # cap on scanned `git log -p` output


# --------------------------------------------------------------- plumbing


def die(msg: str) -> None:
    sys.stderr.write(f"[{PROG}] ERROR: {msg}\n")
    raise SystemExit(1)


def git(repo_path: Path, *args: str) -> str:
    """Read-only git call. Never mutates the client clone."""
    p = subprocess.run(["git", "-C", str(repo_path), *args],
                       capture_output=True, text=True)
    if p.returncode != 0:
        msg = (p.stderr or "git failed").strip().splitlines()
        raise RuntimeError(msg[0] if msg else "git failed")
    return p.stdout


def tracked_files(repo: Repo) -> list[str]:
    return sorted(f for f in git(repo.path, "ls-files", "-z").split("\0") if f)


def read_text(path: Path, cap: int = MAX_FILE_BYTES) -> str | None:
    try:
        if path.stat().st_size > cap:
            return None
        blob = path.read_bytes()
    except OSError:
        return None
    if b"\0" in blob[:8192]:  # binary
        return None
    return blob.decode("utf-8", errors="replace")


def git_last_ts(repo: Repo, rel: str | None = None) -> int | None:
    args = ["log", "-1", "--format=%at"]
    if rel:
        args += ["--", rel]
    try:
        out = git(repo.path, *args).strip()
    except RuntimeError:
        return None
    return int(out) if out.isdigit() else None


# --------------------------------------------------------------- masking


def mask(value: str) -> str:
    """Never print a full secret. Keep just enough to locate it."""
    v = value
    if len(v) >= 12:
        return f"{v[:4]}****{v[-2:]} (len {len(v)})"
    if len(v) > 6:
        return f"{v[:2]}**** (len {len(v)})"
    return f"**** (len {len(v)})"


def mask_connection(value: str) -> str:
    """Mask only the password segment of a credentialed URL."""
    masked = re.sub(r"(://[^:@/]+:)[^@]+@", r"\1****@", value)
    return masked[:100]


# ---------------------------------------------------- finding registry

# class -> (severity, likelihood, proximity, remediation). Proximity rule:
# pin every finding to the concrete scale where it bites -- never "at scale".
CLASS_META: dict[str, tuple[str, str, str, str]] = {
    "secret.aws_access_key": (
        "high", "high",
        "bites before user #1 -- credential-harvesting bots find leaked AWS "
        "keys within minutes of any repo exposure; one shared clone is enough",
        "Rotate the key in IAM immediately, audit CloudTrail for use, move to "
        "short-lived credentials (OIDC / instance roles), purge from git "
        "history."),
    "secret.generic_assignment": (
        "high", "med",
        "bites at contributor #2 -- every person, fork and CI job with repo "
        "read access holds this credential from day one",
        "Rotate the credential, move it to a secret manager or environment "
        "injection, add a pre-commit secret scan."),
    "secret.jwt": (
        "med", "med",
        "bites when the token's role exceeds its audience -- anon/publishable "
        "JWTs are public by design; anything stronger is a leaked credential "
        "at clone #1",
        "Decode the token and identify its role claim; rotate the signing "
        "secret if it grants more than anon access."),
    "secret.supabase_service_role": (
        "high", "high",
        "bites at user #1 -- the service-role key bypasses RLS entirely; one "
        "leaked copy reads and writes every tenant's rows",
        "Rotate the service-role key now, keep it server-side only (never in "
        "client bundles or repos), purge from git history."),
    "secret.private_key": (
        "high", "med",
        "bites at clone #1 -- whoever holds a copy of the repo holds the key",
        "Revoke/rotate the keypair, move private keys to a secret manager, "
        "purge from git history."),
    "secret.connection_string": (
        "high", "high",
        "bites at clone #1 -- direct database credentials bypass the app "
        "layer and RLS entirely",
        "Rotate the database password, restrict DB network access, inject the "
        "DSN via environment/secret manager."),
    "secret.high_entropy": (
        "med", "low",
        "bites at contributor #2 if the string is a real credential -- "
        "entropy alone is a lead, not proof; verify before dismissing",
        "Identify the string; if it is a credential, rotate it and move it "
        "out of the repo; if fixture data, add it to the scan allowlist."),
    "rls.permissive_policy": (
        "high", "med",
        "bites at tenant #2 -- the first time two customers' rows share this "
        "table, either can read (or write) the other's through the "
        "permissive policy",
        "Replace USING (true) / WITH CHECK (true) with an owner or tenant "
        "predicate, e.g. USING ((select auth.uid()) = user_id); add a "
        "per-role policy test."),
    "rls.bare_auth_uid": (
        "low", "high",
        "bites around 10k rows in the policed table -- bare auth.uid() is "
        "re-evaluated per row, so the policy check becomes a scan tax on "
        "every query",
        "Wrap as (select auth.uid()) so the planner evaluates it once per "
        "query (initplan) instead of once per row."),
    "rls.table_without_policy": (
        "high", "med",
        "bites at user #1 with the anon key -- without RLS policies the "
        "table is fully reachable through the auto-generated API",
        "Enable RLS and write explicit policies for every role that should "
        "reach the table; verify with a policy test per role."),
    "rls.grant_all_broad_role": (
        "high", "med",
        "bites at user #1 -- GRANT ALL to anon/authenticated hands out "
        "INSERT/UPDATE/DELETE regardless of what the policies intended",
        "Revoke ALL, grant the minimal verbs per role, and rely on RLS "
        "policies for row scoping."),
    "rls.security_definer_no_search_path": (
        "med", "low",
        "bites at the first attacker-created schema object -- an unpinned "
        "search_path lets planted objects run with the definer's privileges",
        "Add SET search_path = '' (or an explicit schema list) to every "
        "SECURITY DEFINER function."),
    "auth.unverified_surface": (
        "high", "med",
        "bites at user #1 -- the endpoint is callable by anyone with the URL "
        "from the moment it deploys",
        "Add an auth check (JWT verification / getUser / auth middleware) "
        "or, if intentionally public, document that and add abuse controls "
        "(signature verification, rate limits)."),
    "ci.plaintext_secret": (
        "high", "high",
        "bites at contributor #1 -- repo read access (and every fork) equals "
        "credential possession; workflow files are the first place attackers "
        "grep",
        "Move the value to repository/organization secrets and reference it "
        "as a secrets expression; rotate the exposed credential."),
    "ci.pull_request_target": (
        "med", "med",
        "bites at the first external PR -- pull_request_target runs with a "
        "write-scoped token while the PR author controls the diff",
        "Prefer pull_request; if pull_request_target is required, never "
        "check out or execute PR-head code and drop token permissions to "
        "read-all."),
    "ci.unpinned_action": (
        "med", "low",
        "bites on the next CI run after a tag hijack -- a compromised action "
        "version executes with this repo's token on every build",
        "Pin third-party actions to a full commit SHA (uses: owner/action@"
        "<40-hex sha>) and update via PR."),
    "deps.lockfile_missing": (
        "med", "med",
        "bites on the next fresh install -- every environment resolves its "
        "own dependency tree, so a malicious or breaking minor release ships "
        "straight through",
        "Commit a lockfile and make CI install in frozen/ci mode."),
    "deps.lockfile_stale": (
        "low", "med",
        "bites at the next install on a new machine -- resolved versions "
        "drift from what recent CI runs actually tested",
        "Regenerate the lockfile from the current manifest, commit it, and "
        "enforce frozen installs in CI."),
    "deps.no_audit_tooling": (
        "low", "high",
        "bites at the first disclosed CVE in the tree -- with no advisory "
        "automation, nobody notices until an incident does",
        "Enable Dependabot/Renovate (or wire npm audit / pip-audit into CI) "
        "so advisories open PRs instead of aging silently."),
}

HISTORY_PROXIMITY = (
    "bites at clone #1 -- the secret travels in git history with every clone "
    "and fork, even after the file was deleted from the tree")
HISTORY_REMEDIATION_SUFFIX = (
    " Purge with git filter-repo/BFG -- deleting the file does not remove it "
    "from history; then rotate regardless.")


def meta_for(cls: str) -> tuple[str, str, str, str]:
    if cls in CLASS_META:
        return CLASS_META[cls]
    if cls.startswith("secret.history."):
        base = CLASS_META["secret." + cls[len("secret.history."):]]
        return (base[0], "high", HISTORY_PROXIMITY,
                base[3] + HISTORY_REMEDIATION_SUFFIX)
    raise KeyError(f"no metadata for finding class {cls!r}")


def make_finding(cls: str, repo: str, file: str | None, line: int | None,
                 evidence: str, *, severity: str | None = None,
                 likelihood: str | None = None, proximity: str | None = None,
                 remediation: str | None = None) -> dict:
    sev, lik, prox, rem = meta_for(cls)
    h = hashlib.sha256(
        f"{cls}|{repo}|{file}|{line or 0}|{evidence}".encode()).hexdigest()[:8]
    return {
        "id": f"{cls.split('.')[0].upper()}-{h}",
        "repo": repo, "file": file, "line": line, "class": cls,
        "severity": severity or sev, "likelihood": likelihood or lik,
        "proximity": proximity or prox, "evidence": evidence,
        "remediation": remediation or rem,
    }


# ------------------------------------------------------- secrets probes

SECRET_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("aws_access_key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("jwt", re.compile(
        r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{5,}\b")),
    ("connection_string", re.compile(
        r"\b(?:postgres(?:ql)?|mysql|mongodb(?:\+srv)?|redis|amqps?)"
        r"://[^\s'\"@/]+:[^\s'\"@]+@[^\s'\"]+", re.I)),
    ("generic_assignment", re.compile(
        r"(?P<k>[A-Za-z0-9_.\-]*(?:api[_-]?key|apikey|secret|token|passwd|"
        r"password|credential|auth[_-]?key|access[_-]?key|private[_-]?key)"
        r"[A-Za-z0-9_.\-]*)\s*[:=]\s*['\"](?P<v>[^'\"\s]{8,})['\"]", re.I)),
]
PRIVATE_KEY_BEGIN = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY(?: BLOCK)?-----")
PRIVATE_KEY_END = re.compile(r"-----END [A-Z ]*PRIVATE KEY(?: BLOCK)?-----")
ENTROPY_TOKEN = re.compile(r"['\"]([A-Za-z0-9+/=_-]{32,})['\"]")
ENTROPY_MIN_BITS = 4.0

# Known-fake allowlist: markers used by docs, samples and test fixtures.
FAKE_VALUE_TOKENS = ("example", "sample", "placeholder", "changeme",
                     "change-me", "your-", "your_", "redacted", "dummy",
                     "fake", "not-a-real", "xxxx", "insert-", "todo")
REF_MARKERS = ("${", "process.env", "import.meta", "os.environ", "getenv(",
               "secrets.")
ALLOWLIST_PATH = re.compile(
    r"(\.example$|\.sample$|\.template$|\.(test|spec)\.[a-z]+$"
    r"|(^|/)(tests?|__tests__|__mocks__|fixtures?|specs?)(/|$))", re.I)


def looks_fake(value: str) -> bool:
    v = value.lower()
    return any(t in v for t in FAKE_VALUE_TOKENS)


def is_reference(value: str) -> bool:
    return value.startswith("$") or any(m in value for m in REF_MARKERS)


def shannon(s: str) -> float:
    if not s:
        return 0.0
    n = len(s)
    return -sum((c / n) * math.log2(c / n) for c in Counter(s).values())


def entropy_candidate(token: str) -> bool:
    return (len(token) >= 32
            and any(c.isdigit() for c in token)
            and any(c.islower() for c in token)
            and any(c.isupper() for c in token)
            and shannon(token) >= ENTROPY_MIN_BITS)


def jwt_is_service_role(token: str) -> bool:
    try:
        seg = token.split(".")[1]
        pad = seg + "=" * (-len(seg) % 4)
        payload = base64.urlsafe_b64decode(pad)
    except Exception:
        return False
    return b"service_role" in payload


def key_block_lines(text: str) -> tuple[set[int], list[int]]:
    """Line numbers inside private-key blocks + line of each BEGIN marker."""
    blocked: set[int] = set()
    starts: list[int] = []
    inside = False
    for i, line in enumerate(text.splitlines(), 1):
        if not inside and PRIVATE_KEY_BEGIN.search(line):
            inside = True
            starts.append(i)
        if inside:
            blocked.add(i)
            if PRIVATE_KEY_END.search(line):
                inside = False
    return blocked, starts


def overlaps(span: tuple[int, int], claimed: list[tuple[int, int]]) -> bool:
    return any(not (span[1] <= s or span[0] >= e) for s, e in claimed)


def match_line_secrets(line: str):
    """Yield (kind, evidence) for one line. First pattern claims its span;
    the entropy heuristic only sees spans no pattern claimed."""
    claimed: list[tuple[int, int]] = []
    for kind, rx in SECRET_PATTERNS:
        for m in rx.finditer(line):
            value = m.group("v") if kind == "generic_assignment" else m.group(0)
            if overlaps(m.span(), claimed):
                continue
            if looks_fake(value) or is_reference(value):
                continue
            claimed.append(m.span())
            if kind == "jwt" and jwt_is_service_role(value):
                yield "supabase_service_role", mask(value)
            elif kind == "connection_string":
                yield kind, mask_connection(value)
            else:
                yield kind, mask(value)
    for m in ENTROPY_TOKEN.finditer(line):
        token = m.group(1)
        if overlaps(m.span(1), claimed):
            continue
        if looks_fake(token) or is_reference(token):
            continue
        if entropy_candidate(token):
            claimed.append(m.span(1))
            yield "high_entropy", mask(token)


def secrets_skip_path(cfg: Config, rel: str) -> bool:
    return (cfg.is_generated(rel) or bool(ALLOWLIST_PATH.search(rel))
            or rel.startswith(".github/workflows/"))  # ci group owns those


def scan_secrets(cfg: Config, repo: Repo, files: list[str], add) -> None:
    for rel in files:
        if secrets_skip_path(cfg, rel):
            continue
        text = read_text(repo.path / rel)
        if text is None:
            continue
        blocked, begins = key_block_lines(text)
        for line_no in begins:
            add(make_finding(
                "secret.private_key", repo.name, rel, line_no,
                "private key block (contents not shown)"))
        for line_no, line in enumerate(text.splitlines(), 1):
            if line_no in blocked:
                continue
            for kind, evidence in match_line_secrets(line[:MAX_LINE_CHARS]):
                add(make_finding(f"secret.{kind}", repo.name, rel, line_no,
                                 evidence))


def scan_history(cfg: Config, repo: Repo, add, cap: int) -> None:
    """Capped `git log -p` sweep over ADDED lines. Pattern registry only
    (no entropy heuristic -- too noisy over history)."""
    try:
        out = git(repo.path, "log", "-p", "--no-color", "--unified=0",
                  "--no-renames", f"-n{cap}")
    except RuntimeError:
        return
    if len(out) > HISTORY_BYTE_CAP:
        out = out[:HISTORY_BYTE_CAP]
    current: str | None = None
    seen: set[tuple[str, str, str]] = set()
    for line in out.splitlines():
        if line.startswith("+++ b/"):
            current = line[6:]
            continue
        if line.startswith("+++"):
            current = None
            continue
        if not line.startswith("+") or line.startswith("+++"):
            continue
        if current is None or secrets_skip_path(cfg, current):
            continue
        content = line[1:MAX_LINE_CHARS]
        if PRIVATE_KEY_BEGIN.search(content):
            key = (current, "private_key", "-")
            if key not in seen:
                seen.add(key)
                add(make_finding("secret.history.private_key", repo.name,
                                 current, None,
                                 "private key block (contents not shown)"))
            continue
        for kind, evidence in match_line_secrets(content):
            if kind == "high_entropy":
                continue
            key = (current, kind, evidence)
            if key in seen:
                continue
            seen.add(key)
            add(make_finding(f"secret.history.{kind}", repo.name, current,
                             None, evidence + " (from git history)"))


# ----------------------------------------------------------- rls probes

USING_TRUE = re.compile(r"\busing\s*\(\s*true\s*\)", re.I)
WITH_CHECK_TRUE = re.compile(r"\bwith\s+check\s*\(\s*true\s*\)", re.I)
AUTH_UID = re.compile(r"\bauth\.uid\s*\(\s*\)", re.I)
WRAPPED_UID = re.compile(r"\(\s*select\s+auth\.uid\s*\(", re.I)
GRANT_ALL = re.compile(
    r"\bgrant\s+all\b[^;\n]*\bto\b[^;\n]*\b(anon|authenticated)\b", re.I)
_SQL_NAME = r"(?:\"[^\"]+\"|[A-Za-z0-9_]+)(?:\.(?:\"[^\"]+\"|[A-Za-z0-9_]+))?"
CREATE_TABLE = re.compile(
    r"\bcreate\s+table\s+(?:if\s+not\s+exists\s+)?(?P<name>" + _SQL_NAME + ")",
    re.I)
CREATE_POLICY = re.compile(
    r"\bcreate\s+policy\s+(?:\"[^\"]+\"|[A-Za-z0-9_]+)\s+on\s+(?P<name>"
    + _SQL_NAME + ")", re.I | re.S)
ENABLE_RLS = re.compile(
    r"\balter\s+table\s+(?:if\s+exists\s+)?(?:only\s+)?(?P<name>" + _SQL_NAME
    + r")\s+enable\s+row\s+level\s+security", re.I)
CREATE_FUNCTION = re.compile(
    r"\bcreate\s+(?:or\s+replace\s+)?function\s+(?P<name>[^\s(]+)", re.I)
DOLLAR_BODY = re.compile(r"\$([A-Za-z_]*)\$.*?\$\1\$", re.S)


def norm_sql_name(raw: str) -> str:
    parts = [p.strip().strip('"').lower() for p in raw.split(".")]
    if len(parts) == 2 and parts[0] == "public":
        return parts[1]
    return ".".join(parts)


def line_of(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def scan_rls(cfg: Config, repo: Repo, files: list[str], add) -> None:
    sql_files = sorted(f for f in files if f.lower().endswith(".sql")
                       and not cfg.is_generated(f))
    if not sql_files:
        return
    tables: dict[str, tuple[str, int]] = {}
    policy_tables: set[str] = set()
    rls_enabled: set[str] = set()
    for rel in sql_files:
        text = read_text(repo.path / rel)
        if text is None:
            continue
        for line_no, line in enumerate(text.splitlines(), 1):
            if USING_TRUE.search(line):
                add(make_finding("rls.permissive_policy", repo.name, rel,
                                 line_no, "USING (true)"))
            if WITH_CHECK_TRUE.search(line):
                add(make_finding("rls.permissive_policy", repo.name, rel,
                                 line_no, "WITH CHECK (true)"))
            n_all = len(AUTH_UID.findall(line))
            n_wrapped = len(WRAPPED_UID.findall(line))
            if n_all > n_wrapped:
                add(make_finding(
                    "rls.bare_auth_uid", repo.name, rel, line_no,
                    "bare auth.uid() -- not wrapped as (select auth.uid())"))
            m = GRANT_ALL.search(line)
            if m:
                add(make_finding("rls.grant_all_broad_role", repo.name, rel,
                                 line_no, f"GRANT ALL ... TO {m.group(1).lower()}"))
        for m in CREATE_TABLE.finditer(text):
            name = norm_sql_name(m.group("name"))
            tables.setdefault(name, (rel, line_of(text, m.start())))
        for m in CREATE_POLICY.finditer(text):
            policy_tables.add(norm_sql_name(m.group("name")))
        for m in ENABLE_RLS.finditer(text):
            rls_enabled.add(norm_sql_name(m.group("name")))
        for m in CREATE_FUNCTION.finditer(text):
            chunk = DOLLAR_BODY.sub(" ", text[m.start():m.start() + 8000])
            stmt = chunk.split(";", 1)[0]
            if (re.search(r"\bsecurity\s+definer\b", stmt, re.I)
                    and not re.search(r"\bset\s+search_path\b", stmt, re.I)):
                add(make_finding(
                    "rls.security_definer_no_search_path", repo.name, rel,
                    line_of(text, m.start()),
                    f"function {m.group('name')} is SECURITY DEFINER without "
                    "SET search_path"))
    for name in sorted(tables):
        if name in policy_tables:
            continue
        rel, line_no = tables[name]
        if name in rls_enabled:
            add(make_finding(
                "rls.table_without_policy", repo.name, rel, line_no,
                f"table {name}: RLS enabled but zero policies (deny-all)",
                severity="med",
                proximity="bites at feature launch -- RLS is on with zero "
                          "policies, every query returns nothing, and the "
                          "fix made under deadline pressure is usually "
                          "USING (true)"))
        else:
            add(make_finding(
                "rls.table_without_policy", repo.name, rel, line_no,
                f"table {name}: no RLS enable, no policies referenced"))


# ---------------------------------------------------------- auth probes

AUTH_HINTS = re.compile(
    r"getUser\s*\(|getSession\s*\(|auth\.uid|jwt\.verify|jwtVerify|"
    r"jsonwebtoken|\bjose\b|verify_jwt|requireAuth|withAuth|authMiddleware|"
    r"ensureAuth|isAuthenticated|assertAuth|getServerSession|"
    r"supabase\.auth\b|\bclerk|"
    r"headers(?:\.get)?\s*[\(\[]\s*['\"]authorization['\"]", re.I)
API_ROUTE_PATTERNS = (
    re.compile(r"^(?:src/)?pages/api/.+\.(?:ts|tsx|js|jsx|mjs)$"),
    re.compile(r"^(?:src/)?app/api/.+/route\.(?:ts|js)$"),
    re.compile(r"^api/.+\.(?:ts|js|mjs|py|go)$"),
    re.compile(r"^netlify/functions/[^/]+\.(?:ts|js|mjs|cjs)$"),
    re.compile(r"^functions/[^/]+\.(?:ts|js|mjs|cjs)$"),
)
SUPABASE_FN = re.compile(r"^(supabase/functions/([^/]+))/")


def find_surfaces(files: list[str]) -> list[tuple[str, list[str]]]:
    """Deterministic list of (surface_id, member_files)."""
    sup: dict[str, list[str]] = {}
    singles: list[str] = []
    for f in files:
        if ALLOWLIST_PATH.search(f):
            continue
        m = SUPABASE_FN.match(f)
        if m and m.group(2) != "_shared":
            sup.setdefault(m.group(1), []).append(f)
            continue
        if any(rx.match(f) for rx in API_ROUTE_PATTERNS):
            singles.append(f)
    surfaces = [(sid, sorted(sup[sid])) for sid in sorted(sup)]
    surfaces += [(f, [f]) for f in sorted(singles)]
    return surfaces


def scan_auth(cfg: Config, repo: Repo, files: list[str], add) -> dict:
    surfaces = find_surfaces(files)
    checked: list[str] = []
    unverified: list[str] = []
    for sid, members in surfaces:
        has_auth = False
        for rel in members:
            text = read_text(repo.path / rel)
            if text and AUTH_HINTS.search(text):
                has_auth = True
                break
        if has_auth:
            checked.append(sid)
            continue
        unverified.append(sid)
        primary = next((m for m in members
                        if Path(m).stem.lower() == "index"), members[0])
        add(make_finding(
            "auth.unverified_surface", repo.name, primary, None,
            f"surface {sid}: no auth middleware / JWT verification / "
            "getUser reference found"))
    return {"total": len(surfaces), "auth_checked": checked,
            "unverified": unverified}


# ------------------------------------------------------------ ci probes

WF_USES = re.compile(r"^\s*-?\s*uses:\s*([^\s#]+)")
WF_SECRET_KEY = re.compile(
    r"^\s*(?:-\s*)?['\"]?([A-Za-z0-9_\-]*(?:TOKEN|SECRET|PASSWORD|PASSWD|"
    r"API[-_]?KEY|ACCESS[-_]?KEY|AUTH)[A-Za-z0-9_\-]*)['\"]?\s*:\s*(.+?)\s*$",
    re.I)
TOKEN_PREFIX = re.compile(
    r"\b(ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|"
    r"xox[baprs]-[A-Za-z0-9\-]{10,})\b")
FIRST_PARTY_OWNERS = ("actions", "github")
SHA40 = re.compile(r"^[0-9a-f]{40}$")


def plaintext_wf_value(raw: str) -> str | None:
    v = raw.strip().strip("'\"").rstrip(",")
    if not v or "${{" in v or v.startswith(("secrets.", "env.", "$")):
        return None
    if v.lower() in ("true", "false", "none", "null") or v.isdigit():
        return None
    if len(v) < 8 or looks_fake(v):
        return None
    return v


def scan_ci(cfg: Config, repo: Repo, files: list[str], add) -> None:
    wf_files = sorted(f for f in files if f.startswith(".github/workflows/")
                      and f.endswith((".yml", ".yaml")))
    for rel in wf_files:
        text = read_text(repo.path / rel)
        if text is None:
            continue
        prt_reported = False
        for line_no, line in enumerate(text.splitlines(), 1):
            if not prt_reported and re.search(r"\bpull_request_target\b", line):
                add(make_finding("ci.pull_request_target", repo.name, rel,
                                 line_no, "pull_request_target trigger"))
                prt_reported = True
            m = WF_USES.match(line)
            if m:
                spec = m.group(1).strip("'\"")
                if not spec.startswith(("./", "docker://")):
                    name, _, ref = spec.partition("@")
                    owner = name.split("/")[0]
                    if (owner not in FIRST_PARTY_OWNERS
                            and (not ref or not SHA40.fullmatch(ref))):
                        add(make_finding(
                            "ci.unpinned_action", repo.name, rel, line_no,
                            f"uses: {spec} (not pinned to a commit SHA)"))
                continue
            m = WF_SECRET_KEY.match(line)
            if m:
                value = plaintext_wf_value(m.group(2))
                if value is not None:
                    add(make_finding(
                        "ci.plaintext_secret", repo.name, rel, line_no,
                        f"{m.group(1)}: {mask(value)}"))
                    continue
            m = TOKEN_PREFIX.search(line)
            if m:
                add(make_finding("ci.plaintext_secret", repo.name, rel,
                                 line_no, mask(m.group(1))))


# ---------------------------------------------------------- deps probes

LOCKFILES = (("package-lock.json", "npm"), ("npm-shrinkwrap.json", "npm"),
             ("pnpm-lock.yaml", "pnpm"), ("yarn.lock", "yarn"),
             ("bun.lockb", "bun"), ("bun.lock", "bun"),
             ("poetry.lock", "poetry"), ("uv.lock", "uv"),
             ("Pipfile.lock", "pipenv"), ("Cargo.lock", "cargo"),
             ("Gemfile.lock", "bundler"), ("go.sum", "go modules"))
JS_LOCKS = ("package-lock.json", "npm-shrinkwrap.json", "pnpm-lock.yaml",
            "yarn.lock", "bun.lockb", "bun.lock")
AUDIT_TOOLING_FILES = (".github/dependabot.yml", ".github/dependabot.yaml",
                       "renovate.json", "renovate.json5", ".renovaterc",
                       ".renovaterc.json", "audit-ci.json", "audit-ci.jsonc",
                       "osv-scanner.toml")
STALE_DAYS = 30


def count_dependencies(repo: Repo, files: list[str]) -> tuple[int, list[str]]:
    total = 0
    manifests: list[str] = []
    for rel in files:
        base = rel.rsplit("/", 1)[-1].lower()
        if base == "package.json" and "node_modules" not in rel:
            try:
                pkg = json.loads(read_text(repo.path / rel) or "{}")
            except (json.JSONDecodeError, TypeError):
                continue
            if isinstance(pkg, dict):
                manifests.append(rel)
                for sect in ("dependencies", "devDependencies"):
                    deps = pkg.get(sect)
                    if isinstance(deps, dict):
                        total += len(deps)
        elif base.startswith("requirements") and base.endswith(".txt"):
            text = read_text(repo.path / rel) or ""
            manifests.append(rel)
            total += sum(1 for ln in text.splitlines()
                         if ln.strip() and not ln.strip().startswith("#"))
        elif base == "pyproject.toml":
            import tomllib
            try:
                data = tomllib.loads(read_text(repo.path / rel) or "")
            except tomllib.TOMLDecodeError:
                continue
            manifests.append(rel)
            total += len((data.get("project") or {}).get("dependencies") or [])
    return total, sorted(manifests)


def run_npm_audit(repo: Repo) -> dict | str:
    if not shutil.which("npm"):
        return "not run (npm not found)"
    try:
        p = subprocess.run(["npm", "audit", "--json", "--package-lock-only"],
                           cwd=str(repo.path), capture_output=True, text=True,
                           timeout=180)
        data = json.loads(p.stdout or "{}")
        vulns = (data.get("metadata") or {}).get("vulnerabilities") or {}
        return {k: int(v) for k, v in sorted(vulns.items())
                if isinstance(v, (int, float))} or "not run (no counts parsed)"
    except Exception as e:  # best-effort only
        return f"not run (npm audit failed: {type(e).__name__})"


def run_pip_audit(repo: Repo, req: str) -> dict | str:
    if not shutil.which("pip-audit"):
        return "not run (pip-audit not found)"
    try:
        p = subprocess.run(["pip-audit", "-r", req, "--format", "json"],
                           cwd=str(repo.path), capture_output=True, text=True,
                           timeout=300)
        data = json.loads(p.stdout or "[]")
        deps = data.get("dependencies", data) if isinstance(data, dict) else data
        n = sum(len(d.get("vulns", [])) for d in deps if isinstance(d, dict))
        return {"vulnerable_findings": n}
    except Exception as e:
        return f"not run (pip-audit failed: {type(e).__name__})"


def scan_deps(cfg: Config, repo: Repo, files: list[str], add,
              run_audits: bool) -> dict:
    tracked = set(files)
    locks = [(lf, mgr) for lf, mgr in LOCKFILES if lf in tracked]
    if not locks:  # nested fallback (monorepo packages)
        for lf, mgr in LOCKFILES:
            if any(f.endswith("/" + lf) for f in files):
                locks.append((lf + " (nested)", mgr))
    dep_count, manifests = count_dependencies(repo, files)
    tooling = sorted(t for t in AUDIT_TOOLING_FILES if t in tracked)

    has_pkg = "package.json" in tracked
    root_js_locks = [lf for lf in JS_LOCKS if lf in tracked]
    if has_pkg and not root_js_locks and not any(
            f.endswith(tuple("/" + lf for lf in JS_LOCKS)) for f in files):
        add(make_finding(
            "deps.lockfile_missing", repo.name, "package.json", None,
            "package.json is tracked but no JS lockfile is committed"))
    if has_pkg and root_js_locks:
        mts = git_last_ts(repo, "package.json")
        lts = git_last_ts(repo, root_js_locks[0])
        if mts and lts and mts - lts > STALE_DAYS * 86400:
            days = (mts - lts) // 86400
            add(make_finding(
                "deps.lockfile_stale", repo.name, root_js_locks[0], None,
                f"package.json last touched {days} days after "
                f"{root_js_locks[0]}"))
    if manifests and not tooling:
        add(make_finding(
            "deps.no_audit_tooling", repo.name, manifests[0], None,
            "no Dependabot/Renovate/audit-ci/osv-scanner configuration found"))

    audits: dict[str, object] = {"npm": "not run (--run-audits not given)",
                                 "pip-audit": "not run (--run-audits not given)"}
    if run_audits:
        npm_lock = any(lf in tracked for lf in
                       ("package-lock.json", "npm-shrinkwrap.json"))
        audits["npm"] = (run_npm_audit(repo) if npm_lock
                         else "not run (no npm lockfile)")
        reqs = sorted(f for f in files
                      if f.rsplit("/", 1)[-1].lower().startswith("requirements")
                      and f.endswith(".txt"))
        audits["pip-audit"] = (run_pip_audit(repo, reqs[0]) if reqs
                               else "not run (no requirements file)")
    return {"manifests": manifests, "dependency_count": dep_count,
            "lockfiles": [lf for lf, _ in locks],
            "package_manager": locks[0][1] if locks else "unknown",
            "audit_tooling": tooling, "audits": audits}


# --------------------------------------------------------------- report


def build_markdown(doc: dict, history: bool, history_cap: int) -> str:
    counts = doc["counts"]
    md = [f"# Security triage -- {doc['client']}", "",
          f"Read-only day-1 sweep. Groups run: {', '.join(doc['groups'])}. "
          f"Repos: {', '.join(doc['repo_names'])}.",
          f"Findings: {counts['total']} "
          f"(high {counts['high']} / med {counts['med']} / low {counts['low']}).",
          ""]
    if doc.get("repo_errors"):
        md.append("## Repo errors")
        md.append("")
        for name in sorted(doc["repo_errors"]):
            md.append(f"- `{name}`: {doc['repo_errors'][name]}")
        md.append("")
    if "auth_surfaces" in doc:
        md += ["## Auth-surface inventory", "",
               "| Repo | Surfaces | Auth-checked | Unverified |",
               "|---|---|---|---|"]
        for name in sorted(doc["auth_surfaces"]):
            inv = doc["auth_surfaces"][name]
            md.append(f"| {name} | {inv['total']} | "
                      f"{len(inv['auth_checked'])} | {len(inv['unverified'])} |")
        unv = [(n, s) for n in sorted(doc["auth_surfaces"])
               for s in doc["auth_surfaces"][n]["unverified"]]
        if unv:
            md += ["", "Unverified surfaces:"]
            md += [f"- {n}: `{s}`" for n, s in unv]
        md.append("")
    md += ["## Findings", ""]
    if not doc["findings"]:
        md += ["No findings.", ""]
    for sev in ("high", "med", "low"):
        rows = [f for f in doc["findings"] if f["severity"] == sev]
        if not rows:
            continue
        md += [f"### {sev.upper()} ({len(rows)})", ""]
        for f in rows:
            loc = f["file"] or "(repo)"
            if f["line"]:
                loc += f":{f['line']}"
            md += [f"- **{f['id']}** `{f['class']}` -- {f['repo']} `{loc}`",
                   f"  - evidence: {f['evidence']}",
                   f"  - likelihood: {f['likelihood']}; proximity: "
                   f"{f['proximity']}",
                   f"  - fix: {f['remediation']}"]
        md.append("")
    if "dependency_posture" in doc:
        md += ["## Dependency posture", "",
               "| Repo | Pkg mgr | Lockfiles | Deps | Audit tooling "
               "| npm audit | pip-audit |",
               "|---|---|---|---|---|---|---|"]
        for name in sorted(doc["dependency_posture"]):
            p = doc["dependency_posture"][name]

            def _audit(v):
                return (json.dumps(v, sort_keys=True)
                        if isinstance(v, dict) else str(v))
            md.append(
                f"| {name} | {p['package_manager']} | "
                f"{', '.join(p['lockfiles']) or '-'} | "
                f"{p['dependency_count']} | "
                f"{', '.join(p['audit_tooling']) or '-'} | "
                f"{_audit(p['audits']['npm'])} | "
                f"{_audit(p['audits']['pip-audit'])} |")
        md.append("")
    md += [
        "## Depth + scrub notes",
        "",
        "- Day-1 triage pass, working tree"
        + (f" plus git history capped at {history_cap} commits."
           if history else " only (history scan not enabled)."),
        "- For exhaustive secret hunting run `gitleaks` or `trufflehog` over "
        "full history; for CVE depth run `npm audit` / `pip-audit` / "
        "`osv-scanner` with network access.",
        "- All evidence above is masked; raw secret values never leave the "
        "scanner.",
        "- `findings.json` is engagement work product: consultant-only "
        "storage. Share a curated, masked subset with the client (see "
        "`references/finding-rubric.md`).",
    ]
    return "\n".join(md) + "\n"


# ----------------------------------------------------------------- main


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog=PROG, description="Day-1 defensive security triage (read-only) "
        "over the repos in engagement.toml.")
    ap.add_argument("--config", help="engagement.toml (default: nearest one "
                    "walking upward)")
    ap.add_argument("--repos", help="comma-separated repo names (default: "
                    "all in config)")
    ap.add_argument("--out", help="output dir (default: <root>/security)")
    ap.add_argument("--groups", default=",".join(GROUPS),
                    help="probe groups to run (default: %(default)s)")
    ap.add_argument("--history", action="store_true",
                    help="also scan added lines in capped `git log -p` "
                    "(costs O(history); see --history-cap)")
    ap.add_argument("--history-cap", type=int, default=200,
                    help="max commits for --history (default: %(default)s)")
    ap.add_argument("--run-audits", action="store_true",
                    help="best-effort npm audit / pip-audit (needs network; "
                    "counts only)")
    ap.add_argument("--fail-on", choices=["high", "medium", "med", "low"],
                    help="exit 2 when a finding at/above this severity exists "
                    "(default: always exit 0 -- this is a report, not a gate)")
    args = ap.parse_args(argv)

    try:
        cfg = load_config(args.config)
    except ConfigError as e:
        die(str(e))

    groups = [g.strip() for g in args.groups.split(",") if g.strip()]
    bad = [g for g in groups if g not in GROUPS]
    if bad:
        die(f"unknown group(s) {bad}; valid: {', '.join(GROUPS)}")
    groups = [g for g in GROUPS if g in groups]

    repos = list(cfg.repos)
    if args.repos:
        try:
            repos = [cfg.repo(n.strip())
                     for n in args.repos.split(",") if n.strip()]
        except ConfigError as e:
            die(str(e))

    out_dir = Path(args.out) if args.out else cfg.root / "security"
    out_dir.mkdir(parents=True, exist_ok=True)

    findings: list[dict] = []
    seen_ids: set[str] = set()

    def add(f: dict) -> None:
        if f["id"] not in seen_ids:
            seen_ids.add(f["id"])
            findings.append(f)

    auth_surfaces: dict[str, dict] = {}
    posture: dict[str, dict] = {}
    repo_errors: dict[str, str] = {}

    for repo in repos:
        try:
            files = tracked_files(repo)
        except (RuntimeError, OSError) as e:
            repo_errors[repo.name] = str(e)
            continue
        if "secrets" in groups:
            scan_secrets(cfg, repo, files, add)
            if args.history:
                scan_history(cfg, repo, add, args.history_cap)
        if "rls" in groups:
            scan_rls(cfg, repo, files, add)
        if "auth" in groups:
            auth_surfaces[repo.name] = scan_auth(cfg, repo, files, add)
        if "ci" in groups:
            scan_ci(cfg, repo, files, add)
        if "deps" in groups:
            posture[repo.name] = scan_deps(cfg, repo, files, add,
                                           args.run_audits)

    findings.sort(key=lambda f: (f["repo"], f["class"], f["file"] or "",
                                 f["line"] or 0, f["id"]))
    counts = {"high": 0, "med": 0, "low": 0, "total": len(findings)}
    for f in findings:
        counts[f["severity"]] += 1

    doc: dict = {
        "schema": "security-triage/v1",
        "client": cfg.client,
        "groups": groups,
        "repo_names": [r.name for r in repos],
        "repo_errors": repo_errors,
        "history": {"enabled": bool(args.history), "cap": args.history_cap},
        "counts": counts,
        "findings": findings,
    }
    if "auth" in groups:
        doc["auth_surfaces"] = auth_surfaces
    if "deps" in groups:
        doc["dependency_posture"] = posture

    (out_dir / "findings.json").write_text(
        json.dumps(doc, indent=2, sort_keys=True) + "\n")
    (out_dir / "security-triage.md").write_text(
        build_markdown(doc, args.history, args.history_cap))

    sys.stderr.write(
        f"[{PROG}] wrote {out_dir / 'findings.json'} and "
        f"{out_dir / 'security-triage.md'} ({counts['total']} findings, "
        f"{counts['high']} high)\n")

    if args.fail_on:
        threshold = SEV_RANK["med" if args.fail_on == "medium" else args.fail_on]
        if any(SEV_RANK[f["severity"]] >= threshold for f in findings):
            sys.stderr.write(f"[{PROG}] --fail-on {args.fail_on}: threshold "
                             "met, exiting 2\n")
            return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
