"""Unit tests for async SERP parser, article corpus extractor, and stale-while-error caching."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from seo_compass.db import CompassDB
from seo_compass.serp_peek import (
    DEFAULT_SERP_RESULT_COUNT,
    _ArticleCorpusExtractor,
    _DDGLiteParser,
    _is_blocked_serp_url,
    fetch_serp_urls,
    inspect_serp_top10,
)


class TestSerpPeek(unittest.TestCase):
    def test_ddg_parser_and_article_corpus_extractor(self) -> None:
        sample_serp_html = """
        <html><body>
          <a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fwww.reddit.com%2Fr%2Ftarot%2F1">Sagittarius Tarot Thread</a>
          <a class="result__snippet">Temperance card represents Sagittarius fire alchemy.</a>
          <a class="result__a" href="https://indietarot.org/sagittarius">Sagittarius &amp; Temperance Guide</a>
          <div class="result__snippet">Explore 8 of Wands, 9 of Wands, and Wheel of Fortune.</div>
        </body></html>
        """
        parser = _DDGLiteParser()
        parser.feed(sample_serp_html)
        self.assertEqual(len(parser.results), 2)
        self.assertEqual(parser.results[0]["url"], "https://www.reddit.com/r/tarot/1")

        article_html = """
        <html><body>
          <nav><h2>Ignore Nav Heading</h2></nav>
          <article>
            <h2>Temperance Upright &amp; Reversed</h2>
            <p>In esoteric astrology, <strong>Major Arcana XIV</strong> bridges fire and water through moderation.</p>
            <h3>Minor Arcana Wands Decans</h3>
          </article>
        </body></html>
        """
        extractor = _ArticleCorpusExtractor()
        extractor.feed(article_html)
        self.assertIn("Temperance Upright & Reversed", extractor.h2s)
        self.assertNotIn("Ignore Nav Heading", extractor.h2s)
        self.assertIn("Major Arcana XIV", extractor.bold_terms)

    def test_serp_aggressive_cache_hit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = CompassDB(Path(tmp) / "serp.db")
            cached_payload = {
                "keyword": "sagittarius tarot card",
                "source_status": "live",
                "openness_level": "high",
                "openness_label": "High Openness (2 UGC/Forum, 6 Indie sites)",
                "weak_spot_count": 2,
                "niche_count": 6,
                "giant_count": 2,
                "results": [{"position": 1, "domain": "reddit.com", "title": "Thread", "url": "https://reddit.com/1", "snippet": "", "tier": "weak_spot_ugc", "headings": []}],
            }
            db.set_cache("serp:v3:1:sagittarius tarot card", "serp", cached_payload, ttl_seconds=3600)
            res = inspect_serp_top10("sagittarius tarot card", db, fetch_headings=True)
            self.assertEqual(res["source_status"], "cached")
            self.assertEqual(res["openness_level"], "high")

    def test_top20_default_and_blocked_domains(self) -> None:
        self.assertEqual(DEFAULT_SERP_RESULT_COUNT, 20)
        self.assertTrue(_is_blocked_serp_url("https://en.wikipedia.org/wiki/Sagittarius"))
        self.assertTrue(_is_blocked_serp_url("https://astro.harvard.edu/constellations"))
        self.assertTrue(_is_blocked_serp_url("https://www.researchgate.net/publication/123"))
        self.assertFalse(_is_blocked_serp_url("https://indietarot.org/sagittarius-guide"))

        with tempfile.TemporaryDirectory() as tmp:
            db = CompassDB(Path(tmp) / "serp20.db")
            urls = [f"https://example{i}.com/tarot-{i}" for i in range(1, 22)]
            urls.insert(0, "https://en.wikipedia.org/wiki/Tarot")
            urls.insert(2, "https://mit.edu/tarot-study")
            urls.insert(4, "https://www.researchgate.net/publication/999")
            cached_payload = {
                "keyword": "tarot consensus",
                "source_status": "live",
                "openness_level": "high",
                "openness_label": "High Openness",
                "weak_spot_count": 0,
                "niche_count": len(urls),
                "giant_count": 0,
                "results": [
                    {
                        "position": idx + 1,
                        "domain": "example.com",
                        "title": f"Article {idx + 1}",
                        "url": url,
                        "snippet": "",
                        "tier": "niche_site",
                        "headings": [],
                    }
                    for idx, url in enumerate(urls)
                ],
            }
            db.set_cache("serp:v3:0:tarot consensus", "serp", cached_payload, ttl_seconds=3600)
            filtered = fetch_serp_urls("tarot consensus", db=db)
            self.assertEqual(len(filtered), 20)
            self.assertTrue(all("wikipedia.org" not in u and ".edu" not in u and "researchgate.net" not in u for u in filtered))
