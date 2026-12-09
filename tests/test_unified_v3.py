"""Comprehensive unit & integration tests for all unified SEO Compass 3.0 features."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from seo_compass.astro_radar import evaluate_seasonality, get_upcoming_celestial_events
from seo_compass.competitor_gap import (
    normalize_sitemap_url,
    parse_sitemap_xml_text,
    score_competitor_entries,
)
from seo_compass.db import CompassDB
from seo_compass.desktop_app import DesktopController
from seo_compass.hub_clusters import build_hub_clusters, generate_hub_cluster_brief
from seo_compass.i18n import get_translations, normalize_lang, t
from seo_compass.profiles import ProfileManager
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

            action2 = ctrl.toggle_kanban_topic(sample_topics[0])
            self.assertEqual(action2, "removed")
            self.assertEqual(len(ctx.db.list_kanban("astro-insight")), 0)


if __name__ == "__main__":
    unittest.main()
