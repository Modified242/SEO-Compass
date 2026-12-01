"""Unit tests for In-Article Topic Keyword Discovery, Anti-Echo Filter, and Brief Picker sync."""

from __future__ import annotations

import unittest

from seo_compass.article_keywords import (
    _is_echo_or_noise,
    build_in_article_recommendations,
    extract_serp_in_topic_concepts,
    get_domain_and_repo_concepts,
)
from seo_compass.brief_generator import generate_content_brief
from seo_compass.profiles import DEFAULT_ASTRO_PROFILE


class TestArticleKeywords(unittest.TestCase):
    def test_anti_echo_and_in_article_discovery(self) -> None:
        pk = "sagittarius tarot card"
        pk_stems = {"sagittarius", "tarot", "card"}

        self.assertTrue(_is_echo_or_noise("sagittarius tarot card meaning", pk, pk_stems))
        self.assertTrue(_is_echo_or_noise("free sagittarius tarot card", pk, pk_stems))
        self.assertTrue(_is_echo_or_noise("sagittarius tarot card tattoo", pk, pk_stems))
        self.assertFalse(_is_echo_or_noise("temperance tarot card", pk, pk_stems))
        self.assertFalse(_is_echo_or_noise("8 of wands", pk, pk_stems))

        mock_serp = {
            "results": [
                {
                    "title": "Complete Technical SEO Checklist",
                    "snippet": "Improve crawl budget and core web vitals across your site.",
                    "headings": ["Core Web Vitals Optimization", "XML Sitemap & Robots.txt"],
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

        domain_concepts = get_domain_and_repo_concepts(pk, "tarot", ["sagittarius"], {"pages": []})
        suggest_rows = [
            {"keyword": "temperance tarot card", "chrome_relevance": 1150, "suggest_score": 91.0, "best_rank": 1, "hit_count": 2},
            {"keyword": "sagittarius tarot card tattoo", "chrome_relevance": 1200, "suggest_score": 95.0, "best_rank": 1, "hit_count": 1},
        ]
        ak = build_in_article_recommendations(pk, domain_concepts, suggest_rows)
        all_recommended = [k["keyword"] for grp in ak["groups"].values() for k in grp]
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
        brief1 = generate_content_brief(sample_cluster, DEFAULT_ASTRO_PROFILE, article_keywords=ak, use_llm_cascade=False)
        self.assertIn("temperance tarot card", brief1["antigravity_prompt"])

        for grp in ak["groups"].values():
            for item in grp:
                if item["keyword"] == "temperance tarot card":
                    item["selected"] = False
        brief2 = generate_content_brief(sample_cluster, DEFAULT_ASTRO_PROFILE, article_keywords=ak, use_llm_cascade=False)
        self.assertNotIn("temperance tarot card", brief2["antigravity_prompt"])
