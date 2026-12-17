"""Competitor Sitemap Spy & Content Gap Engine (`asyncio` + `AsyncHttpClient`).

Recursively parses competitor `sitemapindex` and `urlset` XML sitemaps, scores freshness & seasonality,
and cross-checks every competitor article against your live site, local repo, and Kanban queue to uncover
high-value Content Gaps.
"""

from __future__ import annotations

import re
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime
from typing import Any

from .astro_radar import evaluate_seasonality, get_upcoming_celestial_events
from .async_http import AsyncHttpClient, run_async
from .db import CompassDB
from .repo_scanner import build_competitor_brand_stems, detect_competitor_brand_noise
from .site_monitor import check_topic_similarity
from .social_trends import classify_market_intent

DEFAULT_ASTRO_COMPETITORS: list[str] = [
    "https://labyrinthos.co/sitemap.xml",
    "https://foreverconscious.com/sitemap.xml",
    "https://astrostyle.com/sitemap_index.xml",
]

SKIP_SLUGS = {
    "about", "contact", "privacy-policy", "terms", "disclaimer", "shop",
    "cart", "checkout", "my-account", "category", "tag", "author", "page",
    "sitemap", "home", "blog", "articles", "courses", "readings",
}


def normalize_sitemap_url(raw_url: str) -> str:
    clean = raw_url.strip()
    if not clean:
        return ""
    if not clean.startswith(("http://", "https://")):
        clean = "https://" + clean
    if not clean.endswith(".xml"):
        clean = clean.rstrip("/") + "/sitemap.xml"
    return clean


def parse_sitemap_xml_text(xml_text: str) -> tuple[str, list[tuple[str, str]]]:
    """Pure XML parser returning `('index', [(child_sitemap_url, ''), ...])` or `('urlset', [(loc, lastmod), ...])`."""
    if not xml_text or "<" not in xml_text:
        return "empty", []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return "invalid", []

    tag_name = root.tag.lower()
    if tag_name.endswith("sitemapindex"):
        preferred: list[tuple[str, str]] = []
        fallback: list[tuple[str, str]] = []
        for sm in root.iter():
            if sm.tag.endswith("loc") and sm.text:
                loc = sm.text.strip()
                if any(k in loc.lower() for k in ("post", "article", "blog", "guide", "page")):
                    preferred.append((loc, ""))
                else:
                    fallback.append((loc, ""))
        return "index", (preferred or fallback)

    entries: list[tuple[str, str]] = []
    for url_node in root.iter():
        if url_node.tag.endswith("url"):
            loc_val = ""
            mod_val = ""
            for child in url_node:
                if child.tag.endswith("loc") and child.text:
                    loc_val = child.text.strip()
                elif child.tag.endswith("lastmod") and child.text:
                    mod_val = child.text.strip()[:10]
            if loc_val:
                entries.append((loc_val, mod_val))
    return "urlset", entries


async def _fetch_sitemap_entries_async(
    http: AsyncHttpClient, xml_url: str, depth: int = 0
) -> list[tuple[str, str]]:
    if depth > 2:
        return []
    try:
        resp = await http.get(
            xml_url,
            headers={"User-Agent": "Mozilla/5.0 (compatible; SEOCompassResearchBot/3.0; +https://astroinsight.space)"},
            timeout=12.0,
            max_bytes=1_500_000,
        )
    except Exception:
        return []

    kind, items = parse_sitemap_xml_text(resp.text)
    if kind == "index":
        collected: list[tuple[str, str]] = []
        for child_url, _ in items[:3]:
            collected.extend(await _fetch_sitemap_entries_async(http, child_url, depth + 1))
        return collected
    if kind == "urlset":
        return items
    return []


def score_competitor_entries(
    domain: str,
    raw_entries: list[tuple[str, str]],
    site_articles: list[dict[str, Any]],
    kanban_items: list[dict[str, Any]],
    upcoming_events: list[dict[str, Any]],
    lang: str = "en",
    keyword_filter: str = "",
    seen_topics: set[str] | None = None,
    max_per_site: int = 120,
    brand_patterns: dict[str, tuple[str, ...]] | None = None,
) -> list[dict[str, Any]]:
    """Convert raw competitor `(url, lastmod)` tuples into scored, duplicate-checked Content Gap rows."""
    kw = keyword_filter.strip().lower()
    seen = seen_topics if seen_topics is not None else set()
    sorted_entries = sorted(raw_entries, key=lambda x: x[1] or "0000-00-00", reverse=True)
    active_brands = (
        brand_patterns
        if brand_patterns is not None
        else build_competitor_brand_stems(competitor_urls=[domain], include_astro_defaults=True)
    )

    results: list[dict[str, Any]] = []
    valid_count = 0

    for page_url, lastmod in sorted_entries:
        if valid_count >= max_per_site:
            break
        parsed = urllib.parse.urlparse(page_url)
        path_parts = [p for p in parsed.path.split("/") if p]
        if not path_parts:
            continue
        slug = path_parts[-1].replace(".html", "").replace(".php", "")
        if slug.lower() in SKIP_SLUGS or len(slug) < 6 or "-" not in slug:
            continue
        if any(seg in parsed.path.lower() for seg in ("/tag/", "/category/", "/author/", "/product/")):
            continue

        topic_title = re.sub(r"\s+", " ", slug.replace("-", " ")).strip().lower()
        if kw and kw not in topic_title:
            continue
        if topic_title in seen:
            continue
        seen.add(topic_title)
        valid_count += 1

        check = check_topic_similarity(topic_title, site_articles, kanban_items=kanban_items, lang=lang)
        season_bonus, trend_tag = evaluate_seasonality(topic_title, upcoming_events, lang=lang)
        brand_check = detect_competitor_brand_noise(topic_title, active_brands)
        is_brand_noise = bool(brand_check["is_brand_noise"])
        matched_brand = str(brand_check["matched_brand"])

        base_score = 72
        if lastmod and lastmod >= "2026-01-01":
            base_score += 12
        elif lastmod and lastmod >= "2025-06-01":
            base_score += 6
        if len(topic_title.split()) >= 4:
            base_score += 5
        final_score = min(100, base_score + season_bonus)
        if is_brand_noise:
            final_score = min(final_score, 15)

        results.append(
            {
                "topic": topic_title,
                "keyword": topic_title,
                "source": f"Competitor: {domain}",
                "channel": "competitor",
                "score": final_score,
                "intent": classify_market_intent(topic_title),
                "competition": "Competitor Verified",
                "lastmod": lastmod or "unknown",
                "meta": f"Updated: {lastmod or 'unknown'} | URL: {page_url}",
                "competitor_url": page_url,
                "trend_tag": trend_tag,
                "status_code": check["status_code"],
                "site_status": check["status_label"],
                "similarity": check["similarity"],
                "matched_article": check["matched_title"],
                "matched_url": check["matched_url"],
                "is_brand_noise": is_brand_noise,
                "matched_brand": matched_brand,
            }
        )

    return results


async def scan_competitor_gaps_async(
    profile: dict[str, Any],
    sitemaps: list[str],
    site_articles: list[dict[str, Any]],
    kanban_items: list[dict[str, Any]],
    db: CompassDB | None = None,
    lang: str = "en",
    keyword_filter: str = "",
    upcoming_events: list[dict[str, Any]] | None = None,
    progress_cb: Any = None,
) -> dict[str, Any]:
    """Scan all configured competitor XML sitemaps and return deduplicated Content Gaps."""
    clean_sitemaps = [normalize_sitemap_url(u) for u in sitemaps if normalize_sitemap_url(u)]
    events = upcoming_events if upcoming_events is not None else get_upcoming_celestial_events(days_ahead=60)
    brand_patterns = build_competitor_brand_stems(
        competitor_urls=clean_sitemaps,
        own_domain=str(profile.get("domain") or ""),
        own_brand_name=str(profile.get("name") or ""),
        include_astro_defaults=bool((profile.get("toggles") or {}).get("astro_radar_enabled", True)),
    )
    results: list[dict[str, Any]] = []
    seen_topics: set[str] = set()
    total_sites = len(clean_sitemaps)

    async with AsyncHttpClient(concurrency=4, default_timeout=12.0) as http:
        for idx, sm_url in enumerate(clean_sitemaps):
            domain = urllib.parse.urlparse(sm_url).netloc.replace("www.", "")
            if progress_cb:
                progress_cb(
                    f"Sitemap [{idx + 1}/{total_sites}]: {domain}...",
                    (idx + 0.3) / max(1, total_sites),
                )
            raw_entries = await _fetch_sitemap_entries_async(http, sm_url)
            scored_rows = score_competitor_entries(
                domain=domain,
                raw_entries=raw_entries,
                site_articles=site_articles,
                kanban_items=kanban_items,
                upcoming_events=events,
                lang=lang,
                keyword_filter=keyword_filter,
                seen_topics=seen_topics,
                brand_patterns=brand_patterns,
            )
            results.extend(scored_rows)

    results.sort(
        key=lambda x: (not x.get("is_brand_noise", False), x["status_code"] == "unique", x["score"]),
        reverse=True,
    )
    brand_noise_count = sum(1 for r in results if r.get("is_brand_noise"))
    unique_gaps = sum(1 for r in results if r["status_code"] == "unique" and not r.get("is_brand_noise"))

    payload: dict[str, Any] = {
        "profile_id": str(profile.get("id") or "astro-insight"),
        "scanned_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "sitemaps_scanned": len(clean_sitemaps),
        "keyword_filter": keyword_filter,
        "total_topics": len(results),
        "unique_gap_count": unique_gaps,
        "brand_noise_count": brand_noise_count,
        "items": results,
    }
    if db is not None:
        db.set_cache(f"competitor_gaps:v1:{payload['profile_id']}", "competitors", payload, ttl_seconds=86400)
    if progress_cb:
        progress_cb(f"Done ({len(results)} competitor topics, {unique_gaps} gaps).", 1.0)
    return payload


def scan_competitor_gaps(
    profile: dict[str, Any],
    sitemaps: list[str],
    site_articles: list[dict[str, Any]],
    kanban_items: list[dict[str, Any]],
    db: CompassDB | None = None,
    lang: str = "en",
    keyword_filter: str = "",
    upcoming_events: list[dict[str, Any]] | None = None,
    progress_cb: Any = None,
) -> dict[str, Any]:
    return run_async(
        scan_competitor_gaps_async(
            profile=profile,
            sitemaps=sitemaps,
            site_articles=site_articles,
            kanban_items=kanban_items,
            db=db,
            lang=lang,
            keyword_filter=keyword_filter,
            upcoming_events=upcoming_events,
            progress_cb=progress_cb,
        )
    )
