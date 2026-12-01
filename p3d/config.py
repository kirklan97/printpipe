"""Config loading (stdlib tomllib, no dependencies)."""
from __future__ import annotations

import tomllib
from pathlib import Path

DEFAULT_PATH = Path(__file__).resolve().parent.parent / "config.toml"


def load_config(path: str | Path | None = None) -> dict:
    p = Path(path) if path else DEFAULT_PATH
    with open(p, "rb") as f:
        return tomllib.load(f)
