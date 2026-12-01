"""Google Autocomplete engine using client=chrome to capture hidden suggestrelevance weights."""

from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from typing import Any

from .db import CompassDB

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)


def build_expansion_queries(seed: str, deep_mode: bool = False) -> list[tuple[str, str]]:
    """Generate smart question, intent, seasonal, and alphabet modifier prompts around a seed."""
    clean = " ".join(seed.strip().lower().split())
    year = datetime.now().year
    next_year = year + 1

    prompts: list[tuple[str, str]] = [
        (clean, "direct"),
        (f"{clean} ", "direct_space"),
        # Question modifiers (PAA & AI Overview magnets)
        (f"how to {clean}", "question"),
        (f"what is {clean}", "question"),
        (f"what does {clean}", "question"),
        (f"why is {clean}", "question"),
        (f"when is {clean}", "question"),
        (f"should i {clean}", "question"),
        # Intent & spin-off modifiers
        (f"{clean} meaning", "intent"),
        (f"{clean} vs ", "comparison"),
        (f"{clean} for ", "audience"),
        (f"{clean} chart", "tool_intent"),
        (f"{clean} guide", "guide"),
        (f"{clean} {year}", "seasonal"),
        (f"{clean} {next_year}", "seasonal"),
    ]

    letters = "abcdefghijklmnopqrstuvwxyz" if deep_mode else "abcdefghilmprstw"
    for ch in letters:
        prompts.append((f"{clean} {ch}", "alpha"))

    return prompts


def _fetch_single_chrome_suggest(query: str, lang: str, country: str, timeout: float = 4.5) -> list[dict[str, Any]]:
    params = urllib.parse.urlencode(
        {
            "client": "chrome",
            "hl": lang or "en",
            "gl": country or "us",
            "q": query,
        }
    )
    url = f"https://suggestqueries.google.com/complete/search?{params}"
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw_bytes = resp.read()
        charset = resp.headers.get_content_charset() or "utf-8"
        text = raw_bytes.decode(charset, errors="replace")

    payload = json.loads(text)
    suggestions: list[str] = payload[1] if len(payload) > 1 and isinstance(payload[1], list) else []
    meta: dict[str, Any] = payload[4] if len(payload) > 4 and isinstance(payload[4], dict) else {}
    relevances: list[int] = meta.get("google:suggestrelevance") or []
    types: list[str] = meta.get("google:suggesttype") or []

    out: list[dict[str, Any]] = []
    for idx, sug in enumerate(suggestions):
        kw = _clean_keyword(str(sug))
        if not kw:
            continue
        # Fallback rank-based relevance if Google omits explicit array
        rel = int(relevances[idx]) if idx < len(relevances) and isinstance(relevances[idx], (int, float)) else max(450, 950 - idx * 60)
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


def _clean_keyword(raw: str) -> str:
    # Strip HTML tags if any, normalize whitespace, discard broken operators or URLs
    no_tags = re.sub(r"<[^>]+>", "", raw).strip().lower()
    norm = " ".join(no_tags.split())
    if len(norm) < 3 or len(norm) > 110:
        return ""
    if norm.startswith(("http://", "https://", "www.")) or "site:" in norm:
        return ""
    return norm


def harvest_autocomplete(
    seed: str,
    db: CompassDB,
    lang: str = "en",
    country: str = "us",
    deep_mode: bool = False,
) -> dict[str, Any]:
    """Harvest deduplicated long-tail keywords with Google Chrome relevance scores."""
    clean_seed = _clean_keyword(seed)
    if not clean_seed:
        return {"seed": seed, "source_status": "invalid_seed", "keywords": []}

    cache_key = f"autocomplete:v1:{lang}:{country}:{int(deep_mode)}:{clean_seed}"
    cached = db.get_cache(cache_key)
    if cached is not None:
        cached["source_status"] = "cached"
        return cached

    prompts = build_expansion_queries(clean_seed, deep_mode=deep_mode)
    aggregated, succeeded, errors = _run_prompt_batch(prompts, lang, country)

    # Ensure the seed itself is always included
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
    payload = {
        "seed": clean_seed,
        "source_status": status,
        "prompts_succeeded": succeeded,
        "prompts_failed": errors,
        "keywords": results[:180],
    }
    if succeeded > 0:
        db.set_cache(cache_key, "autocomplete", payload, ttl_seconds=86400)
    return payload


DIRECT_SOURCE_KINDS = {"direct", "direct_space", "core_direct"}


def _run_prompt_batch(
    prompts: list[tuple[str, str]], lang: str, country: str
) -> tuple[dict[str, dict[str, Any]], int, int]:
    """Fire a set of Autocomplete prompts in parallel and merge results (max relevance, hit counts, best slot)."""
    aggregated: dict[str, dict[str, Any]] = {}
    errors = 0
    succeeded = 0

    with ThreadPoolExecutor(max_workers=6) as pool:
        future_map = {
            pool.submit(_fetch_single_chrome_suggest, q, lang, country): (q, source_kind)
            for q, source_kind in prompts
        }
        for fut in as_completed(future_map):
            _, source_kind = future_map[fut]
            try:
                rows = fut.result()
                succeeded += 1
            except Exception:
                errors += 1
                continue

            for r in rows:
                kw = r["keyword"]
                rel = r["chrome_relevance"]
                # Direct seed completions have higher baseline global relevance than narrow prefix completions
                adjusted_rel = rel if source_kind in DIRECT_SOURCE_KINDS else int(rel * 0.88)
                existing = aggregated.get(kw)
                if not existing:
                    aggregated[kw] = {
                        "keyword": kw,
                        "chrome_relevance": adjusted_rel,
                        "hit_count": 1,
                        "best_rank": r["rank_position"],
                        "sources": [source_kind],
                    }
                else:
                    existing["chrome_relevance"] = max(existing["chrome_relevance"], adjusted_rel)
                    existing["hit_count"] += 1
                    existing["best_rank"] = min(existing["best_rank"], r["rank_position"])
                    if source_kind not in existing["sources"]:
                        existing["sources"].append(source_kind)

    return aggregated, succeeded, errors


def _finalize_suggest_scores(aggregated: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """Compute normalized 0-100 demand proxy from chrome_relevance + multi-prompt hit_count."""
    results = list(aggregated.values())
    for item in results:
        # Typical chrome_relevance spans 450..1300; hit_count bonus rewards terms suggested across multiple prompts
        base_norm = min(92.0, max(12.0, (item["chrome_relevance"] - 420) / 8.8))
        hit_bonus = min(14.0, (item["hit_count"] - 1) * 3.5)
        item["suggest_score"] = round(min(100.0, base_norm + hit_bonus), 1)
    results.sort(key=lambda x: (x["suggest_score"], x["chrome_relevance"], x["hit_count"]), reverse=True)
    return results


def build_article_prompts(primary: str, core: str | None, deep_mode: bool = False) -> list[tuple[str, str]]:
    """Article-specific prompt set: full expansion of the primary keyword + PAA/related modifiers + core-topic expansion."""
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


def harvest_article_keywords(
    primary: str,
    core: str | None,
    db: CompassDB,
    lang: str = "en",
    country: str = "us",
    deep_mode: bool = False,
) -> dict[str, Any]:
    """Run a dedicated live Autocomplete harvest around ONE article's primary keyword."""
    clean_primary = _clean_keyword(primary)
    if not clean_primary:
        return {"primary": primary, "source_status": "invalid_seed", "prompt_count": 0, "keywords": []}

    cache_key = f"article_ac:v1:{lang}:{country}:{int(deep_mode)}:{clean_primary}|{core or ''}"
    cached = db.get_cache(cache_key)
    if cached is not None:
        cached["source_status"] = "cached"
        return cached

    prompts = build_article_prompts(clean_primary, core, deep_mode=deep_mode)
    aggregated, succeeded, errors = _run_prompt_batch(prompts, lang, country)
    results = _finalize_suggest_scores(aggregated)

    payload = {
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
