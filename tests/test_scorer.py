"""Unit tests for Opportunity Scorer, configurable weights, clustering & Anchor Trends normalization."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from seo_compass.db import CompassDB
from seo_compass.profiles import DEFAULT_ASTRO_PROFILE
from seo_compass.repo_scanner import compute_angle_fingerprint
from seo_compass.scorer import cluster_and_score_keywords
from seo_compass.trends import normalize_anchor_ratios


class TestScorerAndTrends(unittest.TestCase):
    def test_clustering_kanban_shield_and_csv_import(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = CompassDB(Path(tmp) / "test.db")
            csv_sample = "Keyword,Avg. monthly searches,Competition\nsagittarius tarot card,5400,Low\n"
            self.assertEqual(db.import_csv_text(csv_sample), 1)

            raw_kws = [
                {"keyword": "sagittarius tarot card", "suggest_score": 82.0, "chrome_relevance": 950, "best_rank": 1, "hit_count": 2},
                {"keyword": "what tarot card represents sagittarius", "suggest_score": 76.0, "chrome_relevance": 850, "best_rank": 2, "hit_count": 1},
                {"keyword": "new moon in sagittarius december 2026", "suggest_score": 88.0, "chrome_relevance": 1050, "best_rank": 1, "hit_count": 3},
            ]
            empty_scan = {"accessible": False, "pages": [], "fingerprints": {}}
            res1 = cluster_and_score_keywords(raw_kws, DEFAULT_ASTRO_PROFILE, empty_scan, [], db, run_trends=False)
            self.assertEqual(len(res1["clusters"]), 2)
            tarot_cluster = next(c for c in res1["clusters"] if "tarot" in c["primary_keyword"])
            self.assertEqual(tarot_cluster["imported_volume"], "5400")
            self.assertEqual(len(tarot_cluster["question_keywords"]), 1)

            fp = compute_angle_fingerprint("sagittarius tarot card")["fingerprint"]
            kb_item = db.upsert_kanban_item(
                "astro-insight",
                {"primary_keyword": "sagittarius tarot card", "fingerprint": fp, "status": "planned"},
            )
            res2 = cluster_and_score_keywords(raw_kws, DEFAULT_ASTRO_PROFILE, empty_scan, [kb_item], db, run_trends=False)
            tarot_after = next(c for c in res2["clusters"] if "tarot" in c["primary_keyword"])
            self.assertEqual(tarot_after["repo_status"], "in_kanban")
            self.assertLessEqual(tarot_after["opportunity_score"], 35.0)

    def test_anchor_trends_normalization_and_search_recommender(self) -> None:
        raw_ratios = {
            "new moon in sagittarius": {"anchor_ratio": 1.8, "momentum_ratio": 1.65, "sparkline": [10, 20, 85], "raw_mean": 28.0},
            "sagittarius tarot card": {"anchor_ratio": 0.45, "momentum_ratio": 1.05, "sparkline": [30, 32, 31], "raw_mean": 12.0},
        }
        norm = normalize_anchor_ratios(raw_ratios)
        self.assertGreater(norm["new moon in sagittarius"]["trends_score"], norm["sagittarius tarot card"]["trends_score"])
        self.assertIn("Breakout", norm["new moon in sagittarius"]["trend_badge"])

        with tempfile.TemporaryDirectory() as tmp:
            db = CompassDB(Path(tmp) / "rec.db")
            raw_kws = [
                {"keyword": "sagittarius tarot card", "suggest_score": 89.0, "chrome_relevance": 1120, "best_rank": 1, "hit_count": 3},
                {"keyword": "what tarot card represents sagittarius", "suggest_score": 81.0, "chrome_relevance": 920, "best_rank": 2, "hit_count": 2},
                {"keyword": "sagittarius compatibility chart", "suggest_score": 86.0, "chrome_relevance": 1040, "best_rank": 1, "hit_count": 2},
                {"keyword": "sagittarius compatibility best matches", "suggest_score": 79.0, "chrome_relevance": 900, "best_rank": 3, "hit_count": 1},
            ]
            scored = cluster_and_score_keywords(
                raw_keywords=raw_kws,
                profile=DEFAULT_ASTRO_PROFILE,
                repo_scan={"accessible": False, "pages": [], "fingerprints": {}},
                kanban_items=[],
                db=db,
                run_trends=False,
                seeds=["sagittarius"],
            )
            mod_names = [m["modifier"] for m in scored["recommendations"]["modifier_radar"]]
            self.assertIn("tarot", mod_names)
            self.assertIn("compatibility", mod_names)
