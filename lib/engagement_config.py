"""Engagement config loader shared by every fractional-cto tool.

One `engagement.toml` at the analysis-repo root replaces every per-client
constant (repo list, canonical-spine methodology knobs, generated-file globs,
RNG seed). Tools accept `--config PATH`; when omitted they walk upward from
the current directory to find the nearest `engagement.toml`.

Stdlib only (tomllib) — the plugin ships with zero third-party dependencies.
"""
from __future__ import annotations

import fnmatch
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

CONFIG_NAME = "engagement.toml"

# CVD-safe categorical palette (dashboards assign by repo index; override
# per-repo with `color = "#rrggbb"` in the [[repos]] entry).
PALETTE = ["#58a6ff", "#3fb950", "#d29922", "#f778ba", "#a371f7", "#f85149",
           "#39c5cf", "#e3b341"]

DEFAULT_GENERATED_GLOBS = (
    "**/*.lock", "**/*.lockb", "**/*.snap",
    "**/bun.lock", "**/bun.lockb", "**/package-lock.json", "**/yarn.lock",
    "**/pnpm-lock.yaml", "**/components.json",
    "**/integrations/supabase/types.ts",
    "**/vendor/**", "**/node_modules/**", "**/dist/**", "**/.next/**",
)

# Which extensions count as "source" is engagement content — override with
# `source_extensions` under [churn]. This default is deliberately broad.
DEFAULT_SRC_EXT = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".sql",
                   ".py", ".css", ".scss", ".html", ".svelte", ".vue",
                   ".toml", ".yml", ".yaml", ".json", ".md", ".sh", ".go",
                   ".rs", ".rb", ".java", ".kt", ".swift")
SRC_EXT = set(DEFAULT_SRC_EXT)  # backwards-compat module constant


class ConfigError(ValueError):
    """Raised for a missing or structurally invalid engagement.toml."""


@dataclass(frozen=True)
class Repo:
    name: str
    path: Path                     # absolute (resolved against the config dir)
    remote: str = ""               # "owner/repo" when hosted
    default_branch: str = "main"
    color: str = ""                # dashboards fall back to PALETTE by index


@dataclass(frozen=True)
class Config:
    client: str
    seed: int
    repos: tuple[Repo, ...]
    no_merges: bool
    date_field: str                # "author" | "committer"
    placeholder_cutoff: str        # ISO date; commits dated before are excluded
    generated_globs: tuple[str, ...]
    # Ref that blame-survival tools measure at. Default "HEAD" (the local
    # analysis checkout — the original methodology). "{default_branch}"
    # expands per repo, e.g. "origin/{default_branch}" pins survival to the
    # fetched remote tip instead.
    blame_ref: str = "HEAD"
    src_ext: tuple[str, ...] = DEFAULT_SRC_EXT
    dirs: dict = field(default_factory=dict)
    root: Path = Path(".")         # directory containing engagement.toml

    def repo(self, name: str) -> Repo:
        for r in self.repos:
            if r.name == name:
                return r
        raise ConfigError(f"repo {name!r} not in engagement.toml "
                          f"(have: {[r.name for r in self.repos]})")

    def repo_color(self, name: str) -> str:
        for i, r in enumerate(self.repos):
            if r.name == name:
                return r.color or PALETTE[i % len(PALETTE)]
        raise ConfigError(f"repo {name!r} not in engagement.toml")

    def log_range_args(self, repo: Repo) -> list[str]:
        """Canonical `git log` selector: remote default branch, merge and
        placeholder-date policy from [canonical]."""
        args = [f"origin/{repo.default_branch}"]
        if self.no_merges:
            args.append("--no-merges")
        return args

    def is_placeholder(self, iso_date: str) -> bool:
        """True when a commit's ISO date falls before the placeholder cutoff
        (scaffolding tools sometimes stamp epoch-ish dates)."""
        return bool(self.placeholder_cutoff) and iso_date[:10] < self.placeholder_cutoff

    def is_generated(self, path: str) -> bool:
        p = path.lstrip("./")
        return any(fnmatch.fnmatch(p, g) or fnmatch.fnmatch("/" + p, g)
                   for g in self.generated_globs)

    def is_source(self, path: str) -> bool:
        dot = path.rfind(".")
        return (dot != -1 and path[dot:].lower() in self.src_ext
                and not self.is_generated(path))


def find_config(start: Path | None = None) -> Path:
    cur = (start or Path.cwd()).resolve()
    for d in (cur, *cur.parents):
        cand = d / CONFIG_NAME
        if cand.is_file():
            return cand
    raise ConfigError(
        f"no {CONFIG_NAME} found from {cur} upward; pass --config PATH or "
        f"scaffold one with the client-workspace skill")


def load_config(path: Path | str | None = None) -> Config:
    cfg_path = Path(path) if path else find_config()
    if not cfg_path.is_file():
        raise ConfigError(f"config not found: {cfg_path}")
    with open(cfg_path, "rb") as fh:
        raw = tomllib.load(fh)

    root = cfg_path.parent.resolve()
    repos_raw = raw.get("repos") or []
    if not repos_raw:
        raise ConfigError("engagement.toml needs at least one [[repos]] entry")
    repos = []
    for r in repos_raw:
        if "name" not in r or "path" not in r:
            raise ConfigError(f"[[repos]] entry needs name and path: {r}")
        p = Path(r["path"])
        repos.append(Repo(
            name=r["name"],
            path=(p if p.is_absolute() else root / p).resolve(),
            remote=r.get("remote", ""),
            default_branch=r.get("default_branch", "main"),
            color=r.get("color", ""),
        ))
    names = [r.name for r in repos]
    if len(set(names)) != len(names):
        raise ConfigError(f"duplicate repo names in engagement.toml: {names}")

    canonical = raw.get("canonical", {})
    date_field = canonical.get("date_field", "author")
    if date_field not in ("author", "committer"):
        raise ConfigError(f"canonical.date_field must be author|committer, "
                          f"got {date_field!r}")
    blame_ref = str(canonical.get("blame_ref", "HEAD")).strip()
    if not blame_ref:
        raise ConfigError("canonical.blame_ref must be a non-empty git rev "
                          "(default \"HEAD\")")

    churn = raw.get("churn", {})
    src_ext = tuple(e.lower() if e.startswith(".") else "." + e.lower()
                    for e in churn.get("source_extensions", DEFAULT_SRC_EXT))
    return Config(
        client=raw.get("client", root.name),
        seed=int(raw.get("seed", 0)),
        repos=tuple(repos),
        no_merges=bool(canonical.get("no_merges", True)),
        date_field=date_field,
        placeholder_cutoff=str(canonical.get("placeholder_cutoff", "")),
        blame_ref=blame_ref,
        generated_globs=tuple(churn.get("generated_globs",
                                        DEFAULT_GENERATED_GLOBS)),
        src_ext=src_ext,
        dirs=dict(raw.get("dirs", {})),
        root=root,
    )
