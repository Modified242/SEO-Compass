"""Comprehensive unit & integration tests for all unified SEO Compass 3.0 features."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from seo_compass.astro_radar import evaluate_seasonality, get_upcoming_celestial_events
from seo_compass.brief_generator import generate_content_brief
from seo_compass.competitor_gap import (
    normalize_sitemap_url,
    parse_sitemap_xml_text,
    score_competitor_entries,
)
from seo_compass.db import CompassDB
from seo_compass.desktop_app import DesktopController
from seo_compass.hub_clusters import build_hub_clusters, generate_hub_cluster_brief
from seo_compass.i18n import get_translations, normalize_lang, t
from seo_compass.profiles import DEFAULT_ASTRO_PROFILE, ProfileManager
from seo_compass.repo_scanner import (
    build_competitor_brand_stems,
    detect_competitor_brand_noise,
    detect_title_fix,
    find_title_fix_opportunities,
    is_competitor_brand_query,
    scan_repository,
)
from seo_compass.scorer import cluster_and_score_keywords
from seo_compass.serp_peek import compute_serp_xray, inspect_serp_top10
from seo_compass.server import CompassAppContext, create_handler
from seo_compass.site_audit import analyze_audited_pages, parse_page_audit_signals
from seo_compass.site_monitor import (
    check_topic_similarity,
    find_related_live_articles,
    import_local_drafts_folder,
    sync_kanban_release_status,
)
from seo_compass.social_trends import merge_multi_channel_topics, parse_reddit_listing_posts


class TestUnifiedSEOCompassV3(unittest.TestCase):
    def test_i18n_en_uk_hu_localization(self) -> None:
        self.assertEqual(normalize_lang("ua"), "uk")
        self.assertEqual(normalize_lang("HU"), "hu")
        self.assertEqual(normalize_lang("unknown"), "en")
        self.assertIn("92%", t("en", "st_dup", sim=92))
        self.assertIn("92%", t("uk", "st_dup", sim=92))
        self.assertIn("92%", t("hu", "st_dup", sim=92))
        self.assertEqual(len(get_translations("en")["filters"]), 10)
        self.assertEqual(len(get_translations("uk")["filters"]), 10)
        self.assertEqual(len(get_translations("hu")["filters"]), 10)

    def test_multi_channel_reddit_parser_and_cross_channel_fusion(self) -> None:
        reddit_json = {
            "data": {
                "children": [
                    {
                        "data": {
                            "title": "Venus in Scorpio synastry obsession explained",
                            "ups": 140,
                            "num_comments": 45,
                            "upvote_ratio": 0.94,
                            "stickied": False,
                            "permalink": "/r/astrology/comments/abc/venus_scorpio/",
                        }
                    },
                    {
                        "data": {
                            "title": "Pinned Weekly Rules Thread",
                            "ups": 999,
                            "num_comments": 200,
                            "upvote_ratio": 0.99,
                            "stickied": True,
                        }
                    },
                ]
            }
        }
        r_items = parse_reddit_listing_posts(reddit_json, "astrology", "hot", {"venus", "scorpio"})
        self.assertEqual(len(r_items), 1)
        self.assertEqual(r_items[0]["source"], "r/astrology (hot)")
        self.assertGreaterEqual(r_items[0]["score"], 60)

        google_kws = [
            {"keyword": "venus in scorpio", "suggest_score": 78.0, "chrome_relevance": 900, "best_rank": 1, "hit_count": 2},
        ]
        pin_items = [
            {
                "topic": "venus in scorpio",
                "keyword": "venus in scorpio",
                "source": "Pinterest US",
                "channel": "pinterest",
                "score": 84,
                "suggest_score": 84.0,
                "intent": "Synastry / Love",
                "competition": "Low (Visual)",
            },
            {
                "topic": "scorpio tarot spread ritual",
                "keyword": "scorpio tarot spread ritual",
                "source": "Pinterest US",
                "channel": "pinterest",
                "score": 88,
                "suggest_score": 88.0,
                "intent": "Tarot / Spreads",
                "competition": "Low (Visual)",
            },
        ]
        fused = merge_multi_channel_topics(google_kws, pin_items, r_items)
        by_kw = {x["keyword"]: x for x in fused}
        # Cross-channel convergence merges Google US + Pinterest US and adds +6 bonus
        self.assertIn("Google US + Pinterest US", by_kw["venus in scorpio"]["source"])
        self.assertEqual(by_kw["venus in scorpio"]["score"], 84)
        self.assertIn("scorpio tarot spread ritual", by_kw)
        self.assertEqual(len(fused), 3)

    def test_site_monitor_fuzzy_similarity_drafts_and_release_sync(self) -> None:
        articles = [
            {
                "url": "https://astroinsight.space/articles/venus-in-scorpio-meaning.html",
                "slug": "venus-in-scorpio-meaning",
                "title": "Venus in Scorpio Meaning and Love Compatibility",
                "source_type": "live_site",
            },
            {
                "url": "https://astroinsight.space/articles/mercury-retrograde-pisces.html",
                "slug": "mercury-retrograde-pisces",
                "title": "Mercury Retrograde in Pisces Survival Guide",
                "source_type": "live_site",
            },
        ]
        kanban = [{"primary_keyword": "saturn return in 8th house", "status": "drafting", "suggested_slug": "articles/saturn.html"}]

        dup = check_topic_similarity("venus in scorpio meaning", articles, kanban_items=kanban, lang="en")
        self.assertEqual(dup["status_code"], "duplicate")
        self.assertGreaterEqual(dup["similarity"], 80)

        queued = check_topic_similarity("saturn return in 8th house", articles, kanban_items=kanban, lang="en")
        self.assertEqual(queued["status_code"], "queued")

        uniq = check_topic_similarity("pluto in aquarius tarot spread", articles, kanban_items=kanban, lang="en")
        self.assertEqual(uniq["status_code"], "unique")

        related = find_related_live_articles("scorpio love synastry", articles, limit=3)
        self.assertEqual(len(related), 1)
        self.assertIn("venus-in-scorpio", related[0]["url"])

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            (tmp_path / "full-moon-leo.html").write_text("<html><body><h1>Full Moon in Leo Rituals</h1></body></html>", encoding="utf-8")
            (tmp_path / "lilith-guide.md").write_text("# Black Moon Lilith in Natal Chart\nContent", encoding="utf-8")
            drafts = import_local_drafts_folder(str(tmp_path))
            self.assertEqual(len(drafts), 2)

            db = CompassDB(tmp_path / "test.db")
            db.upsert_kanban_item(
                "astro-insight",
                {"primary_keyword": "mercury retrograde in pisces", "status": "drafting"},
            )
            sync_res = sync_kanban_release_status(db, "astro-insight", articles, lang="en")
            self.assertEqual(sync_res["published_detected"], 1)
            updated_kb = db.list_kanban("astro-insight")
            self.assertEqual(updated_kb[0]["status"], "published")
            self.assertIn("mercury-retrograde-pisces.html", updated_kb[0]["live_url"])

    def test_site_health_auditor_flags_technical_issues_and_healthy_state(self) -> None:
        base = "https://astroinsight.space"
        html_a = """
        <html><head>
          <title>Duplicate Title</title>
          <meta name="description" content="Too short">
        </head><body>
          <h1>Article A</h1>
          <a href="/articles/broken-page.html">Broken</a>
        </body></html>
        """
        html_b = """
        <html><head>
          <title>Duplicate Title</title>
          <meta name="description" content="A thorough and compelling astrological meta description that exceeds fifty characters easily.">
          <meta property="og:image" content="https://astroinsight.space/image/b.webp">
          <script type="application/ld+json">{"@context":"https://schema.org"}</script>
        </head><body>
          <h1>Article B</h1>
          <a href="/articles/a.html">Link to A</a>
        </body></html>
        """
        url_a = f"{base}/articles/a.html"
        url_b = f"{base}/articles/b.html"
        parsed_a = parse_page_audit_signals(url_a, html_a, base, 200)
        parsed_b = parse_page_audit_signals(url_b, html_b, base, 200)

        report = analyze_audited_pages(
            base_url=base,
            sitemap_urls={url_a},  # url_b is missing from sitemap!
            hub_links={f"{base}/pages/articles.html": {url_a}},  # url_b missing from catalog & orphan!
            catalog_articles={url_a},
            inspected_pages={url_a: parsed_a, url_b: parsed_b},
            broken_links_map={f"{base}/articles/broken-page.html": 404},
        )
        issue_types = {r["issue_type"] for r in report["rows"]}
        self.assertIn("Missing in sitemap.xml", issue_types)
        self.assertIn("Missing in articles catalog", issue_types)
        self.assertIn("Orphan / Weak Links", issue_types)
        self.assertIn("Duplicate <title>", issue_types)
        self.assertIn("Missing / Short Description", issue_types)
        self.assertIn("Broken Internal Link", issue_types)
        self.assertIn("Missing JSON-LD Schema", issue_types)
        self.assertIn("Missing og:image", issue_types)
        self.assertGreater(report["critical_count"], 0)
        self.assertLess(report["health_score"], 100)

    def test_competitor_sitemap_spy_and_hub_clusters(self) -> None:
        self.assertEqual(normalize_sitemap_url("cafeastrology.com"), "https://cafeastrology.com/sitemap.xml")

        index_xml = """<?xml version="1.0" encoding="UTF-8"?>
        <sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
          <sitemap><loc>https://labyrinthos.co/post-sitemap.xml</loc></sitemap>
        </sitemapindex>"""
        kind, child_list = parse_sitemap_xml_text(index_xml)
        self.assertEqual(kind, "index")
        self.assertEqual(child_list[0][0], "https://labyrinthos.co/post-sitemap.xml")

        urlset_xml = """<?xml version="1.0" encoding="UTF-8"?>
        <urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
          <url><loc>https://labyrinthos.co/blog/venus-retrograde-in-scorpio-tarot-spread</loc><lastmod>2026-09-20</lastmod></url>
          <url><loc>https://labyrinthos.co/blog/scorpio-compatibility-chart-love</loc><lastmod>2026-08-15</lastmod></url>
          <url><loc>https://labyrinthos.co/about</loc><lastmod>2026-01-01</lastmod></url>
        </urlset>"""
        kind2, entries = parse_sitemap_xml_text(urlset_xml)
        self.assertEqual(kind2, "urlset")
        self.assertEqual(len(entries), 3)

        events = get_upcoming_celestial_events(
            start_dt=datetime(2026, 9, 20, tzinfo=timezone.utc), days_ahead=30
        )
        # Venus Retrograde in Scorpio (2026-10-03) should appear from MAJOR_CELESTIAL_EVENTS
        self.assertTrue(any("Venus Retrograde" in e["title"] for e in events))

        bonus, badge = evaluate_seasonality(
            "venus retrograde in scorpio meaning",
            events,
            lang="en",
            now=datetime(2026, 9, 20, tzinfo=timezone.utc),
        )
        self.assertEqual(bonus, 12)
        self.assertIn("🔥", badge)

        gaps = score_competitor_entries(
            domain="labyrinthos.co",
            raw_entries=entries,
            site_articles=[],
            kanban_items=[],
            upcoming_events=events,
            lang="en",
        )
        self.assertEqual(len(gaps), 2)
        hubs = build_hub_clusters(gaps)
        self.assertTrue(len(hubs) >= 1)
        plan_txt = generate_hub_cluster_brief(hubs[0], brand_name="Astro Insight")
        self.assertIn("HUB & SPOKES", plan_txt)
        self.assertIn("Pillar-Safe Rule", plan_txt)

    def test_v3_rest_api_endpoints_and_desktop_controller_sync(self) -> None:
        class _DummySocket:
            def __init__(self, raw_request: bytes) -> None:
                self._in = io.BytesIO(raw_request)
                self.out = io.BytesIO()

            def makefile(self, mode: str, *args: object, **kwargs: object) -> io.BytesIO:
                return self._in if "r" in mode else self.out

            def sendall(self, data: bytes) -> None:
                self.out.write(data)

            def close(self) -> None:
                pass

        class _DummyServer:
            server_name = "localhost"
            server_port = 8765

        def dispatch(handler_cls: type, method: str, path: str, payload: dict | None = None) -> tuple[int, str]:
            body_str = json.dumps(payload) if payload is not None else ""
            headers = f"{method} {path} HTTP/1.1\r\nHost: localhost\r\n"
            if payload is not None:
                headers += f"Content-Type: application/json\r\nContent-Length: {len(body_str.encode('utf-8'))}\r\n"
            raw_req = f"{headers}\r\n{body_str}"
            sock = _DummySocket(raw_req.encode("utf-8"))
            handler_cls(sock, ("127.0.0.1", 55556), _DummyServer())
            resp_text = sock.out.getvalue().decode("utf-8", errors="replace")
            head, _, body = resp_text.partition("\r\n\r\n")
            return int(head.splitlines()[0].split()[1]), body

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(__file__).resolve().parent.parent
            tmp_dir = Path(tmp)
            ctx = CompassAppContext(root_dir=root, data_dir=tmp_dir)
            ctx.profiles = ProfileManager(tmp_dir / "profiles")
            handler_cls = create_handler(ctx)

            # 1. Language prefs & i18n endpoint
            code, body = dispatch(handler_cls, "POST", "/api/prefs", {"ui_lang": "uk"})
            self.assertEqual(code, 200)
            self.assertEqual(json.loads(body)["ui_lang"], "uk")

            code, body = dispatch(handler_cls, "GET", "/api/i18n?lang=hu")
            self.assertEqual(code, 200)
            self.assertEqual(json.loads(body)["lang"], "hu")

            # 2. Competitor CRUD endpoints
            code, body = dispatch(handler_cls, "GET", "/api/competitors?profile_id=astro-insight")
            self.assertEqual(code, 200)
            self.assertGreaterEqual(len(json.loads(body)["sitemaps"]), 3)

            code, body = dispatch(
                handler_cls, "POST", "/api/competitors", {"profile_id": "astro-insight", "url": "cafeastrology.com"}
            )
            self.assertEqual(code, 200)
            self.assertIn("https://cafeastrology.com/sitemap.xml", json.loads(body)["sitemaps"])

            code, body = dispatch(
                handler_cls,
                "DELETE",
                "/api/competitors?profile_id=astro-insight&url=https://cafeastrology.com/sitemap.xml",
            )
            self.assertEqual(code, 200)
            self.assertTrue(json.loads(body)["deleted"])

            # 3. Hub clusters & CSV export endpoints
            sample_topics = [
                {"topic": "scorpio moon traits", "score": 88, "status_code": "unique", "source": "Google US"},
                {"topic": "scorpio rising red flags", "score": 81, "status_code": "unique", "source": "Pinterest US"},
            ]
            code, body = dispatch(handler_cls, "POST", "/api/hub-clusters", {"records": sample_topics})
            self.assertEqual(code, 200)
            hubs = json.loads(body)["hub_clusters"]
            self.assertEqual(len(hubs), 1)
            self.assertEqual(hubs[0]["cluster_name"], "Scorpio")

            code, body = dispatch(
                handler_cls, "POST", "/api/hub-clusters/brief", {"profile_id": "astro-insight", "cluster": hubs[0]}
            )
            self.assertEqual(code, 200)
            self.assertIn("Scorpio", json.loads(body)["brief_text"])

            code, csv_body = dispatch(handler_cls, "POST", "/api/export/csv", {"kind": "trends", "rows": sample_topics})
            self.assertEqual(code, 200)
            self.assertIn("scorpio moon traits", csv_body)

            # 4. DesktopController shares the exact same SQLite DB & preferences
            ctrl = DesktopController(root_dir=root, data_dir=tmp_dir)
            self.assertEqual(ctrl.lang, "uk")  # Persisted via Web API above!
            ctrl.set_language("en")
            self.assertEqual(ctx.get_ui_lang(), "en")  # Synced back to Web API!

            action1 = ctrl.toggle_kanban_topic(sample_topics[0])
            self.assertEqual(action1, "added")
            self.assertEqual(len(ctx.db.list_kanban("astro-insight")), 1)

            brief_md = ctrl.format_inspector_brief("trends", sample_topics[0], run_live_serp=False)
            self.assertIn("SEO Content Brief", brief_md)
            self.assertIn("JSON-LD", brief_md)
            self.assertTrue(len(ctrl.last_antigravity_prompt) > 40)

            action2 = ctrl.toggle_kanban_topic(sample_topics[0])
            self.assertEqual(action2, "removed")
            self.assertEqual(len(ctx.db.list_kanban("astro-insight")), 0)

    def test_title_fix_detector_and_api_endpoint(self) -> None:
        class _DummySocket:
            def __init__(self, raw_request: bytes) -> None:
                self._in = io.BytesIO(raw_request)
                self.out = io.BytesIO()

            def makefile(self, mode: str, *args: object, **kwargs: object) -> io.BytesIO:
                return self._in if "r" in mode else self.out

            def sendall(self, data: bytes) -> None:
                self.out.write(data)

            def close(self) -> None:
                pass

        class _DummyServer:
            server_name = "localhost"
            server_port = 8765

        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "site"
            (repo / "articles" / "transits").mkdir(parents=True)
            (repo / "articles" / "zodiac").mkdir(parents=True)
            (repo / "articles" / "transits" / "mercury-retrograde-2026.html").write_text(
                "<html><head><title>Mercury Retrograde 2026 Guide | Astro Insight</title></head>"
                "<body><h1>Mercury Retrograde 2026</h1>"
                "<h2>Shadow Period Dates &amp; Survival Checklist</h2></body></html>",
                encoding="utf-8",
            )
            (repo / "articles" / "zodiac" / "sagittarius.html").write_text(
                "<html><head><title>Sagittarius – Freedom &amp; Truth | Astro Insight</title></head>"
                "<body><h1>Sagittarius</h1><h2>Core Personality Traits</h2></body></html>",
                encoding="utf-8",
            )

            scan = scan_repository(str(repo))
            self.assertEqual(scan["page_count"], 2)

            # Missing 1 word ('dates') already present in H2 -> high-confidence Title Fix
            fix = detect_title_fix("mercury retrograde 2026 dates", scan["pages"], brand_name="Astro Insight")
            self.assertIsNotNone(fix)
            assert fix is not None
            self.assertEqual(fix["rel_path"], "articles/transits/mercury-retrograde-2026.html")
            self.assertEqual(fix["missing_title_words"], ["dates"])
            self.assertIn("Dates", fix["suggested_title"])
            self.assertIn("dates", fix["missing_covered_in_headings"])
            self.assertIn("TITLE FIX QUICK WIN", fix["title_fix_prompt"])

            # Already in <title> -> None
            self.assertIsNone(
                detect_title_fix("mercury retrograde 2026 guide", scan["pages"], brand_name="Astro Insight")
            )

            # Distinct spin-off angle (tarot) on core traits page -> None (should be a new page)
            self.assertIsNone(
                detect_title_fix("sagittarius tarot card", scan["pages"], brand_name="Astro Insight")
            )

            # Batch finder filters competitor brand noise automatically
            batch = find_title_fix_opportunities(
                [
                    "mercury retrograde 2026 dates",
                    "mercury retrograde 2026 survival checklist",
                    "cafe astrology mercury retrograde 2026 dates",
                ],
                scan,
                profile=DEFAULT_ASTRO_PROFILE,
            )
            self.assertGreaterEqual(len(batch), 2)
            self.assertTrue(all("cafe astrology" not in b["keyword"] for b in batch))

            # Verify POST /api/title-fixes HTTP endpoint
            root = Path(__file__).resolve().parent.parent
            ctx = CompassAppContext(root_dir=root, data_dir=Path(tmp) / "data")
            ctx.profiles = ProfileManager(Path(tmp) / "profiles")
            prof = dict(DEFAULT_ASTRO_PROFILE)
            prof["repo_path"] = str(repo)
            ctx.profiles.save_profile(prof)
            handler_cls = create_handler(ctx)

            payload = json.dumps(
                {
                    "profile_id": "astro-insight",
                    "keywords": ["mercury retrograde 2026 dates", "sagittarius traits"],
                }
            )
            raw_req = (
                "POST /api/title-fixes HTTP/1.1\r\n"
                "Host: localhost\r\n"
                "Content-Type: application/json\r\n"
                f"Content-Length: {len(payload.encode('utf-8'))}\r\n\r\n"
                f"{payload}"
            )
            sock = _DummySocket(raw_req.encode("utf-8"))
            handler_cls(sock, ("127.0.0.1", 55558), _DummyServer())
            resp_text = sock.out.getvalue().decode("utf-8", errors="replace")
            head, _, body = resp_text.partition("\r\n\r\n")
            self.assertEqual(int(head.splitlines()[0].split()[1]), 200)
            data = json.loads(body)
            self.assertGreaterEqual(data["count"], 2)
            self.assertEqual(data["title_fixes"][0]["action_type"], "title_fix")

    def test_competitor_brand_noise_quarantine(self) -> None:
        patterns = build_competitor_brand_stems(
            competitor_urls=[
                "https://labyrinthos.co/sitemap.xml",
                "https://cafeastrology.com/sitemap.xml",
                "https://astrology.com/sitemap.xml",
            ],
            own_domain="https://astroinsight.space",
            own_brand_name="Astro Insight",
            include_astro_defaults=True,
        )
        # Positive catches
        self.assertTrue(is_competitor_brand_query("cafe astrology birth chart", patterns))
        self.assertTrue(is_competitor_brand_query("co-star compatibility score", patterns))
        self.assertTrue(is_competitor_brand_query("labyrinthos tarot app review", patterns))
        self.assertTrue(is_competitor_brand_query("chani weekly horoscope", patterns))
        self.assertTrue(is_competitor_brand_query("astrology.com daily scorpio", patterns))
        # Negative guards (own brand, partial word boundary, generic niche term)
        self.assertFalse(is_competitor_brand_query("astro insight daily horoscope", patterns))
        self.assertFalse(is_competitor_brand_query("mechanical planetary chart", patterns))
        self.assertFalse(is_competitor_brand_query("astrology birth chart meaning", patterns))

        # Scorer quarantines competitor brand queries out of Top Picks and caps score <= 12
        with tempfile.TemporaryDirectory() as tmp:
            db = CompassDB(Path(tmp) / "brand.db")
            raw_kws = [
                {"keyword": "cafe astrology synastry report", "suggest_score": 95.0, "chrome_relevance": 1200, "best_rank": 1, "hit_count": 3},
                {"keyword": "venus in scorpio synastry meaning", "suggest_score": 80.0, "chrome_relevance": 900, "best_rank": 1, "hit_count": 2},
            ]
            scored = cluster_and_score_keywords(
                raw_keywords=raw_kws,
                profile=DEFAULT_ASTRO_PROFILE,
                repo_scan={"accessible": False, "pages": [], "fingerprints": {}},
                kanban_items=[],
                db=db,
                run_trends=False,
            )
            self.assertEqual(scored["brand_noise_count"], 1)
            by_kw = {c["primary_keyword"]: c for c in scored["clusters"]}
            self.assertTrue(by_kw["cafe astrology synastry report"]["is_brand_noise"])
            self.assertLessEqual(by_kw["cafe astrology synastry report"]["opportunity_score"], 12.0)
            top_pick_kws = [p["primary_keyword"] for p in scored["recommendations"]["top_picks"]]
            self.assertNotIn("cafe astrology synastry report", top_pick_kws)
            self.assertIn("venus in scorpio synastry meaning", top_pick_kws)

        # Competitor sitemap spy tags competitor-brand slugs
        comp_rows = score_competitor_entries(
            domain="labyrinthos.co",
            raw_entries=[
                ("https://labyrinthos.co/blog/labyrinthos-tarot-app-update", "2026-09-01"),
                ("https://labyrinthos.co/blog/sagittarius-moon-love-traits", "2026-09-01"),
            ],
            site_articles=[],
            kanban_items=[],
            upcoming_events=[],
        )
        comp_map = {r["topic"]: r for r in comp_rows}
        self.assertTrue(comp_map["labyrinthos tarot app update"]["is_brand_noise"])
        self.assertFalse(comp_map["sagittarius moon love traits"]["is_brand_noise"])

    def test_serp_weakness_xray_beatable_score(self) -> None:
        soft_results = [
            {"position": 1, "domain": "reddit.com", "title": "Anyone else feel weird during transit? (2022)", "url": "https://reddit.com/r/astrology/1", "snippet": "Discussion from 2022", "tier": "weak_spot_ugc"},
            {"position": 2, "domain": "quora.com", "title": "What happens in love?", "url": "https://quora.com/1", "snippet": "Old answer 2021", "tier": "weak_spot_ugc"},
            {"position": 3, "domain": "youtube.com", "title": "Quick cosmic update", "url": "https://youtube.com/watch?v=1", "snippet": "", "tier": "weak_spot_ugc"},
            {"position": 4, "domain": "indieastro.org", "title": "Zodiac Guide 2023", "url": "https://indieastro.org/1", "snippet": "", "tier": "niche_site"},
            {"position": 5, "domain": "moonnotes.blog", "title": "Venus in Scorpio Rituals", "url": "https://moonnotes.blog/1", "snippet": "", "tier": "niche_site"},
        ]
        soft_xray = compute_serp_xray("venus in scorpio synastry obsession", soft_results)
        self.assertGreaterEqual(soft_xray["beatable_score"], 75)
        self.assertEqual(soft_xray["beatable_label"], "Very Beatable")
        self.assertEqual(soft_xray["ugc_count"], 3)
        self.assertGreaterEqual(soft_xray["weak_title_count"], 4)
        self.assertEqual(soft_xray["stale_year_count"], 3)
        self.assertTrue(soft_results[0]["weak_title"])
        self.assertEqual(soft_results[0]["stale_year"], "2022")

        hard_results = [
            {"position": i + 1, "domain": dom, "title": "Daily Horoscope Today Forecast", "url": f"https://{dom}/horoscope", "snippet": "2026 forecast", "tier": "authority_giant"}
            for i, dom in enumerate([
                "horoscope.com", "astrology.com", "cafeastrology.com",
                "cosmopolitan.com", "allure.com", "forbes.com", "people.com",
            ])
        ]
        hard_xray = compute_serp_xray("daily horoscope today", hard_results)
        self.assertLess(hard_xray["beatable_score"], 35)
        self.assertEqual(hard_xray["beatable_label"], "Competitive")
        self.assertEqual(hard_xray["mega_authority_count"], 7)

        # Backfills serp_xray on legacy cached entries
        with tempfile.TemporaryDirectory() as tmp:
            db = CompassDB(Path(tmp) / "xray.db")
            db.set_cache(
                "serp:v3:0:venus in scorpio synastry obsession",
                "serp",
                {
                    "keyword": "venus in scorpio synastry obsession",
                    "source_status": "live",
                    "openness_level": "high",
                    "openness_label": "High Openness",
                    "weak_spot_count": 3,
                    "niche_count": 2,
                    "giant_count": 0,
                    "results": soft_results,
                },
                ttl_seconds=3600,
            )
            cached = inspect_serp_top10("venus in scorpio synastry obsession", db, fetch_headings=False)
            self.assertIn("serp_xray", cached)
            self.assertGreaterEqual(cached["serp_xray"]["beatable_score"], 75)

    def test_antigravity_prompt_new_page_and_title_fix_handoff(self) -> None:
        serp_stub = {
            "serp_xray": {
                "beatable_score": 84,
                "beatable_label": "Very Beatable",
                "beatable_tier": "very_beatable",
                "analyzed_count": 10,
                "ugc_count": 3,
                "weak_title_count": 6,
                "stale_year_count": 2,
                "mega_authority_count": 1,
                "signals": ["3 UGC/Forum/Social results in Top 10", "6/10 weak titles missing core query terms"],
            },
            "results": [],
        }
        new_brief = generate_content_brief(
            cluster={
                "primary_keyword": "sagittarius tarot card",
                "angle": "tarot",
                "suggested_slug": "articles/tarot/sagittarius-tarot-card.html",
                "pillar_links": [{"rel_path": "articles/zodiac/sagittarius.html", "title": "Sagittarius"}],
                "matched_widgets": [{"name": "The Arcana Spread", "url": "/#tarot", "cta_copy": "Pull a 3-card spread."}],
            },
            profile=DEFAULT_ASTRO_PROFILE,
            serp_data=serp_stub,
            use_llm_cascade=False,
        )
        prompt = new_brief["antigravity_prompt"]
        self.assertIn("TASK: Create a new SEO-optimized article", prompt)
        self.assertIn("articles/tarot/sagittarius-tarot-card.html", prompt)
        self.assertIn("Beatable 84/100", prompt)
        self.assertIn("articles/zodiac/sagittarius.html", prompt)
        self.assertIn("Pillar-Safe Rule", prompt)
        self.assertIn("SERP Weakness X-Ray", new_brief["brief_markdown"])

        tf_brief = generate_content_brief(
            cluster={
                "primary_keyword": "mercury retrograde 2026 dates",
                "angle": "retrograde_transit",
                "action_type": "title_fix",
                "title_fix": {
                    "action_type": "title_fix",
                    "rel_path": "articles/transits/mercury-retrograde-2026.html",
                    "existing_title": "Mercury Retrograde 2026 Guide | Astro Insight",
                    "suggested_title": "Mercury Retrograde 2026 Guide: Dates | Astro Insight",
                    "missing_title_words": ["dates"],
                },
            },
            profile=DEFAULT_ASTRO_PROFILE,
            serp_data=serp_stub,
            use_llm_cascade=False,
            brief_mode="title_fix",
        )
        self.assertEqual(tf_brief["action_type"], "title_fix")
        self.assertIn("Surgical SEO Title Fix", tf_brief["antigravity_prompt"])
        self.assertIn("articles/transits/mercury-retrograde-2026.html", tf_brief["antigravity_prompt"])
        self.assertIn('"dates"', tf_brief["antigravity_prompt"])


if __name__ == "__main__":
    unittest.main()
