"""Universal Project Profile configuration manager."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any


DEFAULT_ASTRO_PROFILE: dict[str, Any] = {
    "id": "astro-insight",
    "name": "Astro Insight",
    "domain": "https://astroinsight.space",
    "repo_path": "../Astro-Insight",
    "language": "en",
    "country": "us",
    "trends_geo": "",
    "anchor_keyword": "daily horoscope",
    "article_base_dir": "articles",
    "central_hub_pages": ["pages/articles.html", "sitemap.xml"],
    "toggles": {
        "trends_enabled": True,
        "serp_peek_enabled": True,
        "kanban_enabled": True,
        "astro_radar_enabled": True,
        "hide_covered_duplicates": True,
    },
    "interactive_widgets": [
        {
            "id": "sync",
            "name": "Cosmic Resonance Engine (Natal Synastry)",
            "url": "/#sync",
            "trigger_terms": [
                "compatibility",
                "synastry",
                "match",
                "matches",
                "love",
                "relationship",
                "dating",
                "marry",
                "soulmate",
                "venus",
                "mars",
            ],
            "cta_copy": "Test your exact birth-date Moon, Venus & Mars chemistry in the Cosmic Resonance Engine (/#sync).",
        },
        {
            "id": "tarot",
            "name": "The Arcana Spread (3-Card Tarot)",
            "url": "/#tarot",
            "trigger_terms": [
                "tarot",
                "card",
                "cards",
                "arcana",
                "temperance",
                "spread",
                "wands",
                "cups",
                "swords",
                "pentacles",
                "deck",
            ],
            "cta_copy": "Pull a live Past, Present & Future reading right now in The Arcana Spread (/#tarot).",
        },
        {
            "id": "core",
            "name": "Celestial Readings (Daily/Weekly/Monthly Horoscope)",
            "url": "/#core",
            "trigger_terms": [
                "daily",
                "horoscope",
                "today",
                "weekly",
                "monthly",
                "season",
                "new moon",
                "full moon",
                "transit",
                "retrograde",
                "forecast",
            ],
            "cta_copy": "Check your sign's live daily transit, aura & lunar forecast in Celestial Readings (/#core) and subscribe via /#newsletter.",
        },
    ],
    "seed_suggestions": [
        "new moon in sagittarius",
        "sagittarius tarot card",
        "sagittarius compatibility",
        "sun vs rising sign horoscope",
        "sagittarius season meaning",
        "sagittarius sun moon rising",
    ],
}

DEFAULT_GENERIC_PROFILE: dict[str, Any] = {
    "id": "generic-starter",
    "name": "Generic Web Project (Starter)",
    "domain": "https://example.com",
    "repo_path": "",
    "language": "en",
    "country": "us",
    "trends_geo": "",
    "anchor_keyword": "seo tools",
    "article_base_dir": "blog",
    "central_hub_pages": ["blog/index.html", "sitemap.xml"],
    "toggles": {
        "trends_enabled": True,
        "serp_peek_enabled": True,
        "kanban_enabled": True,
        "astro_radar_enabled": False,
        "hide_covered_duplicates": True,
    },
    "interactive_widgets": [],
    "seed_suggestions": [
        "keyword research guide",
        "technical seo checklist",
        "internal linking strategy",
    ],
}


class ProfileManager:
    """Loads, validates, and updates project profiles stored as JSON files."""

    def __init__(self, profiles_dir: Path) -> None:
        self.profiles_dir = Path(profiles_dir)
        self.profiles_dir.mkdir(parents=True, exist_ok=True)
        self._ensure_defaults()

    def _ensure_defaults(self) -> None:
        astro_file = self.profiles_dir / "astro-insight.json"
        generic_file = self.profiles_dir / "generic-starter.json"
        if not astro_file.exists():
            self.save_profile(DEFAULT_ASTRO_PROFILE)
        if not generic_file.exists():
            self.save_profile(DEFAULT_GENERIC_PROFILE)

    def _slugify(self, value: str) -> str:
        slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
        return slug or "custom-profile"

    def list_profiles(self) -> list[dict[str, Any]]:
        profiles: list[dict[str, Any]] = []
        for path in sorted(self.profiles_dir.glob("*.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and data.get("id"):
                    profiles.append(self._normalize(data))
            except (OSError, json.JSONDecodeError):
                continue
        # Put astro-insight first if present
        profiles.sort(key=lambda p: (0 if p["id"] == "astro-insight" else 1, p["name"].lower()))
        return profiles

    def get_profile(self, profile_id: str) -> dict[str, Any] | None:
        safe_id = self._slugify(profile_id)
        path = self.profiles_dir / f"{safe_id}.json"
        if not path.exists():
            return None
        try:
            return self._normalize(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError):
            return None

    def save_profile(self, payload: dict[str, Any]) -> dict[str, Any]:
        norm = self._normalize(payload)
        path = self.profiles_dir / f"{norm['id']}.json"
        path.write_text(json.dumps(norm, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        return norm

    def update_toggles(self, profile_id: str, toggles_patch: dict[str, Any]) -> dict[str, Any] | None:
        prof = self.get_profile(profile_id)
        if not prof:
            return None
        for k, v in toggles_patch.items():
            if k in prof["toggles"]:
                prof["toggles"][k] = bool(v)
        return self.save_profile(prof)

    def delete_profile(self, profile_id: str) -> bool:
        safe_id = self._slugify(profile_id)
        if safe_id in {"astro-insight", "generic-starter"}:
            return False
        path = self.profiles_dir / f"{safe_id}.json"
        if path.exists():
            path.unlink()
            return True
        return False

    def _normalize(self, raw: dict[str, Any]) -> dict[str, Any]:
        name = str(raw.get("name") or "Untitled Project").strip()
        pid = self._slugify(str(raw.get("id") or name))
        toggles_in = raw.get("toggles") if isinstance(raw.get("toggles"), dict) else {}
        default_toggles = {
            "trends_enabled": True,
            "serp_peek_enabled": True,
            "kanban_enabled": True,
            "astro_radar_enabled": pid == "astro-insight",
            "hide_covered_duplicates": True,
        }
        for k in default_toggles:
            if k in toggles_in:
                default_toggles[k] = bool(toggles_in[k])

        return {
            "id": pid,
            "name": name,
            "domain": str(raw.get("domain") or "").strip().rstrip("/"),
            "repo_path": str(raw.get("repo_path") or "").strip(),
            "language": str(raw.get("language") or "en").strip().lower(),
            "country": str(raw.get("country") or "us").strip().lower(),
            "trends_geo": str(raw.get("trends_geo") or "").strip().upper(),
            "anchor_keyword": str(raw.get("anchor_keyword") or "seo").strip().lower(),
            "article_base_dir": str(raw.get("article_base_dir") or "articles").strip().strip("/"),
            "central_hub_pages": list(raw.get("central_hub_pages") or ["pages/articles.html", "sitemap.xml"]),
            "toggles": default_toggles,
            "interactive_widgets": list(raw.get("interactive_widgets") or []),
            "seed_suggestions": list(raw.get("seed_suggestions") or []),
        }
