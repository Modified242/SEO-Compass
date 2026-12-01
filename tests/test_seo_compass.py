"""Automated unit and HTTP API integration tests for SEO Compass."""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.request
from datetime import datetime, timezone
from http.server import ThreadingHTTPServer
from pathlib import Path

from seo_compass.article_keywords import (
    _is_echo_or_noise,
    build_in_article_recommendations,
    extract_serp_in_topic_concepts,
    get_domain_and_repo_concepts,
)
from seo_compass.astro_radar import get_upcoming_celestial_events
from seo_compass.brief_generator import generate_content_brief
from seo_compass.db import CompassDB
from seo_compass.profiles import DEFAULT_ASTRO_PROFILE, ProfileManager
from seo_compass.repo_scanner import compute_angle_fingerprint, evaluate_repo_fit, scan_repository
from seo_compass.scorer import cluster_and_score_keywords
from seo_compass.server import CompassAppContext, create_handler
from seo_compass.trends import normalize_anchor_ratios


class TestSEOCompass(unittest.TestCase):
    def test_meeus_december_2026_ephemeris(self) -> None:
        """Verify pure-math ephemeris detects Dec 2026 Sagittarius New Moon, Solstice, and Cancer Full Moon."""
        start = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
        events = get_upcoming_celestial_events(start_dt=start, days_ahead=30)

        new_moons = [e for e in events if e["event_type"] == "New Moon"]
        ingresses = [e for e in events if e["event_type"] == "Season Ingress"]
        full_moons = [e for e in events if e["event_type"] == "Full Moon"]

        self.assertTrue(len(new_moons) >= 1)
        nm = new_moons[0]
        self.assertEqual(nm["sign"], "Sagittarius")
        self.assertIn(nm["date"], {"2026-12-08", "2026-12-09"})
        self.assertTrue(14 <= nm["degree"] <= 19, f"Expected ~16-17 deg Sagittarius, got {nm['degree']}")

        self.assertTrue(any(i["sign"] == "Capricorn" and i["date"] in {"2026-12-21", "2026-12-22"} for i in ingresses))
        self.assertTrue(any(f["sign"] == "Cancer" and f["date"] in {"2026-12-23", "2026-12-24"} for f in full_moons))

    def test_pillar_safe_duplicate_shield_and_spinoffs(self) -> None:
        """Existing pillar articles must shield duplicates while rewarding fresh spin-off angles."""
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "articles" / "zodiac").mkdir(parents=True)
            (repo / "articles" / "planets").mkdir(parents=True)
            (repo / "articles" / "guides").mkdir(parents=True)

            (repo / "index.html").write_text("<html><head><title>Astro Insight</title></head><body></body></html>", encoding="utf-8")
            (repo / "articles" / "zodiac" / "sagittarius.html").write_text(
                "<html><head><title>Sagittarius – Freedom, Adventure & Truth | Astro Insight</title></head>"
                "<body><h1>Sagittarius Zodiac Sign</h1></body></html>",
                encoding="utf-8",
            )
            (repo / "articles" / "planets" / "jupiter.html").write_text(
                "<html><head><title>Jupiter Planet Guide | Astro Insight</title></head><body><h1>Jupiter</h1></body></html>",
                encoding="utf-8",
            )
            (repo / "articles" / "guides" / "tarot-spreads.html").write_text(
                "<html><head><title>3-Card Tarot Spreads | Astro Insight</title></head><body><h1>Tarot Spreads</h1></body></html>",
                encoding="utf-8",
            )

            scan = scan_repository(str(repo))
            self.assertTrue(scan["accessible"])
            self.assertEqual(scan["page_count"], 4)

            # 1. Generic Sagittarius overview -> MUST be flagged as already_covered!
            dup_fit = evaluate_repo_fit("sagittarius zodiac sign traits", scan, [], DEFAULT_ASTRO_PROFILE)
            self.assertEqual(dup_fit["status"], "already_covered")
            self.assertEqual(dup_fit["duplicate_source"], "articles/zodiac/sagittarius.html")

            # 2. Sagittarius Tarot Card -> MUST be rewarded as fresh_spinoff + link to sagittarius & tarot-spreads + /#tarot!
            tarot_fit = evaluate_repo_fit("sagittarius tarot card", scan, [], DEFAULT_ASTRO_PROFILE)
            self.assertEqual(tarot_fit["status"], "fresh_spinoff")
            pillar_paths = [p["rel_path"] for p in tarot_fit["pillar_links"]]
            self.assertIn("articles/zodiac/sagittarius.html", pillar_paths)
            self.assertIn("articles/guides/tarot-spreads.html", pillar_paths)
            widget_urls = [w["url"] for w in tarot_fit["matched_widgets"]]
            self.assertIn("/#tarot", widget_urls)

            # 3. Sagittarius Compatibility -> fresh_spinoff + /#sync widget
            compat_fit = evaluate_repo_fit("sagittarius compatibility chart", scan, [], DEFAULT_ASTRO_PROFILE)
            self.assertEqual(compat_fit["status"], "fresh_spinoff")
            self.assertIn("/#sync", [w["url"] for w in compat_fit["matched_widgets"]])

    def test_clustering_kanban_shield_and_csv_import(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = CompassDB(Path(tmp) / "test.db")
            csv_sample = "Keyword,Avg. monthly searches,Competition\nsagittarius tarot card,5400,Low\n"
            imported = db.import_csv_text(csv_sample)
            self.assertEqual(imported, 1)

            raw_kws = [
                {"keyword": "sagittarius tarot card", "suggest_score": 82.0, "chrome_relevance": 950},
                {"keyword": "what tarot card represents sagittarius", "suggest_score": 76.0, "chrome_relevance": 850},
                {"keyword": "new moon in sagittarius december 2026", "suggest_score": 88.0, "chrome_relevance": 1050},
            ]
            empty_scan = {"accessible": False, "pages": [], "fingerprints": {}}
            res1 = cluster_and_score_keywords(raw_kws, DEFAULT_ASTRO_PROFILE, empty_scan, [], db, run_trends=False)
            # Both tarot queries share sagittarius::tarot::evergreen -> merged into 1 cluster!
            self.assertEqual(len(res1["clusters"]), 2)
            tarot_cluster = next(c for c in res1["clusters"] if "tarot" in c["primary_keyword"])
            self.assertEqual(tarot_cluster["imported_volume"], "5400")
            self.assertEqual(len(tarot_cluster["question_keywords"]), 1)

            # Now add tarot cluster to Kanban -> re-scoring shields it as in_kanban!
            fp = compute_angle_fingerprint("sagittarius tarot card")["fingerprint"]
            kb_item = db.upsert_kanban_item(
                "astro-insight",
                {"primary_keyword": "sagittarius tarot card", "fingerprint": fp, "status": "planned"},
            )
            res2 = cluster_and_score_keywords(raw_kws, DEFAULT_ASTRO_PROFILE, empty_scan, [kb_item], db, run_trends=False)
            tarot_after = next(c for c in res2["clusters"] if "tarot" in c["primary_keyword"])
            self.assertEqual(tarot_after["repo_status"], "in_kanban")
            self.assertLessEqual(tarot_after["opportunity_score"], 35.0)

    def test_anchor_trends_scaling_and_brief_generator(self) -> None:
        raw_ratios = {
            "new moon in sagittarius": {"anchor_ratio": 1.8, "momentum_ratio": 1.65, "sparkline": [10, 20, 85], "raw_mean": 28.0},
            "sagittarius tarot card": {"anchor_ratio": 0.45, "momentum_ratio": 1.05, "sparkline": [30, 32, 31], "raw_mean": 12.0},
        }
        norm = normalize_anchor_ratios(raw_ratios)
        self.assertGreater(norm["new moon in sagittarius"]["trends_score"], norm["sagittarius tarot card"]["trends_score"])
        self.assertEqual(norm["new moon in sagittarius"]["trend_direction"], "rising")
        self.assertIn("Breakout", norm["new moon in sagittarius"]["trend_badge"])

        sample_cluster = {
            "primary_keyword": "sagittarius tarot card",
            "suggested_slug": "articles/tarot/sagittarius-tarot-card.html",
            "supporting_keywords": ["temperance tarot sagittarius"],
            "question_keywords": ["what tarot card represents sagittarius"],
            "intent": "Informational",
            "funnel": "Top-of-Funnel",
            "opportunity_score": 84.5,
            "repo_badge": "Fresh Spin-Off Angle",
            "angle": "tarot",
            "fingerprint": "sagittarius::tarot::evergreen",
            "pillar_links": [{"rel_path": "articles/zodiac/sagittarius.html", "url_path": "/articles/zodiac/sagittarius.html", "title": "Sagittarius"}],
            "matched_widgets": [{"id": "tarot", "name": "The Arcana Spread", "url": "/#tarot", "cta_copy": "Draw 3 cards now."}],
        }
        brief = generate_content_brief(sample_cluster, DEFAULT_ASTRO_PROFILE)
        self.assertIn("Do NOT modify existing pillar articles", brief["antigravity_prompt"])
        self.assertIn("articles/zodiac/sagittarius.html", brief["brief_markdown"])

    def test_http_api_endpoints(self) -> None:
        """Verify HTTP handler routing & JSON/static responses using in-memory streams."""
        import io

        class _DummySocket:
            def __init__(self, raw_request: bytes) -> None:
                self._in = io.BytesIO(raw_request)
                self.out = io.BytesIO()

            def makefile(self, mode: str, *args, **kwargs):
                return self._in if "r" in mode else self.out

            def sendall(self, data: bytes) -> None:
                self.out.write(data)

            def close(self) -> None:
                pass

        class _DummyServer:
            server_name = "localhost"
            server_port = 8765

        def dispatch_http(handler_cls, raw_req: str) -> tuple[int, str]:
            sock = _DummySocket(raw_req.encode("utf-8"))
            handler_cls(sock, ("127.0.0.1", 55555), _DummyServer())
            resp_text = sock.out.getvalue().decode("utf-8", errors="replace")
            head, _, body = resp_text.partition("\r\n\r\n")
            status_code = int(head.splitlines()[0].split()[1])
            return status_code, body

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(__file__).resolve().parent.parent
            ctx = CompassAppContext(root_dir=root, data_dir=Path(tmp))
            ctx.profiles = ProfileManager(Path(tmp) / "profiles")
            handler_cls = create_handler(ctx)

            code, body = dispatch_http(handler_cls, "GET /api/health HTTP/1.1\r\nHost: localhost\r\n\r\n")
            self.assertEqual(code, 200)
            self.assertTrue(json.loads(body)["ok"])

            code, body = dispatch_http(handler_cls, "GET /api/profiles HTTP/1.1\r\nHost: localhost\r\n\r\n")
            self.assertEqual(code, 200)
            profs = json.loads(body)
            self.assertTrue(any(p["id"] == "astro-insight" for p in profs["profiles"]))

            code, body = dispatch_http(handler_cls, "GET /api/astro-radar?days=30 HTTP/1.1\r\nHost: localhost\r\n\r\n")
            self.assertEqual(code, 200)
            self.assertTrue(len(json.loads(body)["events"]) >= 2)

            code, body = dispatch_http(handler_cls, "GET / HTTP/1.1\r\nHost: localhost\r\n\r\n")
            self.assertEqual(code, 200)
            self.assertIn("SEO Compass", body)

    def test_data_backed_in_search_keyword_recommender(self) -> None:
        """Verify per-cluster keyword recommendations, selection proofs, top picks, and modifier radar."""
        with tempfile.TemporaryDirectory() as tmp:
            db = CompassDB(Path(tmp) / "rec.db")
            raw_kws = [
                {"keyword": "sagittarius tarot card meaning", "suggest_score": 89.0, "chrome_relevance": 1120, "best_rank": 1, "hit_count": 3},
                {"keyword": "what tarot card represents sagittarius", "suggest_score": 81.0, "chrome_relevance": 920, "best_rank": 2, "hit_count": 2},
                {"keyword": "temperance tarot card sagittarius", "suggest_score": 78.0, "chrome_relevance": 880, "best_rank": 3, "hit_count": 1},
                {"keyword": "sagittarius compatibility chart", "suggest_score": 86.0, "chrome_relevance": 1040, "best_rank": 1, "hit_count": 2},
                {"keyword": "sagittarius compatibility best matches", "suggest_score": 79.0, "chrome_relevance": 900, "best_rank": 3, "hit_count": 1},
                {"keyword": "new moon in sagittarius december 2026", "suggest_score": 92.0, "chrome_relevance": 1200, "best_rank": 1, "hit_count": 4},
            ]
            empty_scan = {"accessible": False, "pages": [], "fingerprints": {}}
            scored = cluster_and_score_keywords(
                raw_keywords=raw_kws,
                profile=DEFAULT_ASTRO_PROFILE,
                repo_scan=empty_scan,
                kanban_items=[],
                db=db,
                run_trends=False,
                seeds=["sagittarius"],
            )

            recs = scored["recommendations"]
            self.assertEqual(recs["total_evaluated_queries"], 6)
            self.assertEqual(len(recs["top_picks"]), 3)
            self.assertTrue(all(len(p["evidence_points"]) >= 3 for p in recs["top_picks"]))

            # Modifier radar should detect 'tarot' and 'compatibility' as recurring high-signal modifiers
            mod_names = [m["modifier"] for m in recs["modifier_radar"]]
            self.assertIn("tarot", mod_names)
            self.assertIn("compatibility", mod_names)

            # Verify per-cluster recommended_keywords
            tarot_cluster = next(c for c in scored["clusters"] if c["angle"] == "tarot")
            self.assertEqual(len(tarot_cluster["recommended_keywords"]), 3)
            self.assertEqual(tarot_cluster["recommended_keywords"][0]["role_code"], "primary")
            self.assertIn("Selected #1 out of 3 variants", tarot_cluster["primary_recommendation_proof"])

    def test_in_article_brief_keyword_discovery_and_anti_echo(self) -> None:
        """Verify true in-topic keyword discovery (SERP corpus + Domain Graph + Anti-Echo filter + dynamic Brief sync)."""
        pk = "sagittarius tarot card"
        pk_stems = {"sagittarius", "tarot", "card"}

        # 1. Anti-echo & anti-noise filter must reject lazy search-string repetitions & junk suffixes
        self.assertTrue(_is_echo_or_noise("sagittarius tarot card meaning", pk, pk_stems))
        self.assertTrue(_is_echo_or_noise("free sagittarius tarot card", pk, pk_stems))
        self.assertTrue(_is_echo_or_noise("sagittarius tarot card tattoo", pk, pk_stems))
        self.assertTrue(_is_echo_or_noise("sagittarius tarot card reddit", pk, pk_stems))
        self.assertFalse(_is_echo_or_noise("temperance tarot card", pk, pk_stems))
        self.assertFalse(_is_echo_or_noise("8 of wands", pk, pk_stems))

        # 2. Universal SERP competitor corpus mining on a non-astrology topic ('technical seo checklist')
        mock_serp = {
            "results": [
                {
                    "title": "Complete Technical SEO Checklist",
                    "snippet": "Improve crawl budget and core web vitals across your site.",
                    "headings": ["Core Web Vitals Optimization", "XML Sitemap & Robots.txt", "How do canonical tags prevent duplicate content?"],
                    "bold_terms": ["core web vitals", "structured data json ld"],
                    "body_text": "Every site audit starts with crawl budget, canonical tags, and core web vitals.",
                },
                {
                    "title": "Technical SEO Audit Guide",
                    "snippet": "Fix canonical tags, core web vitals, and structured data.",
                    "headings": ["Core Web Vitals Metrics", "Structured Data JSON LD"],
                    "bold_terms": ["crawl budget"],
                    "body_text": "Check your xml sitemap and crawl budget regularly.",
                },
            ]
        }
        mined = extract_serp_in_topic_concepts(mock_serp, "technical seo checklist")
        self.assertIn("core web vitals", mined)
        self.assertGreaterEqual(mined["core web vitals"]["serp_doc_count"], 2)

        # 3. Domain + Suggest validation for 'sagittarius tarot card' + dynamic Brief toggle sync
        domain_concepts = get_domain_and_repo_concepts(pk, "tarot", ["sagittarius"], {"pages": []})
        self.assertIn("temperance tarot card", domain_concepts)
        self.assertIn("wheel of fortune jupiter", domain_concepts)

        suggest_rows = [
            {"keyword": "temperance tarot card", "chrome_relevance": 1150, "suggest_score": 91.0, "best_rank": 1, "hit_count": 2},
            {"keyword": "temperance upright and reversed", "chrome_relevance": 940, "suggest_score": 82.0, "best_rank": 2, "hit_count": 1},
            {"keyword": "why is temperance the sagittarius card", "chrome_relevance": 860, "suggest_score": 76.0, "best_rank": 2, "hit_count": 1},
            {"keyword": "sagittarius tarot card tattoo", "chrome_relevance": 1200, "suggest_score": 95.0, "best_rank": 1, "hit_count": 1},
        ]
        ak = build_in_article_recommendations(pk, domain_concepts, suggest_rows)
        all_recommended = [
            k["keyword"]
            for grp in ak["groups"].values()
            for k in grp
        ]
        self.assertIn("temperance tarot card", all_recommended)
        self.assertNotIn("sagittarius tarot card tattoo", all_recommended)

        sample_cluster = {
            "primary_keyword": pk,
            "suggested_slug": "articles/tarot/sagittarius-tarot-card.html",
            "angle": "tarot",
            "intent": "Informational",
            "opportunity_score": 88.0,
            "repo_badge": "Fresh Spin-Off Angle",
        }
        brief1 = generate_content_brief(sample_cluster, DEFAULT_ASTRO_PROFILE, article_keywords=ak)
        self.assertIn("temperance tarot card", brief1["brief_markdown"])
        self.assertIn("temperance tarot card", brief1["antigravity_prompt"])

        # Uncheck 'temperance tarot card' -> should immediately disappear from brief & prompt!
        for grp in ak["groups"].values():
            for item in grp:
                if item["keyword"] == "temperance tarot card":
                    item["selected"] = False
        brief2 = generate_content_brief(sample_cluster, DEFAULT_ASTRO_PROFILE, article_keywords=ak)
        self.assertNotIn("temperance tarot card", brief2["antigravity_prompt"])


if __name__ == "__main__":
    unittest.main()
