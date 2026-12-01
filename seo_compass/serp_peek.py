"""Toggleable Live SERP Top-10 Competitor Peek, Weak-Spot Detector & Article Corpus Extractor.

Uses clean public search results without ever solving or bypassing anti-bot challenges.
Identifies forum/indie 'Weak Spots' (Reddit, Quora, Medium, niche blogs) vs media giants,
and extracts ranking <title>, <h2>/<h3> outlines, bold concepts, and body text samples
for data-backed in-article topic keyword discovery.
"""

from __future__ import annotations

import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from html.parser import HTMLParser
from typing import Any

from .db import CompassDB

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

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
    "wikipedia.org",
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
        self._in_heading = False
        self._in_bold = False
        self._in_para = False
        self._heading_buf: list[str] = []
        self._bold_buf: list[str] = []
        self._para_buf: list[str] = []
        self._body_chars = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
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
        if self._skip_depth > 0:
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


def _fetch_page_corpus(url: str, timeout: float = 3.2) -> dict[str, Any]:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            ctype = resp.headers.get("Content-Type", "").lower()
            if "html" not in ctype:
                return {"headings": [], "bold_terms": [], "body_text": ""}
            raw = resp.read(240_000).decode("utf-8", errors="replace")
        extractor = _ArticleCorpusExtractor()
        extractor.feed(raw)
        return {
            "headings": extractor.h2s[:10],
            "bold_terms": extractor.bold_terms[:24],
            "body_text": " ".join(extractor.body_chunks)[:7500],
        }
    except Exception:
        return {"headings": [], "bold_terms": [], "body_text": ""}


def inspect_serp_top10(keyword: str, db: CompassDB, fetch_headings: bool = True) -> dict[str, Any]:
    """Fetch top 10 organic results, classify domain authority vs weak spots, and pull competitor corpus."""
    clean_kw = " ".join(keyword.strip().lower().split())
    cache_key = f"serp:v2:{int(fetch_headings)}:{clean_kw}"
    cached = db.get_cache(cache_key)
    if cached is not None:
        cached["source_status"] = "cached"
        return cached

    params = urllib.parse.urlencode({"q": clean_kw})
    url = f"https://html.duckduckgo.com/html/?{params}"
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/xhtml+xml",
            "Accept-Language": "en-US,en;q=0.9",
        },
    )

    try:
        with urllib.request.urlopen(req, timeout=6.5) as resp:
            html_text = resp.read(350_000).decode("utf-8", errors="replace")
    except Exception as exc:
        return {
            "keyword": clean_kw,
            "source_status": "offline",
            "error": str(exc),
            "openness_label": "Unknown (Offline)",
            "openness_level": "unknown",
            "weak_spot_count": 0,
            "giant_count": 0,
            "results": [],
        }

    # Detect if search engine returned an anti-bot / anomaly screen — stop cleanly per guidelines
    if "anomaly-modal" in html_text or "bots use DuckDuckGo" in html_text:
        return {
            "keyword": clean_kw,
            "source_status": "challenge_gated",
            "openness_label": "SERP Rate-Limited (Try Later)",
            "openness_level": "unknown",
            "weak_spot_count": 0,
            "giant_count": 0,
            "results": [],
        }

    parser = _DDGLiteParser()
    parser.feed(html_text)

    top_rows: list[dict[str, Any]] = []
    weak_spots = 0
    giants = 0
    fetch_targets: list[tuple[int, str]] = []

    for idx, item in enumerate(parser.results[:10]):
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

        if fetch_headings and len(fetch_targets) < 5 and tier != "weak_spot_ugc":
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
        with ThreadPoolExecutor(max_workers=4) as pool:
            fmap = {pool.submit(_fetch_page_corpus, target_url): row_idx for row_idx, target_url in fetch_targets}
            for fut in as_completed(fmap):
                row_idx = fmap[fut]
                corpus = fut.result()
                top_rows[row_idx]["headings"] = corpus["headings"]
                top_rows[row_idx]["bold_terms"] = corpus["bold_terms"]
                top_rows[row_idx]["body_text"] = corpus["body_text"]

    niche_count = max(0, len(top_rows) - weak_spots - giants)
    if weak_spots >= 2 or (giants <= 2 and niche_count >= 5):
        openness_level = "high"
        openness_label = f"High Openness ({weak_spots} UGC/Forum, {niche_count} Indie sites)"
    elif giants >= 6:
        openness_level = "low"
        openness_label = f"Tough SERP ({giants}/10 Mega-Publishers)"
    else:
        openness_level = "medium"
        openness_label = f"Moderate SERP ({niche_count} Indie, {weak_spots} UGC, {giants} Giants)"

    payload = {
        "keyword": clean_kw,
        "source_status": "live",
        "openness_level": openness_level,
        "openness_label": openness_label,
        "weak_spot_count": weak_spots,
        "niche_count": niche_count,
        "giant_count": giants,
        "results": top_rows,
    }
    if top_rows:
        db.set_cache(cache_key, "serp", payload, ttl_seconds=86400)
    return payload
