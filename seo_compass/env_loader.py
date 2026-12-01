"""Zero-dependency `.env` loader & typed configuration accessor."""

from __future__ import annotations

import os
from pathlib import Path


def load_dotenv_file(dotenv_path: Path | None = None) -> dict[str, str]:
    """Parse a `.env` file into `os.environ` without overriding pre-existing shell variables."""
    root = Path(__file__).resolve().parent.parent
    target = dotenv_path or (root / ".env")
    loaded: dict[str, str] = {}
    if not target.is_file():
        return loaded

    try:
        content = target.read_text(encoding="utf-8")
    except OSError:
        return loaded

    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        k = key.strip()
        v = val.strip().strip('"').strip("'")
        if not k:
            continue
        # Ignore placeholder mock values from .env.example if accidentally copied verbatim
        if v.endswith("_here"):
            continue
        loaded[k] = v
        if k not in os.environ:
            os.environ[k] = v
    return loaded


def get_env(key: str, default: str = "") -> str:
    val = os.environ.get(key, default).strip()
    if val.endswith("_here"):
        return default
    return val


def get_env_int(key: str, default: int) -> int:
    raw = get_env(key, "")
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default
