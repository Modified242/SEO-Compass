"""Async Google Autocomplete Engine (`asyncio` + `aiohttp`) & AI Oracle Q&A Miner."""

from __future__ import annotations

import asyncio
import json
import re
import urllib.parse
from datetime import datetime
from typing import Any

from .async_http import AsyncHttpClient, run_async
from .db import CompassDB
from .env_loader import get_env_int

DIRECT_SOURCE_KINDS = {"direct", "direct_space", "core_direct"}


def build_expansion_queries(
    seed: str, deep_mode: bool = False, astro_mode: bool = False
) -> list[tuple[str, str]]:
    """Generate smart question, intent, seasonal, astro, and alphabet modifier prompts around a seed."""
    clean = " ".join(seed.strip().lower().split())
    year = datetime.now().year
    next_year = year + 1

    prompts: list[tuple[str, str]] = [
        (clean, "direct"),
        (f"{clean} ", "direct_space"),
        (f"how to {clean}", "question"),
        (f"what is {clean}", "question"),
        (f"what does {clean}", "question"),
        (f"why is {clean}", "question"),
        (f"why do {clean}", "question"),
        (f"what happens when {clean}", "question"),
        (f"when is {clean}", "question"),
        (f"should i {clean}", "question"),
        (f"{clean} meaning", "intent"),
        (f"{clean} vs ", "comparison"),
        (f"{clean} for ", "audience"),
        (f"{clean} chart", "tool_intent"),
        (f"{clean} guide", "guide"),
        (f"{clean} {year}", "seasonal"),
        (f"{clean} {next_year}", "seasonal"),
    ]

    if astro_mode:
        prompts += [
            (f"{clean} compatibility", "astro_intent"),
            (f"{clean} synastry", "astro_intent"),
            (f"{clean} transit", "astro_intent"),
            (f"{clean} in 8th house", "astro_intent"),
            (f"{clean} in 12th house", "astro_intent"),
            (f"{clean} red flags", "astro_intent"),
            (f"{clean} tarot spread", "astro_intent"),
        ]

    letters = "abcdefghijklmnopqrstuvwxyz" if deep_mode else "abcdefghilmprstw"
    for ch in letters:
        prompts.append((f"{clean} {ch}", "alpha"))

    return prompts


def _clean_keyword(raw: str) -> str:
    no_tags = re.sub(r"<[^>]+>", "", raw).strip().lower()
    norm = " ".join(no_tags.split())
    if len(norm) < 3 or len(norm) > 115:
        return ""
    if norm.startswith(("http://", "https://", "www.")) or "site:" in norm:
        return ""
        
    # --- PHASE 3: ASTROLOGY TIME-TRAVEL FILTER ---
    # Automatically upgrade outdated historical years to current/next year
    import datetime
    current_year = datetime.datetime.now().year
    
    # Check for any year from 2010 to last year
    for past_year in range(2010, current_year):
        if str(past_year) in norm:
            # Replace the old year with the current year
            norm = norm.replace(str(past_year), str(current_year))
            
    return norm


async def _fetch_single_chrome_suggest_async(
    http: AsyncHttpClient,
    query: str,
    lang: str,
    country: str,
) -> list[dict[str, Any]]:
    params = urllib.parse.urlencode(
        {
            "client": "chrome",
            "hl": lang or "en",
            "gl": country or "us",
            "q": query,
        }
    )
    url = f"https://suggestqueries.google.com/complete/search?{params}"
    resp = await http.get(url, headers={"Accept": "application/json"}, timeout=4.5)
    payload = json.loads(resp.text)
    suggestions: list[str] = payload[1] if len(payload) > 1 and isinstance(payload[1], list) else []
    meta: dict[str, Any] = payload[4] if len(payload) > 4 and isinstance(payload[4], dict) else {}
    relevances: list[int] = meta.get("google:suggestrelevance") or []
    types: list[str] = meta.get("google:suggesttype") or []

    out: list[dict[str, Any]] = []
    for idx, sug in enumerate(suggestions):
        kw = _clean_keyword(str(sug))
        if not kw:
            continue
        rel = (
            int(relevances[idx])
            if idx < len(relevances) and isinstance(relevances[idx], (int, float))
            else max(450, 950 - idx * 60)
        )
        sug_type = str(types[idx]) if idx < len(types) else "QUERY"
        if sug_type != "NAVIGATION":
            out.append(
                {
                    "keyword": kw,
                    "chrome_relevance": rel,
                    "rank_position": idx + 1,
                }
            )
    return out


async def _run_prompt_batch_async(
    prompts: list[tuple[str, str]],
    lang: str,
    country: str,
) -> tuple[dict[str, dict[str, Any]], int, int]:
    """Execute Autocomplete queries concurrently via `asyncio.gather` + `AsyncHttpClient`."""
    concurrency = get_env_int("SEO_COMPASS_HTTP_CONCURRENCY", 8)
    aggregated: dict[str, dict[str, Any]] = {}
    errors = 0
    succeeded = 0

    async with AsyncHttpClient(concurrency=concurrency, default_timeout=4.5) as http:
        tasks = [
            _fetch_single_chrome_suggest_async(http, q, lang, country)
            for q, _ in prompts
        ]
        results_list = await asyncio.gather(*tasks, return_exceptions=True)

    for (_, source_kind), outcome in zip(prompts, results_list):
        if isinstance(outcome, BaseException):
            errors += 1
            continue
        succeeded += 1
        for r in outcome:
            kw = r["keyword"]
            rel = int(r["chrome_relevance"])
            adjusted_rel = rel if source_kind in DIRECT_SOURCE_KINDS else int(rel * 0.88)
            existing = aggregated.get(kw)
            if not existing:
                aggregated[kw] = {
                    "keyword": kw,
                    "chrome_relevance": adjusted_rel,
                    "hit_count": 1,
                    "best_rank": int(r["rank_position"]),
                    "sources": [source_kind],
                }
            else:
                existing["chrome_relevance"] = max(existing["chrome_relevance"], adjusted_rel)
                existing["hit_count"] += 1
                existing["best_rank"] = min(existing["best_rank"], int(r["rank_position"]))
                if source_kind not in existing["sources"]:
                    existing["sources"].append(source_kind)

    return aggregated, succeeded, errors


def _run_prompt_batch(
    prompts: list[tuple[str, str]], lang: str, country: str
) -> tuple[dict[str, dict[str, Any]], int, int]:
    """Synchronous bridge over `_run_prompt_batch_async`."""
    return run_async(_run_prompt_batch_async(prompts, lang, country))


def _finalize_suggest_scores(aggregated: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    results = list(aggregated.values())
    for item in results:
        base_norm = min(92.0, max(12.0, (item["chrome_relevance"] - 420) / 8.8))
        hit_bonus = min(14.0, (item["hit_count"] - 1) * 3.5)
        item["suggest_score"] = round(min(100.0, base_norm + hit_bonus), 1)
    results.sort(key=lambda x: (x["suggest_score"], x["chrome_relevance"], x["hit_count"]), reverse=True)
    return results


async def harvest_autocomplete_async(
    seed: str,
    db: CompassDB,
    lang: str = "en",
    country: str = "us",
    deep_mode: bool = False,
    astro_mode: bool = False,
) -> dict[str, Any]:
    """Non-blocking async keyword harvester with Chrome relevance weights."""
    clean_seed = _clean_keyword(seed)
    if not clean_seed:
        return {"seed": seed, "source_status": "invalid_seed", "keywords": []}

    cache_key = (
        f"autocomplete:v2:{lang}:{country}:{int(deep_mode)}:{clean_seed}"
        if not astro_mode
        else f"autocomplete:v3:{lang}:{country}:{int(deep_mode)}:astro:{clean_seed}"
    )
    cached = db.get_cache(cache_key)
    if isinstance(cached, dict):
        cached["source_status"] = "cached"
        return cached

    prompts = build_expansion_queries(clean_seed, deep_mode=deep_mode, astro_mode=astro_mode)
    aggregated, succeeded, errors = await _run_prompt_batch_async(prompts, lang, country)

    if succeeded == 0:
        stale = db.get_cache(cache_key, allow_stale=True)
        if isinstance(stale, dict):
            stale["source_status"] = "stale_cache"
            return stale

    if clean_seed not in aggregated:
        aggregated[clean_seed] = {
            "keyword": clean_seed,
            "chrome_relevance": 750,
            "hit_count": 1,
            "best_rank": 1,
            "sources": ["seed"],
        }

    results = _finalize_suggest_scores(aggregated)
    status = "live" if succeeded > 0 else "offline"
    payload: dict[str, Any] = {
        "seed": clean_seed,
        "source_status": status,
        "prompts_succeeded": succeeded,
        "prompts_failed": errors,
        "keywords": results[:180],
    }
    if succeeded > 0:
        db.set_cache(cache_key, "autocomplete", payload, ttl_seconds=86400)
    return payload


def harvest_autocomplete(
    seed: str,
    db: CompassDB,
    lang: str = "en",
    country: str = "us",
    deep_mode: bool = False,
) -> dict[str, Any]:
    return run_async(
        harvest_autocomplete_async(seed=seed, db=db, lang=lang, country=country, deep_mode=deep_mode)
    )


def build_article_prompts(
    primary: str, core: str | None, deep_mode: bool = False
) -> list[tuple[str, str]]:
    p = " ".join(primary.strip().lower().split())
    prompts = build_expansion_queries(p, deep_mode=deep_mode)
    prompts += [
        (f"is {p}", "question"),
        (f"can {p}", "question"),
        (f"does {p}", "question"),
        (f"which {p}", "question"),
        (f"{p} and ", "related"),
        (f"{p} in ", "related"),
        (f"{p} with ", "related"),
        (f"{p} examples", "related"),
        (f"{p} tips", "related"),
        (f"{p} explained", "related"),
    ]
    if core and core != p:
        c = " ".join(core.strip().lower().split())
        prompts += [
            (c, "core_direct"),
            (f"{c} ", "core_direct"),
            (f"how {c}", "question"),
            (f"what {c}", "question"),
            (f"why {c}", "question"),
            (f"{c} meaning", "intent"),
            (f"{c} vs ", "comparison"),
            (f"{c} for ", "audience"),
        ]

    seen: set[str] = set()
    unique: list[tuple[str, str]] = []
    for q, kind in prompts:
        if q not in seen:
            seen.add(q)
            unique.append((q, kind))
    return unique


async def harvest_article_keywords_async(
    primary: str,
    core: str | None,
    db: CompassDB,
    lang: str = "en",
    country: str = "us",
    deep_mode: bool = False,
) -> dict[str, Any]:
    clean_primary = _clean_keyword(primary)
    if not clean_primary:
        return {"primary": primary, "source_status": "invalid_seed", "prompt_count": 0, "keywords": []}

    cache_key = f"article_ac:v2:{lang}:{country}:{int(deep_mode)}:{clean_primary}|{core or ''}"
    cached = db.get_cache(cache_key)
    if isinstance(cached, dict):
        cached["source_status"] = "cached"
        return cached

    prompts = build_article_prompts(clean_primary, core, deep_mode=deep_mode)
    aggregated, succeeded, errors = await _run_prompt_batch_async(prompts, lang, country)
    results = _finalize_suggest_scores(aggregated)

    payload: dict[str, Any] = {
        "primary": clean_primary,
        "core_seed": core,
        "source_status": "live" if succeeded > 0 else "offline",
        "prompt_count": len(prompts),
        "prompts_succeeded": succeeded,
        "prompts_failed": errors,
        "keywords": results[:250],
    }
    if succeeded > 0:
        db.set_cache(cache_key, "autocomplete", payload, ttl_seconds=86400)
    return payload


def harvest_article_keywords(
    primary: str,
    core: str | None,
    db: CompassDB,
    lang: str = "en",
    country: str = "us",
    deep_mode: bool = False,
) -> dict[str, Any]:
    return run_async(
        harvest_article_keywords_async(
            primary=primary, core=core, db=db, lang=lang, country=country, deep_mode=deep_mode
        )
    )


# ---------------- Domain Feature: Oracle Conversational Q&A Mining ----------------

def build_oracle_question_prompts(topic: str) -> list[tuple[str, str]]:
    """Build mystical, conversational first-person prompts for AI Oracle training data."""
    t = " ".join(topic.strip().lower().split()) or "tarot"
    return [
        (f"what does {t} mean in love", "oracle_love"),
        (f"what does {t} mean for career", "oracle_career"),
        (f"what does it mean when you pull {t}", "oracle_tarot"),
        (f"why do i keep seeing {t}", "oracle_synchronicity"),
        (f"is {t} a yes or no", "oracle_divination"),
        (f"spiritual meaning of {t}", "oracle_spiritual"),
        (f"how to manifest with {t}", "oracle_ritual"),
        (f"shadow side of {t}", "oracle_shadow"),
        (f"numerology meaning of {t}", "oracle_numerology"),
        (f"what is {t} trying to tell me", "oracle_message"),
    ]


def classify_oracle_category(query: str) -> str:
    low = query.lower()
    if any(w in low for w in ("tarot", "card", "pull", "upright", "reversed", "wands", "cups", "swords", "pentacles", "yes or no")):
        return "Tarot Divination"
    if any(w in low for w in ("number", "numerology", "111", "222", "333", "444", "555", "777", "888", "999", "life path", "seeing")):
        return "Numerology & Synchronicity"
    if any(w in low for w in ("love", "soulmate", "twin flame", "partner", "ex", "relationship", "crush", "marry")):
        return "Love & Synastry Oracle"
    if any(w in low for w in ("moon", "retrograde", "transit", "manifest", "season", "ritual")):
        return "Lunar & Transit Guidance"
    return "Mystical Self-Reflection"


async def harvest_oracle_questions_async(
    topic: str,
    db: CompassDB,
    lang: str = "en",
    country: str = "us",
) -> dict[str, Any]:
    """Extract real user mystical/conversational queries and compile an AI Oracle System Prompt block."""
    clean_topic = _clean_keyword(topic) or "tarot"
    cache_key = f"oracle_qa:v1:{lang}:{country}:{clean_topic}"
    cached = db.get_cache(cache_key)
    if isinstance(cached, dict):
        cached["source_status"] = "cached"
        return cached

    prompts = build_oracle_question_prompts(clean_topic)
    aggregated, succeeded, _ = await _run_prompt_batch_async(prompts, lang, country)
    scored = _finalize_suggest_scores(aggregated)

    conversational_queries: list[dict[str, Any]] = []
    for row in scored:
        kw = row["keyword"]
        if len(kw.split()) < 4:
            continue
        cat = classify_oracle_category(kw)
        conversational_queries.append(
            {
                "question": kw.rstrip("?") + "?",
                "raw_query": kw,
                "category": cat,
                "chrome_relevance": row["chrome_relevance"],
                "suggest_score": row["suggest_score"],
                "best_rank": row["best_rank"],
            }
        )

    top_qs = conversational_queries[:24]
    oracle_system_prompt = format_oracle_system_prompt_pack(clean_topic, top_qs)

    payload: dict[str, Any] = {
        "topic": clean_topic,
        "source_status": "live" if succeeded > 0 else "offline",
        "query_count": len(top_qs),
        "questions": top_qs,
        "oracle_system_prompt_snippet": oracle_system_prompt,
    }
    if succeeded > 0:
        db.set_cache(cache_key, "oracle", payload, ttl_seconds=86400)
    return payload


def harvest_oracle_questions(
    topic: str,
    db: CompassDB,
    lang: str = "en",
    country: str = "us",
) -> dict[str, Any]:
    return run_async(harvest_oracle_questions_async(topic=topic, db=db, lang=lang, country=country))


def format_oracle_system_prompt_pack(topic: str, questions: list[dict[str, Any]]) -> str:
    """Compile mined conversational queries into a ready-to-inject AI Oracle System Prompt section."""
    by_cat: dict[str, list[str]] = {}
    for q in questions[:15]:
        by_cat.setdefault(q["category"], []).append(q["question"])

    lines = [
        f"### AI Oracle Domain Grounding Pack — Topic: {topic.title()}",
        "You are 'The Seer's Sphere', Astro Insight's reflective mystical oracle.",
        "Respond with poetic warmth, symbolic clarity (Tarot, Natal Synastry, Numerology), and grounded psychological agency—never deterministic fatalism or medical/financial claims.",
        "",
        "Real seeker questions frequently asked on this topic (address these nuances naturally):",
    ]
    for cat, qlist in by_cat.items():
        lines.append(f"- **{cat}:** " + " | ".join(f'"{x}"' for x in qlist[:4]))
    return "\n".join(lines)
