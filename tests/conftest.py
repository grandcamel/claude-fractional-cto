"""Shared test fixtures: synthetic git repos + engagement config.

Everything is generated on the fly — no client-derived fixture data may ever
be committed to this repo (see the hygiene gate in CI).
"""
from __future__ import annotations

import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

LIB = Path(__file__).resolve().parents[1] / "lib"
if str(LIB) not in sys.path:
    sys.path.insert(0, str(LIB))


def _git(repo: Path, *args: str, env: dict | None = None) -> str:
    import os
    e = dict(os.environ)
    e.update({"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null",
              "HOME": str(repo)})
    if env:
        e.update(env)
    out = subprocess.run(["git", "-C", str(repo), *args],
                         capture_output=True, text=True, env=e)
    if out.returncode != 0:
        raise RuntimeError(f"git {args} failed: {out.stderr}")
    return out.stdout


def make_commit(repo: Path, files: dict[str, str], message: str,
                author_date: str, committer_date: str | None = None) -> None:
    for rel, content in files.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", message, "--quiet",
         env={"GIT_AUTHOR_DATE": author_date,
              "GIT_COMMITTER_DATE": committer_date or author_date,
              "GIT_AUTHOR_NAME": "synthetic", "GIT_AUTHOR_EMAIL": "s@x.test",
              "GIT_COMMITTER_NAME": "synthetic", "GIT_COMMITTER_EMAIL": "s@x.test"})


@pytest.fixture
def synthetic_repo(tmp_path):
    """Factory: create a git repo with an origin/main ref and controlled
    commits. Returns (repo_path, make_commit_fn)."""
    def build(name: str = "repo1") -> Path:
        repo = tmp_path / name
        repo.mkdir()
        _git(repo, "init", "--quiet", "-b", "main")
        make_commit(repo, {"src/app.ts": "let a = 1\n"}, "init",
                    "2025-01-06T10:00:00 +0000")
        # a placeholder-dated scaffolding commit (should be excluded by cutoff)
        make_commit(repo, {"scaffold.txt": "x\n"}, "scaffold",
                    "2019-01-01T00:00:00 +0000")
        make_commit(repo, {"src/app.ts": "let a = 1\nlet b = 2\n",
                           "pnpm-lock.yaml": "lock: 1\n"}, "feature",
                    "2025-01-14T11:00:00 +0000")
        # simulate origin/main without a network remote
        _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
        return repo
    return build


@pytest.fixture
def synthetic_engagement(tmp_path, synthetic_repo):
    """An analysis-root dir containing engagement.toml + two synthetic repos.
    Returns the analysis root path."""
    root = tmp_path / "analysis"
    root.mkdir()
    r1 = synthetic_repo("alpha")
    r2 = synthetic_repo("beta")
    (root / "engagement.toml").write_text(textwrap.dedent(f"""\
        client = "testco"
        seed = 42

        [[repos]]
        name = "alpha"
        path = "{r1}"
        remote = "testco/alpha"

        [[repos]]
        name = "beta"
        path = "{r2}"

        [canonical]
        no_merges = true
        date_field = "author"
        placeholder_cutoff = "2024-01-01"

        [churn]
        generated_globs = ["**/pnpm-lock.yaml", "**/vendor/**"]
        """))
    return root
