"""Live Website Content Monitor, Local Draft Importer, Fuzzy Similarity Duplicate Detector & Kanban Release Sync.

Works both WITH and WITHOUT a local repo clone by crawling `{domain}/sitemap.xml`, catalog pages,
and homepage concurrently via `AsyncHttpClient`, then fusing live pages with local drafts and Kanban.
"""

from __future__ import annotations

import asyncio
import re
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime
from difflib import SequenceMatcher
from html import unescape
from pathlib import Path
from typing import Any

from .async_http import AsyncHttpClient, run_async
from .db import CompassDB
from .env_loader import get_env_int
from .i18n import t

STOPWORDS = {
    "the", "and", "for", "that", "this", "with", "you", "your", "are", "what",
    "why", "how", "when", "does", "can", "from", "have", "has", "about", "into",
    "like", "just", "more", "some", "out", "who", "all", "not", "but", "they",
    "their", "them", "will", "would", "could", "should", "been", "being", "its",
}

SEO_NOISE_WORDS = STOPWORDS | {
    "guide", "complete", "astrology", "astrological", "meaning", "explained",
    "everything", "need", "know", "astro", "insight", "deep", "dive", "protocol",
    "ultimate", "beginners", "read", "reading", "full", "blog", "post", "article",
}

SKIP_DRAFT_NAMES = {"index", "articles", "daily", "about", "privacy", "terms", "contact", "404"}


def stem_token(word: str) -> str:
    w = word.lower().strip()
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 4 and w.endswith(("ches", "shes", "xes", "ses", "zes")):
        return w[:-2]
    if len(w) > 3 and w.endswith("s") and not w.endswith(("ss", "us", "is")):
        return w[:-1]
    return w


def extract_core_tokens(text: str) -> list[str]:
    raw = re.findall(r"[a-z0-9]+", text.lower())
    return [stem_token(tok) for tok in raw if tok not in SEO_NOISE_WORDS and len(tok) >= 2]


def normalize_phrase(text: str) -> str:
    cleaned = re.sub(r"[^a-z0-9\s]+", " ", text.lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def clean_html_title(raw_title: str, brand_name: str = "Astro Insight") -> str:
    text = unescape(re.sub(r"<[^>]+>", " ", raw_title))
    text = re.sub(r"\s+", " ", text).strip()
    brand_esc = re.escape(brand_name) if brand_name else r"Astro\s*Insight"
    text = re.sub(rf"\s*[\|\-–—]\s*(?:{brand_esc}|Astro\s*Insight).*$", "", text, flags=re.IGNORECASE)
    return text.strip()


def _is_article_url(url: str, base_url: str, article_base_dir: str = "articles") -> bool:
    if not url.startswith(base_url):
        return False
    parsed = urllib.parse.urlparse(url)
    path = parsed.path.lower()
    if any(seg in path for seg in ("/tag/", "/category/", "/author/", "/privacy", "/terms", "/404")):
        return False
    marker = f"/{article_base_dir.strip('/')}/" if article_base_dir else "/articles/"
    if marker in path or "/articles/" in path or "/blog/" in path:
        return not path.endswith(("/articles/", "/blog/", "articles.html", "index.html"))
    return False


async def _discover_live_article_urls_async(
    http: AsyncHttpClient,
    base_url: str,
    article_base_dir: str = "articles",
    central_hub_pages: list[str] | None = None,
) -> set[str]:
    base = base_url.rstrip("/")
    discovered: set[str] = set()

    # 1. Sitemap XML
    try:
        resp = await http.get(f"{base}/sitemap.xml", timeout=9.0)
        if "<loc>" in resp.text:
            root = ET.fromstring(resp.text)
            for elem in root.iter():
                if elem.tag.endswith("loc") and elem.text:
                    loc = elem.text.strip()
                    if _is_article_url(loc, base, article_base_dir):
                        discovered.add(loc)
    except Exception:
        pass

    # 2. Central hub pages + homepage
    seed_pages = [f"{base}/"]
    for hp in central_hub_pages or ["pages/articles.html"]:
        if hp.endswith(".xml"):
            continue
        seed_pages.append(f"{base}/{hp.lstrip('/')}")

    for page_url in dict.fromkeys(seed_pages):
        try:
            resp = await http.get(page_url, timeout=9.0)
            hrefs = re.findall(r'href=["\']([^"\']+)["\']', resp.text, flags=re.IGNORECASE)
            for href in hrefs:
                full_url = urllib.parse.urljoin(page_url, href.split("#")[0].split("?")[0])
                if _is_article_url(full_url, base, article_base_dir):
                    discovered.add(full_url)
        except Exception:
            continue

    return discovered


async def _fetch_single_live_article_meta_async(
    http: AsyncHttpClient, url: str, brand_name: str = "Astro Insight"
) -> dict[str, Any]:
    slug = Path(urllib.parse.urlparse(url).path).stem
    fallback_title = slug.replace("-", " ").title()
    title = fallback_title
    h1 = ""
    try:
        resp = await http.get(url, timeout=9.0, max_bytes=160_000)
        html_text = resp.text
        m_h1 = re.search(r"<h1[^>]*>(.*?)</h1>", html_text, flags=re.IGNORECASE | re.DOTALL)
        if m_h1:
            h1 = clean_html_title(m_h1.group(1), brand_name=brand_name)
        m_title = re.search(r"<title[^>]*>(.*?)</title>", html_text, flags=re.IGNORECASE | re.DOTALL)
        if m_title:
            title = clean_html_title(m_title.group(1), brand_name=brand_name) or fallback_title
        if h1 and len(h1) > 4:
            title = h1
    except Exception:
        pass

    return {
        "url": url,
        "slug": slug,
        "title": title,
        "norm_title": normalize_phrase(title),
        "norm_slug": normalize_phrase(slug.replace("-", " ")),
        "tokens": extract_core_tokens(f"{title} {slug.replace('-', ' ')}"),
        "source_type": "live_site",
    }


def articles_from_repo_scan(repo_scan: dict[str, Any] | None, domain: str) -> list[dict[str, Any]]:
    """Convert `repo_scanner.scan_repository()` pages into SiteContentMonitor article entries."""
    if not repo_scan or not repo_scan.get("pages"):
        return []
    base = domain.rstrip("/")
    out: list[dict[str, Any]] = []
    for p in repo_scan["pages"]:
        rel = str(p.get("rel_path") or "")
        if rel in {"index.html", "pages/articles.html", "pages/games.html", "pages/about.html"}:
            continue
        title = str(p.get("h1") or p.get("title") or Path(rel).stem.replace("-", " ").title())
        slug = Path(rel).stem
        out.append(
            {
                "url": f"{base}/{rel.lstrip('/')}" if base else f"local://{rel}",
                "slug": slug,
                "title": title,
                "norm_title": normalize_phrase(title),
                "norm_slug": normalize_phrase(slug.replace("-", " ")),
                "tokens": extract_core_tokens(f"{title} {slug.replace('-', ' ')}"),
                "source_type": "local_repo",
            }
        )
    return out


def import_local_drafts_folder(folder_path: str, brand_name: str = "Astro Insight") -> list[dict[str, Any]]:
    """Scan a local folder of `.html` / `.md` drafts into SiteContentMonitor entries."""
    root = Path(folder_path).expanduser()
    if not root.exists() or not root.is_dir():
        return []

    local_entries: list[dict[str, Any]] = []
    for ext in ("*.html", "*.md"):
        for fp in sorted(root.rglob(ext)):
            stem = fp.stem.lower()
            if stem in SKIP_DRAFT_NAMES or fp.name.startswith("_"):
                continue
            title = fp.stem.replace("-", " ").replace("_", " ").title()
            try:
                raw = fp.read_text(encoding="utf-8", errors="ignore")[:4000]
                if fp.suffix.lower() == ".html":
                    m = re.search(r"<h1[^>]*>(.*?)</h1>", raw, flags=re.IGNORECASE | re.DOTALL)
                    if m:
                        title = clean_html_title(m.group(1), brand_name=brand_name) or title
                else:
                    m = re.search(r"^#\s+(.+)$", raw, flags=re.MULTILINE)
                    if m:
                        title = m.group(1).strip()
            except Exception:
                pass

            local_entries.append(
                {
                    "url": f"local://{fp.name}",
                    "slug": fp.stem,
                    "title": f"[Draft] {title}",
                    "norm_title": normalize_phrase(title),
                    "norm_slug": normalize_phrase(fp.stem.replace("-", " ")),
                    "tokens": extract_core_tokens(f"{title} {fp.stem.replace('-', ' ')}"),
                    "source_type": "local_file",
                }
            )
    return local_entries


async def sync_live_site_async(
    profile: dict[str, Any],
    db: CompassDB,
    local_drafts: list[dict[str, Any]] | None = None,
    progress_cb: Any = None,
) -> dict[str, Any]:
    """Incrementally crawl & index live articles from the profile's canonical domain."""
    profile_id = str(profile.get("id") or "astro-insight")
    base_url = str(profile.get("domain") or "https://astroinsight.space").rstrip("/")
    brand_name = str(profile.get("name") or "Astro Insight")
    article_dir = str(profile.get("article_base_dir") or "articles")
    hub_pages = list(profile.get("central_hub_pages") or ["pages/articles.html", "sitemap.xml"])

    cache_key = f"live_site_index:v1:{profile_id}"
    prev_payload = db.get_cache(cache_key, allow_stale=True) or {}
    prev_articles: list[dict[str, Any]] = list(prev_payload.get("articles") or [])

    existing_live = {a["url"]: a for a in prev_articles if a.get("source_type") == "live_site"}
    kept_local = (
        list(local_drafts)
        if local_drafts is not None
        else [a for a in prev_articles if a.get("source_type") == "local_file"]
    )

    if progress_cb:
        progress_cb(f"Scanning {base_url}...", 0.1)

    concurrency = get_env_int("SEO_COMPASS_HTTP_CONCURRENCY", 6)
    async with AsyncHttpClient(concurrency=concurrency, default_timeout=9.0) as http:
        urls = sorted(
            await _discover_live_article_urls_async(http, base_url, article_dir, hub_pages)
        )
        if not urls and existing_live:
            updated_live = list(existing_live.values())
        else:
            new_urls = [u for u in urls if u not in existing_live]
            updated_live = [existing_live[u] for u in urls if u in existing_live]
            if new_urls:
                if progress_cb:
                    progress_cb(f"Indexing {len(new_urls)} live articles...", 0.35)
                fetched = await asyncio.gather(
                    *(_fetch_single_live_article_meta_async(http, u, brand_name) for u in new_urls),
                    return_exceptions=True,
                )
                for res in fetched:
                    if isinstance(res, dict):
                        updated_live.append(res)

    all_articles = updated_live + kept_local
    synced_at = datetime.now().strftime("%Y-%m-%d %H:%M")
    payload: dict[str, Any] = {
        "profile_id": profile_id,
        "base_url": base_url,
        "last_synced": synced_at,
        "live_count": len(updated_live),
        "draft_count": len(kept_local),
        "count": len(all_articles),
        "articles": all_articles,
    }
    db.set_cache(cache_key, "live_site", payload, ttl_seconds=86400 * 7)
    if progress_cb:
        progress_cb(f"Synced {len(all_articles)} articles.", 1.0)
    return payload


def sync_live_site(
    profile: dict[str, Any],
    db: CompassDB,
    local_drafts: list[dict[str, Any]] | None = None,
    progress_cb: Any = None,
) -> dict[str, Any]:
    return run_async(sync_live_site_async(profile, db, local_drafts=local_drafts, progress_cb=progress_cb))


def get_cached_site_index(
    profile: dict[str, Any],
    db: CompassDB,
    repo_scan: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return cached live site index merged with any scanned local repo pages."""
    profile_id = str(profile.get("id") or "astro-insight")
    domain = str(profile.get("domain") or "").rstrip("/")
    cached = db.get_cache(f"live_site_index:v1:{profile_id}", allow_stale=True) or {}
    live_articles: list[dict[str, Any]] = list(cached.get("articles") or [])

    seen_slugs = {str(a.get("slug") or "").lower() for a in live_articles}
    merged = list(live_articles)
    for ra in articles_from_repo_scan(repo_scan, domain):
        if ra["slug"].lower() not in seen_slugs:
            seen_slugs.add(ra["slug"].lower())
            merged.append(ra)

    return {
        "profile_id": profile_id,
        "base_url": domain,
        "last_synced": cached.get("last_synced", ""),
        "live_count": len([a for a in merged if a.get("source_type") == "live_site"]),
        "draft_count": len([a for a in merged if a.get("source_type") in ("local_file", "local_repo")]),
        "count": len(merged),
        "articles": merged,
    }


def check_topic_similarity(
    topic: str,
    articles: list[dict[str, Any]],
    kanban_items: list[dict[str, Any]] | None = None,
    lang: str = "en",
) -> dict[str, Any]:
    """Weighted fuzzy similarity detector: 0.55*query_cov + 0.30*jaccard + 0.15*SequenceMatcher."""
    norm_q = normalize_phrase(topic)
    q_tokens = set(extract_core_tokens(topic))

    best_score = 0
    best_article: dict[str, Any] | None = None

    for art in articles:
        norm_t = str(art.get("norm_title") or normalize_phrase(str(art.get("title") or "")))
        norm_s = str(art.get("norm_slug") or normalize_phrase(str(art.get("slug") or "").replace("-", " ")))
        a_tokens = set(art.get("tokens") or extract_core_tokens(f"{norm_t} {norm_s}"))

        if norm_q == norm_t or norm_q == norm_s:
            score = 100
        elif len(norm_q) >= 10 and len(q_tokens) >= 2 and (norm_q in norm_t or norm_q in norm_s):
            score = 92
        elif len(norm_t) >= 10 and norm_t in norm_q:
            score = 90
        else:
            if not q_tokens or not a_tokens:
                seq = SequenceMatcher(None, norm_q, norm_t).ratio()
                score = int(round(seq * 100))
            else:
                inter = q_tokens & a_tokens
                union = q_tokens | a_tokens
                query_cov = len(inter) / len(q_tokens)
                jaccard = len(inter) / len(union)
                seq = SequenceMatcher(None, norm_q, norm_t).ratio()
                score = int(round((0.55 * query_cov + 0.30 * jaccard + 0.15 * seq) * 100))
                if len(q_tokens) == 1:
                    if norm_q == norm_s:
                        score = 95
                    elif score > 62:
                        score = 62

        if score > best_score:
            best_score = score
            best_article = art

    if best_score >= 80 and best_article:
        return {
            "status_code": "duplicate",
            "status_label": t(lang, "st_dup", sim=best_score),
            "similarity": best_score,
            "matched_title": best_article["title"],
            "matched_url": best_article["url"],
        }

    # Check Kanban / Work Queue overlap before returning unique/similar
    if kanban_items:
        for kb in kanban_items:
            kb_kw = str(kb.get("primary_keyword") or "").strip()
            kb_norm = normalize_phrase(kb_kw)
            kb_tokens = set(extract_core_tokens(kb_kw))
            matched_kb = kb_norm == norm_q
            if not matched_kb and q_tokens and kb_tokens:
                matched_kb = (len(q_tokens & kb_tokens) / len(q_tokens | kb_tokens)) >= 0.78
            if matched_kb:
                stage = str(kb.get("status") or "planned").title()
                return {
                    "status_code": "queued",
                    "status_label": t(lang, "st_queued"),
                    "similarity": max(best_score, 85),
                    "matched_title": f"[{stage}] {kb_kw}",
                    "matched_url": str(kb.get("live_url") or kb.get("suggested_slug") or ""),
                }

    if best_score >= 55 and best_article:
        return {
            "status_code": "similar",
            "status_label": t(lang, "st_sim", sim=best_score),
            "similarity": best_score,
            "matched_title": best_article["title"],
            "matched_url": best_article["url"],
        }

    if not articles:
        return {
            "status_code": "unique",
            "status_label": t(lang, "st_no_db"),
            "similarity": 0,
            "matched_title": "—",
            "matched_url": "",
        }

    return {
        "status_code": "unique",
        "status_label": t(lang, "st_new"),
        "similarity": best_score,
        "matched_title": "—",
        "matched_url": "",
    }


def find_related_live_articles(
    topic: str, articles: list[dict[str, Any]], limit: int = 4
) -> list[dict[str, Any]]:
    """Return existing live articles sharing the most core stemmed tokens for internal linking."""
    q_tokens = set(extract_core_tokens(topic))
    if not q_tokens or not articles:
        return []
    scored: list[tuple[int, dict[str, Any]]] = []
    for art in articles:
        url = str(art.get("url") or "")
        if not url.startswith("http"):
            continue
        a_tokens = set(art.get("tokens") or extract_core_tokens(str(art.get("title") or "")))
        overlap = len(q_tokens & a_tokens)
        if overlap > 0:
            scored.append((overlap, art))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [item[1] for item in scored[:limit]]


def sync_kanban_release_status(
    db: CompassDB,
    profile_id: str,
    articles: list[dict[str, Any]],
    lang: str = "en",
) -> dict[str, Any]:
    """Auto-detect which Kanban/Queue articles are now published on the live site."""
    items = db.list_kanban(profile_id)
    published_matches: list[dict[str, Any]] = []
    updated_items: list[dict[str, Any]] = []

    for item in items:
        kw = str(item.get("primary_keyword") or "")
        check = check_topic_similarity(kw, articles, kanban_items=None, lang=lang)
        is_live = check["status_code"] == "duplicate" and str(check.get("matched_url", "")).startswith("http")
        if is_live:
            live_url = check["matched_url"]
            sim = int(check["similarity"])
            published_matches.append(
                {
                    "id": item["id"],
                    "primary_keyword": kw,
                    "similarity": sim,
                    "live_url": live_url,
                    "matched_title": check["matched_title"],
                }
            )
            note = str(item.get("notes") or "")
            if live_url not in note:
                note = (f"{note} | " if note else "") + f"Live ({sim}%): {live_url}"
            updated = db.update_kanban_status(
                int(item["id"]),
                "published",
                notes=note,
                live_url=live_url,
            )
            if updated:
                updated_items.append(updated)

    return {
        "checked_count": len(items),
        "published_detected": len(published_matches),
        "matches": published_matches,
        "updated_items": updated_items,
    }
