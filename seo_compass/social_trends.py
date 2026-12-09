"""Multi-Channel Demand Harvester: Pinterest US Typeahead + Reddit Viral Discussions + Cross-Channel Fusion.

Uses `AsyncHttpClient` (`aiohttp` with stdlib fallback) and `CompassDB` multi-tier caching so
Pinterest US visual/ritual trends and Reddit US subreddit spikes merge cleanly with Google Chrome Suggest.
"""

from __future__ import annotations

import asyncio
import json
import re
import urllib.parse
from typing import Any

from .async_http import AsyncHttpClient, run_async
from .db import CompassDB
from .env_loader import get_env_int

DEFAULT_ASTRO_SUBREDDITS: list[str] = [
    "astrology",
    "AskAstrologers",
    "tarot",
    "Advancedastrology",
    "Zodiac",
]

PINTEREST_MODIFIERS: list[str] = [
    "tarot spread",
    "meaning",
    "compatibility chart",
    "ritual",
    "journal prompts",
    "shadow work",
    "aesthetic",
]

ASTRO_GOOGLE_MODIFIERS: list[str] = [
    "synastry",
    "compatibility",
    "transit",
    "in 8th house",
    "in 12th house",
    "red flags",
    "tarot spread",
    "what happens when",
]


def classify_market_intent(text: str) -> str:
    """Rich multi-channel intent label combining Astro Radar & SEO Compass categories."""
    t = text.lower()
    if any(w in t for w in ("compatibility", "synastry", "soulmate", "love", "crush", "ex")):
        return "Synastry / Love"
    if any(w in t for w in ("transit", "retrograde", "eclipse", "full moon", "new moon", "2026", "2027")):
        return "Transits / Forecast"
    if any(w in t for w in ("tarot", "spread", "card", "deck", "major arcana")):
        return "Tarot / Spreads"
    if any(w in t for w in ("ritual", "journal", "aesthetic", "wallpaper", "affirmation")):
        return "Rituals / Pinterest"
    if any(t.startswith(w) or f" {w} " in t for w in ("why", "how", "what", "meaning", "explain")):
        return "Guide / Meaning"
    return "Natal Chart / Aspects"


def estimate_competition_label(query: str, source: str = "Google US") -> str:
    if "Pinterest" in source:
        return "Low (Visual)"
    if source.startswith("r/"):
        return "Low (Forum Trend)"
    wc = len(query.split())
    if wc >= 5:
        return "Low (Long-tail)"
    if wc == 4:
        return "Moderate"
    return "High (Broad)"


async def _fetch_single_pinterest_query_async(
    http: AsyncHttpClient, query: str, seed_lower: str
) -> list[str]:
    suggestions: list[str] = []
    try:
        params = urllib.parse.urlencode(
            {
                "source_url": f"/search/pins/?q={urllib.parse.quote(query)}",
                "data": json.dumps(
                    {
                        "options": {"term": query, "pin_scope": "pins"},
                        "context": {},
                    }
                ),
            }
        )
        url = f"https://www.pinterest.com/resource/AdvancedTypeaheadResource/get/?{params}"
        resp = await http.get(
            url,
            headers={
                "X-Requested-With": "XMLHttpRequest",
                "Accept": "application/json",
                "Referer": "https://www.pinterest.com/",
            },
            timeout=6.0,
        )
        items = resp.json().get("resource_response", {}).get("data", {}).get("items", [])
        for it in items:
            label = str(it.get("label") or it.get("query") or "").strip().lower()
            if label:
                suggestions.append(label)
    except Exception:
        pass

    # Fallback: Google Chrome Suggest scoped with "pinterest"
    if not suggestions:
        try:
            qs = urllib.parse.urlencode(
                {"client": "firefox", "hl": "en", "gl": "US", "q": f"{query} pinterest"}
            )
            resp = await http.get(
                f"https://suggestqueries.google.com/complete/search?{qs}",
                headers={"Accept": "application/json"},
                timeout=5.0,
            )
            payload = resp.json()
            raw_list = payload[1] if isinstance(payload, list) and len(payload) > 1 else []
            for item in raw_list:
                cleaned = re.sub(r"\bpinterest\b", "", str(item).lower()).strip()
                cleaned = re.sub(r"\s+", " ", cleaned)
                if cleaned and cleaned != seed_lower:
                    suggestions.append(cleaned)
        except Exception:
            pass

    return suggestions


async def fetch_pinterest_trends_async(
    seed: str,
    db: CompassDB | None = None,
    modifiers: list[str] | None = None,
) -> dict[str, Any]:
    """Harvest Pinterest US visual/ritual search suggestions with 24h caching."""
    clean_seed = " ".join(seed.strip().lower().split())
    if not clean_seed:
        return {"seed": seed, "source_status": "invalid_seed", "items": []}

    cache_key = f"pinterest:v1:{clean_seed}"
    if db is not None:
        cached = db.get_cache(cache_key)
        if isinstance(cached, dict):
            cached["source_status"] = "cached"
            return cached

    mods = modifiers if modifiers is not None else PINTEREST_MODIFIERS
    queries = [clean_seed] + [f"{clean_seed} {mod}".strip() for mod in mods]
    concurrency = get_env_int("SEO_COMPASS_HTTP_CONCURRENCY", 6)

    async with AsyncHttpClient(concurrency=concurrency, default_timeout=6.0) as http:
        batch_out = await asyncio.gather(
            *(_fetch_single_pinterest_query_async(http, q, clean_seed) for q in queries),
            return_exceptions=True,
        )

    results: list[dict[str, Any]] = []
    seen: set[str] = set()
    succeeded = 0

    for q, outcome in zip(queries, batch_out):
        if isinstance(outcome, BaseException):
            continue
        if outcome:
            succeeded += 1
        for rank, clean in enumerate(outcome):
            if not clean or clean in seen:
                continue
            seen.add(clean)
            base_score = max(28, 86 - rank * 5)
            if any(w in clean for w in ("spread", "chart", "ritual", "aesthetic", "journal", "tattoo")):
                base_score = min(100, base_score + 8)
            results.append(
                {
                    "topic": clean,
                    "keyword": clean,
                    "source": "Pinterest US",
                    "channel": "pinterest",
                    "score": base_score,
                    "suggest_score": float(base_score),
                    "chrome_relevance": 560 + base_score * 5,
                    "best_rank": rank + 1,
                    "hit_count": 1,
                    "sources": ["pinterest"],
                    "intent": classify_market_intent(clean),
                    "competition": "Low (Visual)",
                    "meta": f"Pin Trend #{rank + 1} | Seed: {q}",
                }
            )

    if succeeded == 0 and db is not None:
        stale = db.get_cache(cache_key, allow_stale=True)
        if isinstance(stale, dict):
            stale["source_status"] = "stale_cache"
            return stale

    payload: dict[str, Any] = {
        "seed": clean_seed,
        "source_status": "live" if results else "offline",
        "items": results,
    }
    if results and db is not None:
        db.set_cache(cache_key, "pinterest", payload, ttl_seconds=86400)
    return payload


def fetch_pinterest_trends(
    seed: str, db: CompassDB | None = None, modifiers: list[str] | None = None
) -> dict[str, Any]:
    return run_async(fetch_pinterest_trends_async(seed=seed, db=db, modifiers=modifiers))


def parse_reddit_listing_posts(
    payload: dict[str, Any],
    subreddit: str,
    feed: str,
    seed_tokens: set[str],
) -> list[dict[str, Any]]:
    """Pure parser converting Reddit listing JSON into scored viral topic records."""
    posts = payload.get("data", {}).get("children", []) if isinstance(payload, dict) else []
    parsed: list[dict[str, Any]] = []
    seen: set[str] = set()

    for post in posts:
        pdata = post.get("data", {}) if isinstance(post, dict) else {}
        if pdata.get("stickied"):
            continue
        title = str(pdata.get("title") or "").strip()
        key = title.lower()
        if not title or key in seen:
            continue

        ups = int(pdata.get("ups") or 0)
        comments = int(pdata.get("num_comments") or 0)
        ratio = float(pdata.get("upvote_ratio") or 0.85)
        permalink = str(pdata.get("permalink") or "")

        title_tokens = set(re.findall(r"\w+", key))
        is_relevant = bool(seed_tokens & title_tokens) if seed_tokens else True
        if not is_relevant and (ups + comments * 2) < 45:
            continue

        seen.add(key)
        viral_score = int(min(100, ((ups + comments * 2.5) * ratio) / 3.5))
        if is_relevant:
            viral_score = min(100, viral_score + 15)
        final_score = max(15, viral_score)

        parsed.append(
            {
                "topic": title,
                "keyword": key[:110],
                "source": f"r/{subreddit} ({feed})",
                "channel": "reddit",
                "score": final_score,
                "suggest_score": float(final_score),
                "chrome_relevance": 540 + final_score * 5,
                "best_rank": 1 if final_score >= 80 else (2 if final_score >= 60 else 4),
                "hit_count": 2 if is_relevant else 1,
                "sources": [f"reddit:r/{subreddit}"],
                "intent": classify_market_intent(key),
                "competition": "Low (Forum Trend)" if comments >= 10 else "Medium",
                "meta": f"Upvotes: {ups} | Comments: {comments}",
                "reddit_url": f"https://www.reddit.com{permalink}" if permalink else "",
                "ups": ups,
                "comments": comments,
            }
        )

    return parsed


async def _fetch_single_reddit_feed_async(
    http: AsyncHttpClient, subreddit: str, feed: str, seed_tokens: set[str]
) -> list[dict[str, Any]]:
    url = f"https://www.reddit.com/r/{subreddit}/{feed}.json?limit=35"
    try:
        resp = await http.get(
            url,
            headers={
                "Accept": "application/json",
                "User-Agent": "SEOCompassRadar/3.0 (https://astroinsight.space)",
            },
            timeout=8.0,
        )
        return parse_reddit_listing_posts(resp.json(), subreddit, feed, seed_tokens)
    except Exception:
        return []


async def fetch_reddit_trends_async(
    seed: str,
    db: CompassDB | None = None,
    subreddits: list[str] | None = None,
) -> dict[str, Any]:
    """Harvest hot & rising viral discussions across configured subreddits with 6h caching."""
    clean_seed = " ".join(seed.strip().lower().split())
    subs = [s.strip().lstrip("r/") for s in (subreddits or DEFAULT_ASTRO_SUBREDDITS) if s.strip()]
    if not subs:
        return {"seed": clean_seed, "source_status": "disabled", "items": []}

    cache_key = f"reddit:v1:{','.join(sorted(subs))}:{clean_seed}"
    if db is not None:
        cached = db.get_cache(cache_key)
        if isinstance(cached, dict):
            cached["source_status"] = "cached"
            return cached

    seed_tokens = set(re.findall(r"\w+", clean_seed))
    tasks_spec = [(sub, feed) for sub in subs for feed in ("hot", "rising")]

    async with AsyncHttpClient(concurrency=4, default_timeout=8.0) as http:
        outcomes = await asyncio.gather(
            *(_fetch_single_reddit_feed_async(http, sub, feed, seed_tokens) for sub, feed in tasks_spec),
            return_exceptions=True,
        )

    merged: list[dict[str, Any]] = []
    seen_titles: set[str] = set()
    for out in outcomes:
        if isinstance(out, BaseException):
            continue
        for item in out:
            k = item["topic"].strip().lower()
            if k not in seen_titles:
                seen_titles.add(k)
                merged.append(item)

    if not merged and db is not None:
        stale = db.get_cache(cache_key, allow_stale=True)
        if isinstance(stale, dict):
            stale["source_status"] = "stale_cache"
            return stale

    merged.sort(key=lambda r: r["score"], reverse=True)
    payload: dict[str, Any] = {
        "seed": clean_seed,
        "subreddits": subs,
        "source_status": "live" if merged else "offline",
        "items": merged,
    }
    if merged and db is not None:
        db.set_cache(cache_key, "reddit", payload, ttl_seconds=21600)
    return payload


def fetch_reddit_trends(
    seed: str, db: CompassDB | None = None, subreddits: list[str] | None = None
) -> dict[str, Any]:
    return run_async(fetch_reddit_trends_async(seed=seed, db=db, subreddits=subreddits))


def merge_multi_channel_topics(
    google_keywords: list[dict[str, Any]],
    pinterest_items: list[dict[str, Any]],
    reddit_items: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Fuse Google US + Pinterest US + Reddit US topics with cross-channel convergence boost (+6/source)."""
    by_key: dict[str, dict[str, Any]] = {}

    # 1. Google Chrome Suggest items
    for gk in google_keywords:
        kw = str(gk.get("keyword") or "").strip().lower()
        if not kw:
            continue
        score = int(round(float(gk.get("suggest_score") or 55.0)))
        rank = int(gk.get("best_rank") or 1)
        hits = int(gk.get("hit_count") or 1)
        by_key[kw] = {
            "topic": kw,
            "keyword": kw,
            "source": "Google US",
            "channels": ["google"],
            "score": min(100, score),
            "suggest_score": float(gk.get("suggest_score") or score),
            "chrome_relevance": int(gk.get("chrome_relevance") or 700),
            "best_rank": rank,
            "hit_count": hits,
            "sources": list(gk.get("sources") or ["google"]),
            "intent": classify_market_intent(kw),
            "competition": estimate_competition_label(kw, "Google US"),
            "meta": f"Rank #{rank} | Hits: {hits} | Rel: {gk.get('chrome_relevance', 700)}",
        }

    # 2. Merge Pinterest + Reddit with cross-channel convergence bonus
    for extra in list(pinterest_items) + list(reddit_items):
        topic = str(extra.get("topic") or extra.get("keyword") or "").strip()
        key = topic.lower()
        if not key:
            continue
        src = str(extra.get("source") or "Social")
        ch = str(extra.get("channel") or "social")
        if key in by_key:
            existing = by_key[key]
            if src not in existing["source"]:
                existing["source"] = f"{existing['source']} + {src}"
                existing["score"] = min(100, int(existing["score"]) + 6)
                existing["suggest_score"] = min(100.0, float(existing["suggest_score"]) + 6.0)
                existing["hit_count"] = int(existing.get("hit_count", 1)) + 1
            if ch not in existing["channels"]:
                existing["channels"].append(ch)
            for s in extra.get("sources") or []:
                if s not in existing["sources"]:
                    existing["sources"].append(s)
        else:
            by_key[key] = {
                "topic": topic,
                "keyword": key[:110],
                "source": src,
                "channels": [ch],
                "score": int(extra.get("score") or 50),
                "suggest_score": float(extra.get("suggest_score") or extra.get("score") or 50.0),
                "chrome_relevance": int(extra.get("chrome_relevance") or 650),
                "best_rank": int(extra.get("best_rank") or 3),
                "hit_count": int(extra.get("hit_count") or 1),
                "sources": list(extra.get("sources") or [ch]),
                "intent": str(extra.get("intent") or classify_market_intent(key)),
                "competition": str(extra.get("competition") or estimate_competition_label(key, src)),
                "meta": str(extra.get("meta") or ""),
                "reddit_url": extra.get("reddit_url", ""),
            }

    fused = list(by_key.values())
    fused.sort(key=lambda r: (r["score"], r["hit_count"]), reverse=True)
    return fused
