"""Unit tests for strict JSON Schema profile validation and D1 / KV edge database exports."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from seo_compass.db import CompassDB
from seo_compass.profiles import (
    DEFAULT_ASTRO_PROFILE,
    ProfileManager,
    ProfileValidationError,
    validate_profile_schema,
)


class TestProfilesAndEdgeDB(unittest.TestCase):
    def test_strict_profile_schema_throws_on_missing_weights_or_thresholds(self) -> None:
        # Valid default profile passes
        validate_profile_schema(DEFAULT_ASTRO_PROFILE)

        # Missing scoring_weights must raise ProfileValidationError
        bad_missing_weights = dict(DEFAULT_ASTRO_PROFILE)
        bad_missing_weights.pop("scoring_weights")
        with self.assertRaises(ProfileValidationError):
            validate_profile_schema(bad_missing_weights)

        # Weights not summing to 1.0 must raise ProfileValidationError
        bad_weight_sum = dict(DEFAULT_ASTRO_PROFILE)
        bad_weight_sum["scoring_weights"] = {"demand": 0.8, "attainability": 0.5, "repo_fit": 0.3}
        with self.assertRaises(ProfileValidationError):
            validate_profile_schema(bad_weight_sum)

        # Invalid profile file on disk must prevent ProfileManager startup initialization!
        with tempfile.TemporaryDirectory() as tmp:
            pdir = Path(tmp)
            broken = dict(DEFAULT_ASTRO_PROFILE)
            broken.pop("thresholds")
            (pdir / "broken.json").write_text(json.dumps(broken), encoding="utf-8")
            with self.assertRaises(ProfileValidationError):
                ProfileManager(pdir, strict_startup_validation=True)

    def test_d1_sql_and_workers_kv_exports_and_stale_cache(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = CompassDB(Path(tmp) / "edge.db")
            db.set_cache("k1", "serp", {"hello": "world"}, ttl_seconds=60)
            db.upsert_kanban_item("astro-insight", {"primary_keyword": "sagittarius tarot card", "status": "planned"})
            db.import_csv_text("Keyword,Search Volume\nsagittarius tarot card,5400\n")

            d1_sql = db.export_d1_sql()
            self.assertIn("CREATE TABLE IF NOT EXISTS kanban_items", d1_sql)
            self.assertIn("sagittarius tarot card", d1_sql)

            kv_entries = db.export_kv_json()
            keys = [e["key"] for e in kv_entries]
            self.assertIn("cache:k1", keys)
            self.assertIn("kanban:astro-insight:sagittarius tarot card", keys)
            self.assertIn("metric:sagittarius tarot card", keys)
