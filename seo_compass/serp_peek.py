"""Async Live SERP Top-20 Competitor Peek, Weak-Spot Detector & Article Corpus Extractor.

Architecture:
- Uses `asyncio` + `AsyncHttpClient` (`aiohttp` with stdlib fallback) for non-blocking I/O.
- Supports optional Serper.dev (`SERPER_API_KEY`) or Brave Search (`BRAVE_SEARCH_API_KEY`) APIs
  before gracefully falling back to public DuckDuckGo HTML search.
- Fetches up to 20 organic results (filtering Wikipedia and academic domains) to power Consensus Mode.
- Implements aggressive 72h caching + Stale-While-Error recovery (`allow_stale=True`).
"""

from __future__ import annotations

import asyncio
import urllib.parse
from html.parser import HTMLParser
from typing import Any

from .async_http import AsyncHttpClient, run_async
from .db import CompassDB
from .env_loader import get_env, get_env_int

FORUM_AND_UGC_DOMAINS = {
    "reddit.com",
    "quora.com",
    "medium.com",
    "substack.com",
    "pinterest.com",
    "tumblr.com",
    "wordpress.com",
    "blogspot.com",
    "wixsite.com",
    "forum",
}

MEGA_AUTHORITY_DOMAINS = {
    "nytimes.com",
    "forbes.com",
    "cosmopolitan.com",
    "allure.com",
    "today.com",
    "people.com",
    "horoscope.com",
    "astrology.com",
    "cafeastrology.com",
    "astrostyle.com",
    "astrosage.com",
    "britannica.com",
}

SKIP_CONTENT_TAGS = {"script", "style", "nav", "footer", "header", "aside", "noscript", "svg", "form"}

BLOCKED_SERP_DOMAINS = (
    "wikipedia.org",
    ".edu",
    "researchgate.net",
)

DEFAULT_SERP_RESULT_COUNT = 20


class _DDGLiteParser(HTMLParser):
    """Extracts organic result titles, URLs, and snippets from DuckDuckGo HTML endpoint."""

    def __init__(self) -> None:
        super().__init__()
        self.results: list[dict[str, str]] = []
        self._in_title_link = False
        self._in_snippet = False
        self._cur_href = ""
        self._cur_title: list[str] = []
        self._cur_snippet: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        cls = attr_map.get("class", "")
        if tag.lower() == "a" and "result__a" in cls:
            self._in_title_link = True
            self._cur_href = attr_map.get("href", "")
            self._cur_title = []
        elif tag.lower() in {"a", "div", "td"} and "result__snippet" in cls:
            self._in_snippet = True
            self._cur_snippet = []

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "a" and self._in_title_link:
            self._in_title_link = False
            url = _unwrap_ddg_url(self._cur_href)
            title = " ".join("".join(self._cur_title).split())
            if url and title and not _is_ad_url(url):
                self.results.append({"url": url, "title": title, "snippet": ""})
        elif self._in_snippet and tag.lower() in {"a", "div", "td"}:
            self._in_snippet = False
            snippet = " ".join("".join(self._cur_snippet).split())
            if self.results and not self.results[-1]["snippet"]:
                self.results[-1]["snippet"] = snippet

    def handle_data(self, data: str) -> None:
        if self._in_title_link:
            self._cur_title.append(data)
        elif self._in_snippet:
            self._cur_snippet.append(data)


class _ArticleCorpusExtractor(HTMLParser):
    """Extracts H2/H3 subheadings, bolded key terms, and clean body sentences from ranking articles."""

    def __init__(self) -> None:
        super().__init__()
        self.h2s: list[str] = []
        self.bold_terms: list[str] = []
        self.body_chunks: list[str] = []
        self._skip_depth = 0
        self._halt_parsing = False
        self._in_heading = False
        self._in_bold = False
        self._in_para = False
        self._heading_buf: list[str] = []
        self._bold_buf: list[str] = []
        self._para_buf: list[str] = []
        self._body_chars = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if getattr(self, '_halt_parsing', False):
            return
        t = tag.lower()
        
        # --- PHASE 3: ACADEMIC JUNK CUTOFF ---
        # Stop reading the page entirely if we hit a reference block ID/class
        for k, v in attrs:
            if v and isinstance(v, str) and any(stop in v.lower() for stop in ["reflist", "references", "bibliography"]):
                self._halt_parsing = True
                return
                
        if t in SKIP_CONTENT_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth > 0:
            return
        if t in {"h2", "h3"} and len(self.h2s) < 14:
            self._in_heading = True
            self._heading_buf = []
        elif t in {"strong", "b"} and len(self.bold_terms) < 30:
            self._in_bold = True
            self._bold_buf = []
        elif t in {"p", "li"} and self._body_chars < 9000:
            self._in_para = True
            self._para_buf = []

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in SKIP_CONTENT_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
            return
        if self._skip_depth > 0:
            return
        if t in {"h2", "h3"} and self._in_heading:
            self._in_heading = False
            txt = " ".join("".join(self._heading_buf).split())
            if 4 <= len(txt) <= 110 and txt not in self.h2s:
                self.h2s.append(txt)
        elif t in {"strong", "b"} and self._in_bold:
            self._in_bold = False
            txt = " ".join("".join(self._bold_buf).split()).strip(":—-•. ")
            if 3 <= len(txt) <= 55 and txt not in self.bold_terms:
                self.bold_terms.append(txt)
        elif t in {"p", "li"} and self._in_para:
            self._in_para = False
            txt = " ".join("".join(self._para_buf).split())
            if len(txt) >= 25 and self._body_chars < 9000:
                self.body_chunks.append(txt)
                self._body_chars += len(txt)

    def handle_data(self, data: str) -> None:
        if getattr(self, '_halt_parsing', False) or self._skip_depth > 0:
            return
        if self._in_heading:
            self._heading_buf.append(data)
        if self._in_bold:
            self._bold_buf.append(data)
        if self._in_para:
            self._para_buf.append(data)


def _unwrap_ddg_url(href: str) -> str:
    if "uddg=" in href:
        parsed = urllib.parse.urlparse(href)
        qs = urllib.parse.parse_qs(parsed.query)
        if "uddg" in qs and qs["uddg"]:
            return qs["uddg"][0]
    if href.startswith("//"):
        return "https:" + href
    return href


def _is_ad_url(url: str) -> bool:
    return "duckduckgo.com/y.js" in url or "ad_provider=" in url


def _extract_domain(url: str) -> str:
    try:
        host = urllib.parse.urlparse(url).netloc.lower()
        return host[4:] if host.startswith("www.") else host
    except Exception:
        return ""


def _is_blocked_serp_url(url: str) -> bool:
    """Filter out Wikipedia and academic/reference domains from SERP corpus extraction."""
    domain = _extract_domain(url)
    target = domain or url.lower()
    return any(blocked in target for blocked in BLOCKED_SERP_DOMAINS)


async def _fetch_page_corpus_async(http: AsyncHttpClient, url: str) -> dict[str, Any]:
    try:
        resp = await http.get(url, timeout=3.5, max_bytes=240_000)
        if "html" not in resp.content_type.lower() and "<html" not in resp.text[:400].lower():
            return {"headings": [], "bold_terms": [], "body_text": ""}
        extractor = _ArticleCorpusExtractor()
        extractor.feed(resp.text)
        return {
            "headings": extractor.h2s[:10],
            "bold_terms": extractor.bold_terms[:24],
            "body_text": " ".join(extractor.body_chunks)[:7500],
        }
    except Exception:
        return {"headings": [], "bold_terms": [], "body_text": ""}


async def _fetch_organic_candidates_async(
    http: AsyncHttpClient,
    clean_kw: str,
    num_results: int = DEFAULT_SERP_RESULT_COUNT,
) -> tuple[list[dict[str, str]], str]:
    """Try optional Serper / Brave Search APIs if configured in `.env`, else DuckDuckGo HTML."""
    serper_key = get_env("SERPER_API_KEY")
    if serper_key:
        try:
            resp = await http.post_json(
                "https://google.serper.dev/search",
                headers={"X-API-KEY": serper_key},
                json_body={"q": clean_kw, "num": num_results},
                timeout=6.0,
            )
            organic = resp.json().get("organic") or []
            rows = [
                {
                    "url": str(r.get("link") or ""),
                    "title": str(r.get("title") or ""),
                    "snippet": str(r.get("snippet") or ""),
                }
                for r in organic
                if r.get("link") and r.get("title") and not _is_blocked_serp_url(str(r.get("link")))
            ]
            if rows:
                return rows[:num_results], "live_serper"
        except Exception:
            pass

    brave_key = get_env("BRAVE_SEARCH_API_KEY")
    if brave_key:
        try:
            qs = urllib.parse.urlencode({"q": clean_kw, "count": str(num_results)})
            resp = await http.get(
                f"https://api.search.brave.com/res/v1/web/search?{qs}",
                headers={"X-Subscription-Token": brave_key, "Accept": "application/json"},
                timeout=6.0,
            )
            web_results = resp.json().get("web", {}).get("results") or []
            rows = [
                {
                    "url": str(r.get("url") or ""),
                    "title": str(r.get("title") or ""),
                    "snippet": str(r.get("description") or ""),
                }
                for r in web_results
                if r.get("url") and r.get("title") and not _is_blocked_serp_url(str(r.get("url")))
            ]
            if rows:
                return rows[:num_results], "live_brave"
        except Exception:
            pass

    # Default zero-cost fallback: DuckDuckGo HTML
    params = urllib.parse.urlencode({"q": clean_kw})
    resp = await http.get(
        f"https://html.duckduckgo.com/html/?{params}",
        headers={"Accept": "text/html,application/xhtml+xml", "Accept-Language": "en-US,en;q=0.9"},
        timeout=6.5,
        max_bytes=350_000,
    )
    if "anomaly-modal" in resp.text or "bots use DuckDuckGo" in resp.text:
        return [], "challenge_gated"

    parser = _DDGLiteParser()
    parser.feed(resp.text)
    filtered = [r for r in parser.results if not _is_blocked_serp_url(r["url"])]
    return filtered[:num_results], "live"


async def inspect_serp_top10_async(
    keyword: str,
    db: CompassDB,
    fetch_headings: bool = True,
    num_results: int = DEFAULT_SERP_RESULT_COUNT,
) -> dict[str, Any]:
    """Non-blocking async SERP Top-20 inspection with aggressive 72h caching & stale recovery."""
    clean_kw = " ".join(keyword.strip().lower().split())
    cache_key = (
        f"serp:v3:{int(fetch_headings)}:{clean_kw}"
        if num_results == DEFAULT_SERP_RESULT_COUNT
        else f"serp:v3:{int(fetch_headings)}:{num_results}:{clean_kw}"
    )
    cached = db.get_cache(cache_key)
    if isinstance(cached, dict):
        cached["source_status"] = "cached"
        return cached

    concurrency = get_env_int("SEO_COMPASS_HTTP_CONCURRENCY", 8)
    try:
        async with AsyncHttpClient(concurrency=concurrency, default_timeout=6.5) as http:
            organic_rows, provider_status = await _fetch_organic_candidates_async(
                http, clean_kw, num_results=num_results
            )
            if provider_status == "challenge_gated":
                stale = db.get_cache(cache_key, allow_stale=True)
                if isinstance(stale, dict):
                    stale["source_status"] = "stale_cache"
                    return stale
                return {
                    "keyword": clean_kw,
                    "source_status": "challenge_gated",
                    "openness_label": "SERP Rate-Limited (Try Later)",
                    "openness_level": "unknown",
                    "weak_spot_count": 0,
                    "niche_count": 0,
                    "giant_count": 0,
                    "results": [],
                }

            top_rows: list[dict[str, Any]] = []
            weak_spots = 0
            giants = 0
            fetch_targets: list[tuple[int, str]] = []

            for idx, item in enumerate(organic_rows[:num_results]):
                domain = _extract_domain(item["url"])
                is_ugc = any(f in domain for f in FORUM_AND_UGC_DOMAINS)
                is_giant = any(g in domain for g in MEGA_AUTHORITY_DOMAINS)
                if is_ugc:
                    tier = "weak_spot_ugc"
                    weak_spots += 1
                elif is_giant:
                    tier = "authority_giant"
                    giants += 1
                else:
                    tier = "niche_site"

                if fetch_headings and len(fetch_targets) < num_results and tier != "weak_spot_ugc":
                    fetch_targets.append((idx, item["url"]))

                top_rows.append(
                    {
                        "position": idx + 1,
                        "domain": domain,
                        "title": item["title"],
                        "url": item["url"],
                        "snippet": item["snippet"],
                        "tier": tier,
                        "headings": [],
                        "bold_terms": [],
                        "body_text": "",
                    }
                )

            if fetch_targets:
                corpora = await asyncio.gather(
                    *(_fetch_page_corpus_async(http, target_url) for _, target_url in fetch_targets)
                )
                for (row_idx, _), corpus in zip(fetch_targets, corpora):
                    top_rows[row_idx]["headings"] = corpus["headings"]
                    top_rows[row_idx]["bold_terms"] = corpus["bold_terms"]
                    top_rows[row_idx]["body_text"] = corpus["body_text"]

    except Exception as exc:
        stale = db.get_cache(cache_key, allow_stale=True)
        if isinstance(stale, dict):
            stale["source_status"] = "stale_cache"
            return stale
        return {
            "keyword": clean_kw,
            "source_status": "offline",
            "error": str(exc),
            "openness_label": "Unknown (Offline)",
            "openness_level": "unknown",
            "weak_spot_count": 0,
            "niche_count": 0,
            "giant_count": 0,
            "results": [],
        }

    niche_count = max(0, len(top_rows) - weak_spots - giants)
    total_count = max(1, len(top_rows))
    if weak_spots >= 2 or (giants <= 2 and niche_count >= 5):
        openness_level = "high"
        openness_label = f"High Openness ({weak_spots} UGC/Forum, {niche_count} Indie sites)"
    elif giants >= max(6, int(total_count * 0.6)):
        openness_level = "low"
        openness_label = f"Tough SERP ({giants}/{total_count} Mega-Publishers)"
    else:
        openness_level = "medium"
        openness_label = f"Moderate SERP ({niche_count} Indie, {weak_spots} UGC, {giants} Giants)"

    payload: dict[str, Any] = {
        "keyword": clean_kw,
        "source_status": provider_status,
        "openness_level": openness_level,
        "openness_label": openness_label,
        "weak_spot_count": weak_spots,
        "niche_count": niche_count,
        "giant_count": giants,
        "results": top_rows,
    }
    if top_rows:
        # Aggressive 72h TTL to minimize repeated search engine calls
        db.set_cache(cache_key, "serp", payload, ttl_seconds=259200)
    return payload


def inspect_serp_top10(
    keyword: str,
    db: CompassDB,
    fetch_headings: bool = True,
    num_results: int = DEFAULT_SERP_RESULT_COUNT,
) -> dict[str, Any]:
    return run_async(
        inspect_serp_top10_async(
            keyword=keyword,
            db=db,
            fetch_headings=fetch_headings,
            num_results=num_results,
        )
    )


def fetch_serp_urls(
    query: str,
    db: CompassDB | None = None,
    num_results: int = DEFAULT_SERP_RESULT_COUNT,
) -> list[str]:
    """Fetch up to 20 organic SERP URLs with Wikipedia and academic domain blockers applied."""
    clean_kw = " ".join(query.strip().lower().split())
    if not clean_kw:
        return []
    if db is not None:
        serp = inspect_serp_top10(clean_kw, db, fetch_headings=False, num_results=num_results)
        raw_urls = [str(r.get("url") or "") for r in (serp.get("results") or []) if r.get("url")]
    else:
        async def _fetch_direct() -> list[str]:
            concurrency = get_env_int("SEO_COMPASS_HTTP_CONCURRENCY", 8)
            async with AsyncHttpClient(concurrency=concurrency, default_timeout=6.5) as http:
                rows, _ = await _fetch_organic_candidates_async(http, clean_kw, num_results=num_results)
                return [r["url"] for r in rows if r.get("url")]

        raw_urls = run_async(_fetch_direct())

    filtered_urls = [url for url in raw_urls if not _is_blocked_serp_url(url)]
    return filtered_urls[:num_results]


# --- PHASE 2: NATIVE KEYWORD FREQUENCY SCORING ---
def calculate_serp_keyword_density(keyword: str, serp_results: list) -> dict:
    """
    Triangulates keyword importance by counting exact occurrences across SERP top 20 titles and snippets.
    Avoids expensive API calls by relying on locally parsed data.
    """
    if not keyword or not serp_results:
        return {"keyword": keyword, "serp_frequency_score": 0, "title_matches": 0, "snippet_matches": 0}
        
    keyword_lower = keyword.lower()
    title_matches = 0
    snippet_matches = 0
    
    for result in serp_results:
        title = result.get("title", "").lower()
        snippet = result.get("snippet", "").lower()
        
        title_matches += title.count(keyword_lower)
        snippet_matches += snippet.count(keyword_lower)
        
    # Titles carry double weight in SERP presence
    density_score = (title_matches * 2) + snippet_matches
    
    return {
        "keyword": keyword,
        "serp_frequency_score": density_score,
        "title_matches": title_matches,
        "snippet_matches": snippet_matches,
        "high_competition": density_score > 15
    }
