"""Universal Project Profile configuration manager with strict JSON Schema validation."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, TypedDict


class ScoringWeights(TypedDict):
    demand: float
    attainability: float
    repo_fit: float


class ProfileThresholds(TypedDict):
    min_opportunity_score: float
    duplicate_jaccard_threshold: float
    transit_auto_brief_days: int


class ProfileValidationError(ValueError):
    """Raised when a profile JSON file violates PROFILE_JSON_SCHEMA (missing weights, thresholds, or types)."""


PROFILE_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": [
        "id",
        "name",
        "domain",
        "language",
        "country",
        "anchor_keyword",
        "scoring_weights",
        "thresholds",
        "toggles",
    ],
    "properties": {
        "id": {"type": "string", "minLength": 1},
        "name": {"type": "string", "minLength": 1},
        "domain": {"type": "string"},
        "repo_path": {"type": "string"},
        "language": {"type": "string", "minLength": 2},
        "country": {"type": "string", "minLength": 2},
        "trends_geo": {"type": "string"},
        "anchor_keyword": {"type": "string", "minLength": 1},
        "article_base_dir": {"type": "string"},
        "theme": {"type": "string", "enum": ["mystic", "ocean", "amber"]},
        "scoring_weights": {
            "type": "object",
            "required": ["demand", "attainability", "repo_fit"],
            "properties": {
                "demand": {"type": "number", "minimum": 0.0, "maximum": 1.0},
                "attainability": {"type": "number", "minimum": 0.0, "maximum": 1.0},
                "repo_fit": {"type": "number", "minimum": 0.0, "maximum": 1.0},
            },
        },
        "thresholds": {
            "type": "object",
            "required": [
                "min_opportunity_score",
                "duplicate_jaccard_threshold",
                "transit_auto_brief_days",
            ],
            "properties": {
                "min_opportunity_score": {"type": "number", "minimum": 0.0, "maximum": 100.0},
                "duplicate_jaccard_threshold": {"type": "number", "minimum": 0.1, "maximum": 1.0},
                "transit_auto_brief_days": {"type": "integer", "minimum": 1, "maximum": 90},
            },
        },
        "toggles": {"type": "object"},
    },
}

DEFAULT_SCORING_WEIGHTS: ScoringWeights = {
    "demand": 0.40,
    "attainability": 0.30,
    "repo_fit": 0.30,
}

DEFAULT_THRESHOLDS: ProfileThresholds = {
    "min_opportunity_score": 35.0,
    "duplicate_jaccard_threshold": 0.72,
    "transit_auto_brief_days": 14,
}


def validate_profile_schema(raw: Any, source_name: str = "<memory>") -> None:
    """Strictly validate a profile configuration dict against PROFILE_JSON_SCHEMA."""
    if not isinstance(raw, dict):
        raise ProfileValidationError(f"[{source_name}] Profile root must be a JSON object.")

    for req_key in PROFILE_JSON_SCHEMA["required"]:
        if req_key not in raw or raw[req_key] is None:
            raise ProfileValidationError(f"[{source_name}] Missing required field: '{req_key}'.")

    for str_key in ("id", "name", "language", "country", "anchor_keyword"):
        val = raw.get(str_key)
        if not isinstance(val, str) or not val.strip():
            raise ProfileValidationError(f"[{source_name}] Field '{str_key}' must be a non-empty string.")

    weights = raw.get("scoring_weights")
    if not isinstance(weights, dict):
        raise ProfileValidationError(f"[{source_name}] 'scoring_weights' must be a JSON object.")

    weight_sum = 0.0
    for wk in ("demand", "attainability", "repo_fit"):
        if wk not in weights:
            raise ProfileValidationError(f"[{source_name}] Missing required weight 'scoring_weights.{wk}'.")
        wv = weights[wk]
        if isinstance(wv, bool) or not isinstance(wv, (int, float)):
            raise ProfileValidationError(f"[{source_name}] 'scoring_weights.{wk}' must be numeric.")
        if not (0.0 <= float(wv) <= 1.0):
            raise ProfileValidationError(f"[{source_name}] 'scoring_weights.{wk}' must be between 0.0 and 1.0.")
        weight_sum += float(wv)

    if abs(weight_sum - 1.0) > 0.02:
        raise ProfileValidationError(
            f"[{source_name}] 'scoring_weights' must sum to 1.0 (got {weight_sum:.3f})."
        )

    thresholds = raw.get("thresholds")
    if not isinstance(thresholds, dict):
        raise ProfileValidationError(f"[{source_name}] 'thresholds' must be a JSON object.")

    for tk in ("min_opportunity_score", "duplicate_jaccard_threshold", "transit_auto_brief_days"):
        if tk not in thresholds:
            raise ProfileValidationError(f"[{source_name}] Missing required threshold 'thresholds.{tk}'.")
        tv = thresholds[tk]
        if isinstance(tv, bool) or not isinstance(tv, (int, float)):
            raise ProfileValidationError(f"[{source_name}] 'thresholds.{tk}' must be numeric.")

    min_opp = float(thresholds["min_opportunity_score"])
    if not (0.0 <= min_opp <= 100.0):
        raise ProfileValidationError(f"[{source_name}] 'thresholds.min_opportunity_score' must be in [0, 100].")

    jaccard = float(thresholds["duplicate_jaccard_threshold"])
    if not (0.1 <= jaccard <= 1.0):
        raise ProfileValidationError(
            f"[{source_name}] 'thresholds.duplicate_jaccard_threshold' must be in [0.1, 1.0]."
        )

    transit_days = int(thresholds["transit_auto_brief_days"])
    if not (1 <= transit_days <= 90):
        raise ProfileValidationError(
            f"[{source_name}] 'thresholds.transit_auto_brief_days' must be between 1 and 90."
        )

    if not isinstance(raw.get("toggles"), dict):
        raise ProfileValidationError(f"[{source_name}] 'toggles' must be a JSON object.")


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
    "theme": "mystic",
    "central_hub_pages": ["pages/articles.html", "sitemap.xml"],
    "scoring_weights": dict(DEFAULT_SCORING_WEIGHTS),
    "thresholds": dict(DEFAULT_THRESHOLDS),
    "toggles": {
        "trends_enabled": True,
        "serp_peek_enabled": True,
        "kanban_enabled": True,
        "astro_radar_enabled": True,
        "hide_covered_duplicates": True,
        "pinterest_enabled": True,
        "reddit_enabled": True,
    },
    "competitor_sitemaps": [
        "https://labyrinthos.co/sitemap.xml",
        "https://foreverconscious.com/sitemap.xml",
        "https://astrostyle.com/sitemap_index.xml",
    ],
    "subreddits": [
        "astrology",
        "AskAstrologers",
        "tarot",
        "Advancedastrology",
        "Zodiac",
    ],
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
    "theme": "ocean",
    "central_hub_pages": ["blog/index.html", "sitemap.xml"],
    "scoring_weights": dict(DEFAULT_SCORING_WEIGHTS),
    "thresholds": dict(DEFAULT_THRESHOLDS),
    "toggles": {
        "trends_enabled": True,
        "serp_peek_enabled": True,
        "kanban_enabled": True,
        "astro_radar_enabled": False,
        "hide_covered_duplicates": True,
        "pinterest_enabled": False,
        "reddit_enabled": False,
    },
    "competitor_sitemaps": [],
    "subreddits": [],
    "interactive_widgets": [],
    "seed_suggestions": [
        "keyword research guide",
        "technical seo checklist",
        "internal linking strategy",
    ],
}


class ProfileManager:
    """Loads, strictly schema-validates, and updates project profiles stored as JSON files."""

    def __init__(self, profiles_dir: Path, strict_startup_validation: bool = True) -> None:
        self.profiles_dir = Path(profiles_dir)
        self.profiles_dir.mkdir(parents=True, exist_ok=True)
        self._ensure_defaults()
        if strict_startup_validation:
            self.validate_all_on_disk()

    def _ensure_defaults(self) -> None:
        astro_file = self.profiles_dir / "astro-insight.json"
        generic_file = self.profiles_dir / "generic-starter.json"
        if not astro_file.exists():
            self.save_profile(DEFAULT_ASTRO_PROFILE)
        if not generic_file.exists():
            self.save_profile(DEFAULT_GENERIC_PROFILE)

    def validate_all_on_disk(self) -> None:
        """Strictly validate every profile JSON file before the HTTP server initializes."""
        for path in sorted(self.profiles_dir.glob("*.json")):
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
            except json.JSONDecodeError as exc:
                raise ProfileValidationError(f"[{path.name}] Malformed JSON: {exc}") from exc
            validate_profile_schema(raw, source_name=path.name)

    def _slugify(self, value: str) -> str:
        slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
        return slug or "custom-profile"

    def list_profiles(self) -> list[dict[str, Any]]:
        profiles: list[dict[str, Any]] = []
        for path in sorted(self.profiles_dir.glob("*.json")):
            raw = json.loads(path.read_text(encoding="utf-8"))
            validate_profile_schema(raw, source_name=path.name)
            profiles.append(self._normalize(raw))
        profiles.sort(key=lambda p: (0 if p["id"] == "astro-insight" else 1, p["name"].lower()))
        return profiles

    def get_profile(self, profile_id: str) -> dict[str, Any] | None:
        safe_id = self._slugify(profile_id)
        path = self.profiles_dir / f"{safe_id}.json"
        if not path.exists():
            return None
        raw = json.loads(path.read_text(encoding="utf-8"))
        validate_profile_schema(raw, source_name=path.name)
        return self._normalize(raw)

    def save_profile(self, payload: dict[str, Any], strict: bool = False) -> dict[str, Any]:
        if strict:
            validate_profile_schema(payload, source_name=str(payload.get("id") or "input"))
            norm = self._normalize(payload)
        else:
            norm = self._normalize(payload)
            validate_profile_schema(norm, source_name=norm["id"])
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
        return self.save_profile(prof, strict=True)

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
        default_toggles: dict[str, bool] = {
            "trends_enabled": True,
            "serp_peek_enabled": True,
            "kanban_enabled": True,
            "astro_radar_enabled": pid == "astro-insight",
            "hide_covered_duplicates": True,
            "pinterest_enabled": pid == "astro-insight",
            "reddit_enabled": pid == "astro-insight",
        }
        if isinstance(toggles_in, dict):
            for k in default_toggles:
                if k in toggles_in:
                    default_toggles[k] = bool(toggles_in[k])

        weights_in = raw.get("scoring_weights") if isinstance(raw.get("scoring_weights"), dict) else {}
        weights: ScoringWeights = {
            "demand": float(weights_in.get("demand", DEFAULT_SCORING_WEIGHTS["demand"])),
            "attainability": float(weights_in.get("attainability", DEFAULT_SCORING_WEIGHTS["attainability"])),
            "repo_fit": float(weights_in.get("repo_fit", DEFAULT_SCORING_WEIGHTS["repo_fit"])),
        }

        thresh_in = raw.get("thresholds") if isinstance(raw.get("thresholds"), dict) else {}
        thresholds: ProfileThresholds = {
            "min_opportunity_score": float(
                thresh_in.get("min_opportunity_score", DEFAULT_THRESHOLDS["min_opportunity_score"])
            ),
            "duplicate_jaccard_threshold": float(
                thresh_in.get("duplicate_jaccard_threshold", DEFAULT_THRESHOLDS["duplicate_jaccard_threshold"])
            ),
            "transit_auto_brief_days": int(
                thresh_in.get("transit_auto_brief_days", DEFAULT_THRESHOLDS["transit_auto_brief_days"])
            ),
        }

        theme = str(raw.get("theme") or ("mystic" if pid == "astro-insight" else "ocean")).strip().lower()
        if theme not in {"mystic", "ocean", "amber"}:
            theme = "mystic"

        return {
            "id": pid,
            "name": name,
            "domain": str(raw.get("domain") or "https://example.com").strip().rstrip("/"),
            "repo_path": str(raw.get("repo_path") or "").strip(),
            "language": str(raw.get("language") or "en").strip().lower(),
            "country": str(raw.get("country") or "us").strip().lower(),
            "trends_geo": str(raw.get("trends_geo") or "").strip().upper(),
            "anchor_keyword": str(raw.get("anchor_keyword") or "seo").strip().lower(),
            "article_base_dir": str(raw.get("article_base_dir") or "articles").strip().strip("/"),
            "theme": theme,
            "central_hub_pages": list(raw.get("central_hub_pages") or ["pages/articles.html", "sitemap.xml"]),
            "scoring_weights": weights,
            "thresholds": thresholds,
            "toggles": default_toggles,
            "competitor_sitemaps": list(
                raw.get("competitor_sitemaps")
                if raw.get("competitor_sitemaps") is not None
                else (DEFAULT_ASTRO_PROFILE["competitor_sitemaps"] if pid == "astro-insight" else [])
            ),
            "subreddits": list(
                raw.get("subreddits")
                if raw.get("subreddits") is not None
                else (DEFAULT_ASTRO_PROFILE["subreddits"] if pid == "astro-insight" else [])
            ),
            "interactive_widgets": list(raw.get("interactive_widgets") or []),
            "seed_suggestions": list(raw.get("seed_suggestions") or []),
        }
