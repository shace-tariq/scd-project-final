"""Prompt and rubric registry (M13). Files are versioned in git; every verdict records the versions used."""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml


def _find_dir(env_name: str, rel: str) -> Path:
    if os.environ.get(env_name):
        return Path(os.environ[env_name])
    for parent in Path(__file__).resolve().parents:
        if (parent / rel).is_dir():
            return parent / rel
    return Path("/app") / rel


@dataclass(frozen=True)
class Rubric:
    dimension: str
    version: int
    summary: str
    anchors: dict[int, str]
    features: list[str]
    rules: list[str]
    sha: str

    @property
    def ref(self) -> str:
        return f"{self.dimension}@v{self.version}"

    def prompt_block(self) -> str:
        lines = [f"Rubric {self.ref}: {self.summary}", "Anchors (0 to 5, higher is better for the student):"]
        lines += [f"  {k}: {v}" for k, v in sorted(self.anchors.items(), reverse=True)]
        lines += ["Rules:"] + [f"  - {r}" for r in self.rules]
        return "\n".join(lines)


@lru_cache(maxsize=1)
def rubrics() -> dict[str, Rubric]:
    out = {}
    for p in sorted(_find_dir("RUBRICS_DIR", "rubrics").glob("*.yaml")):
        raw = p.read_bytes()
        d = yaml.safe_load(raw)
        out[d["dimension"]] = Rubric(
            dimension=d["dimension"],
            version=int(d["version"]),
            summary=d.get("summary", ""),
            anchors={int(k): str(v) for k, v in d["anchors"].items()},
            features=list(d.get("features", [])),
            rules=list(d.get("rules", [])),
            sha=hashlib.sha256(raw).hexdigest()[:12],
        )
    return out


@lru_cache(maxsize=1)
def prompts() -> dict[str, dict[str, Any]]:
    out = {}
    for p in sorted(_find_dir("PROMPTS_DIR", "prompts").glob("*.yaml")):
        raw = p.read_bytes()
        d = yaml.safe_load(raw)
        out[d["name"]] = {**d, "sha": hashlib.sha256(raw).hexdigest()[:12]}
    return out


def rubric_set_version() -> str:
    """One id for the whole rubric set, used in cache keys and verdict records."""
    rs = rubrics()
    if not rs:
        return "r0"
    joined = "|".join(f"{r.ref}:{r.sha}" for r in rs.values())
    return "r-" + hashlib.sha256(joined.encode()).hexdigest()[:8]


def prompt(name: str) -> str:
    p = prompts().get(name)
    if p is None:
        raise KeyError(f"unknown prompt {name}")
    return str(p["system"])


def prompt_ref(name: str) -> str:
    p = prompts()[name]
    return f"{name}@v{p['version']}"
