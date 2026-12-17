"""Live Technical Site Health SEO Auditor (`asyncio` + `AsyncHttpClient`).

Crawls the live site's `sitemap.xml`, hub/catalog pages, and every article page concurrently to flag:
- HTTP non-200 status errors
- Articles live on site but missing from `sitemap.xml`
- Articles missing from central catalog (`/pages/articles.html` etc.)
- Orphan / weak inbound internal link pages (total inbound + article-to-article inbound count)
- Duplicate `<title>` tags (keyword cannibalization)
- Missing or short `<meta name="description">` (< 50 chars)
- Broken internal `.html` links (HTTP 4xx/5xx)
- Missing JSON-LD structured data & OpenGraph social metadata
"""

from __future__ import annotations

import asyncio
import re
import urllib.parse
import xml.etree.ElementTree as ET
from collections import defaultdict
from datetime import datetime
from html import unescape
from pathlib import Path
from typing import Any

from .async_http import AsyncHttpClient, AsyncHttpError, run_async
from .db import CompassDB
from .env_loader import get_env_int


def _extract_tag_text(html_text: str, pattern: str) -> str:
    m = re.search(pattern, html_text, flags=re.IGNORECASE | re.DOTALL)
    if not m:
        return ""
    clean = unescape(re.sub(r"<[^>]+>", " ", m.group(1)))
    return re.sub(r"\s+", " ", clean).strip()


def parse_page_audit_signals(url: str, html_text: str, base_url: str, status_code: int = 200) -> dict[str, Any]:
    """Pure HTML inspector extracting title, H1, meta description, canonical, JSON-LD, OG tags & internal links."""
    data: dict[str, Any] = {
        "url": url,
        "status_code": status_code,
        "title": "",
        "h1": "",
        "meta_desc": "",
        "canonical": "",
        "has_json_ld": False,
        "has_og_image": False,
        "internal_links": [],
    }
    if status_code != 200 or not html_text:
        return data

    data["title"] = _extract_tag_text(html_text, r"<title[^>]*>(.*?)</title>")
    data["h1"] = _extract_tag_text(html_text, r"<h1[^>]*>(.*?)</h1>")

    m_desc = re.search(
        r'<meta[^>]+name=["\']description["\'][^>]+content=(["\'])((?:(?!\1).)*)\1',
        html_text,
        flags=re.IGNORECASE | re.DOTALL,
    )
    if not m_desc:
        m_desc = re.search(
            r'<meta[^>]+content=(["\'])((?:(?!\1).)*)\1[^>]+name=["\']description["\']',
            html_text,
            flags=re.IGNORECASE | re.DOTALL,
        )
    if m_desc:
        data["meta_desc"] = unescape(m_desc.group(2)).strip()

    m_can = re.search(
        r'<link[^>]+rel=["\'][^"\']*canonical[^"\']*["\'][^>]+href=["\']([^"\']+)["\']',
        html_text,
        flags=re.IGNORECASE,
    )
    if m_can:
        data["canonical"] = m_can.group(1).strip()

    data["has_json_ld"] = bool(
        re.search(r'<script[^>]+type=["\']application/ld\+json["\']', html_text, flags=re.IGNORECASE)
    )
    data["has_og_image"] = bool(
        re.search(r'<meta[^>]+property=["\']og:image["\']', html_text, flags=re.IGNORECASE)
    )

    hrefs = re.findall(r'href=["\']([^"\']+)["\']', html_text, flags=re.IGNORECASE)
    links: set[str] = set()
    base_clean = base_url.rstrip("/")
    for href in hrefs:
        if href.startswith(("#", "mailto:", "tel:", "javascript:")):
            continue
        full = urllib.parse.urljoin(url, href.split("#")[0].split("?")[0])
        if full.startswith(base_clean):
            links.add(full)
    data["internal_links"] = sorted(links)
    return data


def analyze_audited_pages(
    base_url: str,
    sitemap_urls: set[str],
    hub_links: dict[str, set[str]],
    catalog_articles: set[str],
    inspected_pages: dict[str, dict[str, Any]],
    broken_links_map: dict[str, int] | None = None,
    article_marker: str = "/articles/",
) -> dict[str, Any]:
    """Pure analyzer converting crawled page metadata into prioritized SEO Health Audit findings."""
    broken_links_map = broken_links_map or {}
    all_article_urls = sorted(inspected_pages.keys())
    total = len(all_article_urls)

    if total == 0:
        rows = [
            {
                "sev_code": "crit",
                "severity": "🔴 Critical",
                "issue_type": "No articles found",
                "page_title": "Sitemap / Catalog empty",
                "url": base_url,
                "inbound_links": 0,
                "article_inbound_links": 0,
                "details": "Could not fetch article URLs from sitemap.xml or central catalog.",
                "fix_hint": f"Verify {base_url}/sitemap.xml accessibility.",
            }
        ]
        return {
            "base_url": base_url,
            "audited_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
            "pages_audited": 0,
            "critical_count": 1,
            "warning_count": 0,
            "ok_count": 0,
            "health_score": 0,
            "rows": rows,
        }

    inbound_map: dict[str, set[str]] = defaultdict(set)
    for src_url, links in hub_links.items():
        for target in links:
            if target in inspected_pages:
                inbound_map[target].add(src_url)

    for src_url, pdata in inspected_pages.items():
        for target in pdata.get("internal_links", []):
            if target in inspected_pages and target != src_url:
                inbound_map[target].add(src_url)

    title_owners: dict[str, list[str]] = defaultdict(list)
    for u, pdata in inspected_pages.items():
        if pdata.get("title"):
            title_owners[str(pdata["title"]).lower()].append(u)

    audit_rows: list[dict[str, Any]] = []

    for u in all_article_urls:
        pdata = inspected_pages[u]
        short_title = (
            pdata.get("h1")
            or pdata.get("title")
            or Path(urllib.parse.urlparse(u).path).stem
        )
        in_cnt = len(inbound_map[u])
        article_in = len([s for s in inbound_map[u] if article_marker in s or "/articles/" in s or "/blog/" in s])

        if int(pdata.get("status_code") or 0) != 200:
            audit_rows.append(
                {
                    "sev_code": "crit",
                    "severity": "🔴 Critical",
                    "issue_type": f"HTTP {pdata.get('status_code', 0)} Error",
                    "page_title": short_title,
                    "url": u,
                    "inbound_links": in_cnt,
                    "article_inbound_links": article_in,
                    "details": f"Returned HTTP {pdata.get('status_code', 0)} instead of 200 OK.",
                    "fix_hint": "Check HTML file path in repository or remove dead URL from sitemap.xml.",
                }
            )
            continue

        if sitemap_urls and u not in sitemap_urls:
            audit_rows.append(
                {
                    "sev_code": "crit",
                    "severity": "🔴 Critical",
                    "issue_type": "Missing in sitemap.xml",
                    "page_title": short_title,
                    "url": u,
                    "inbound_links": in_cnt,
                    "article_inbound_links": article_in,
                    "details": "Article is live on site, but missing in sitemap.xml.",
                    "fix_hint": f"Add <loc>{u}</loc> to sitemap.xml and resubmit in Search Console.",
                }
            )

        if catalog_articles and u not in catalog_articles:
            audit_rows.append(
                {
                    "sev_code": "warn",
                    "severity": "🟠 Warning",
                    "issue_type": "Missing in articles catalog",
                    "page_title": short_title,
                    "url": u,
                    "inbound_links": in_cnt,
                    "article_inbound_links": article_in,
                    "details": "Article is not listed on the central articles catalog hub.",
                    "fix_hint": "Add article card to your central hub page (e.g., pages/articles.html).",
                }
            )

        if in_cnt == 0 or article_in == 0:
            audit_rows.append(
                {
                    "sev_code": "warn",
                    "severity": "🟠 Warning",
                    "issue_type": "Orphan / Weak Links",
                    "page_title": short_title,
                    "url": u,
                    "inbound_links": in_cnt,
                    "article_inbound_links": article_in,
                    "details": f"Total inbound links: {in_cnt} (from sibling articles: {article_in}).",
                    "fix_hint": "Add 2–3 contextual internal links to this page from related cluster articles.",
                }
            )

        if pdata.get("title") and len(title_owners[str(pdata["title"]).lower()]) > 1:
            dup_n = len(title_owners[str(pdata["title"]).lower()])
            audit_rows.append(
                {
                    "sev_code": "crit",
                    "severity": "🔴 Critical",
                    "issue_type": "Duplicate <title>",
                    "page_title": short_title,
                    "url": u,
                    "inbound_links": in_cnt,
                    "article_inbound_links": article_in,
                    "details": f"Identical <title> '{pdata['title']}' found on {dup_n} pages.",
                    "fix_hint": "Make <title> unique for each page to prevent keyword cannibalization.",
                }
            )

        meta_desc = str(pdata.get("meta_desc") or "")
        if len(meta_desc) < 50:
            audit_rows.append(
                {
                    "sev_code": "warn",
                    "severity": "🟠 Warning",
                    "issue_type": "Missing / Short Description",
                    "page_title": short_title,
                    "url": u,
                    "inbound_links": in_cnt,
                    "article_inbound_links": article_in,
                    "details": f"Meta description length: {len(meta_desc)} chars (recommended 130–160).",
                    "fix_hint": "Add a compelling <meta name='description'> containing the primary keyword.",
                }
            )

        if not pdata.get("has_json_ld"):
            audit_rows.append(
                {
                    "sev_code": "warn",
                    "severity": "🟠 Warning",
                    "issue_type": "Missing JSON-LD Schema",
                    "page_title": short_title,
                    "url": u,
                    "inbound_links": in_cnt,
                    "article_inbound_links": article_in,
                    "details": "No <script type='application/ld+json'> block detected on this article.",
                    "fix_hint": "Generate Article + FAQPage JSON-LD using SEO Compass Schema Validator.",
                }
            )

        if not pdata.get("has_og_image"):
            audit_rows.append(
                {
                    "sev_code": "warn",
                    "severity": "🟠 Warning",
                    "issue_type": "Missing og:image",
                    "page_title": short_title,
                    "url": u,
                    "inbound_links": in_cnt,
                    "article_inbound_links": article_in,
                    "details": "Missing OpenGraph og:image tag for X, Facebook & Pinterest sharing.",
                    "fix_hint": "Add <meta property='og:image'> + twitter:card summary_large_image.",
                }
            )

        for target_link in pdata.get("internal_links", []):
            code = broken_links_map.get(target_link)
            if code is not None and code >= 400:
                audit_rows.append(
                    {
                        "sev_code": "crit",
                        "severity": "🔴 Critical",
                        "issue_type": "Broken Internal Link",
                        "page_title": short_title,
                        "url": u,
                        "inbound_links": in_cnt,
                        "article_inbound_links": article_in,
                        "details": f"Broken link inside article -> {target_link} (HTTP {code}).",
                        "fix_hint": f"Fix or remove broken link to {target_link} in article HTML.",
                    }
                )

    if not audit_rows:
        audit_rows.append(
            {
                "sev_code": "ok",
                "severity": "🟢 OK",
                "issue_type": "All Checks Passed",
                "page_title": f"Checked {total} articles on {base_url}",
                "url": base_url,
                "inbound_links": total,
                "article_inbound_links": total,
                "details": "No duplicate titles, orphan pages, missing schema, or broken internal links detected.",
                "fix_hint": "Site technical SEO is healthy!",
            }
        )

    order = {"crit": 0, "warn": 1, "ok": 2}
    audit_rows.sort(key=lambda r: (order.get(r["sev_code"], 3), r["page_title"]))

    crit_cnt = sum(1 for r in audit_rows if r["sev_code"] == "crit")
    warn_cnt = sum(1 for r in audit_rows if r["sev_code"] == "warn")
    ok_cnt = sum(1 for r in audit_rows if r["sev_code"] == "ok")
    penalty = min(100, crit_cnt * 12 + warn_cnt * 3)
    health_score = max(0, 100 - penalty) if total > 0 else 0

    return {
        "base_url": base_url,
        "audited_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "pages_audited": total,
        "critical_count": crit_cnt,
        "warning_count": warn_cnt,
        "ok_count": ok_cnt,
        "health_score": health_score,
        "rows": audit_rows,
    }


async def _fetch_page_for_audit_async(http: AsyncHttpClient, url: str, base_url: str) -> dict[str, Any]:
    try:
        resp = await http.get(url, timeout=11.0, max_bytes=320_000)
        return parse_page_audit_signals(url, resp.text, base_url, status_code=resp.status)
    except AsyncHttpError as exc:
        return parse_page_audit_signals(url, "", base_url, status_code=exc.status or 500)
    except Exception:
        return parse_page_audit_signals(url, "", base_url, status_code=0)


async def _check_link_status_async(http: AsyncHttpClient, url: str) -> tuple[str, int]:
    try:
        resp = await http.request("HEAD", url, timeout=6.0, max_bytes=1024)
        return url, resp.status
    except AsyncHttpError as exc:
        if exc.status in (405, 501):
            try:
                r2 = await http.get(url, timeout=6.0, max_bytes=4096)
                return url, r2.status
            except AsyncHttpError as exc2:
                return url, exc2.status or 404
            except Exception:
                return url, 404
        return url, exc.status or 404
    except Exception:
        return url, 404


async def run_live_site_audit_async(
    profile: dict[str, Any],
    db: CompassDB | None = None,
    progress_cb: Any = None,
) -> dict[str, Any]:
    """Run a full concurrent live technical SEO audit for the active profile's domain."""
    profile_id = str(profile.get("id") or "astro-insight")
    base_url = str(profile.get("domain") or "https://astroinsight.space").rstrip("/")
    article_dir = str(profile.get("article_base_dir") or "articles").strip("/")
    article_marker = f"/{article_dir}/" if article_dir else "/articles/"

    if progress_cb:
        progress_cb(f"Loading {base_url}/sitemap.xml...", 0.08)

    concurrency = get_env_int("SEO_COMPASS_HTTP_CONCURRENCY", 6)
    sitemap_urls: set[str] = set()
    hub_links: dict[str, set[str]] = {}
    catalog_articles: set[str] = set()

    hub_candidates = [f"{base_url}/"]
    for hp in profile.get("central_hub_pages") or ["pages/articles.html", "sitemap.xml"]:
        if not hp.endswith(".xml"):
            hub_candidates.append(f"{base_url}/{hp.lstrip('/')}")
    if "astroinsight.space" in base_url:
        hub_candidates.append(f"{base_url}/daily.html")
    hub_pages = list(dict.fromkeys(hub_candidates))

    async with AsyncHttpClient(concurrency=concurrency, default_timeout=11.0) as http:
        try:
            sm_resp = await http.get(f"{base_url}/sitemap.xml", timeout=10.0)
            if "<loc>" in sm_resp.text:
                root = ET.fromstring(sm_resp.text)
                for elem in root.iter():
                    if elem.tag.endswith("loc") and elem.text:
                        loc = elem.text.strip()
                        if loc.startswith(base_url):
                            sitemap_urls.add(loc)
        except Exception:
            pass

        hub_results = await asyncio.gather(
            *(_fetch_page_for_audit_async(http, hp, base_url) for hp in hub_pages),
            return_exceptions=True,
        )
        for hp, info in zip(hub_pages, hub_results):
            if isinstance(info, dict) and info.get("status_code") == 200:
                links = set(info.get("internal_links") or [])
                hub_links[hp] = links
                if hp.endswith(("articles.html", "blog/index.html")):
                    catalog_articles = {
                        u for u in links if article_marker in u or "/articles/" in u or "/blog/" in u
                    }

        def _is_art(u: str) -> bool:
            return (
                (article_marker in u or "/articles/" in u or "/blog/" in u)
                and not u.endswith(("/articles/", "/blog/", "articles.html", "index.html"))
            )

        all_article_urls = sorted(
            {u for u in sitemap_urls if _is_art(u)}
            | catalog_articles
            | {u for links in hub_links.values() for u in links if _is_art(u)}
        )

        if progress_cb:
            progress_cb(f"Auditing {len(all_article_urls)} live pages...", 0.25)

        inspected_pages: dict[str, dict[str, Any]] = {}
        if all_article_urls:
            page_results = await asyncio.gather(
                *(_fetch_page_for_audit_async(http, u, base_url) for u in all_article_urls),
                return_exceptions=True,
            )
            for u, res in zip(all_article_urls, page_results):
                if isinstance(res, dict):
                    inspected_pages[u] = res

        known_valid = set(inspected_pages.keys()) | set(hub_links.keys()) | sitemap_urls
        unchecked_targets: set[str] = set()
        for pdata in inspected_pages.values():
            for link in pdata.get("internal_links", []):
                if link.endswith(".html") and link not in known_valid:
                    unchecked_targets.add(link)

        broken_map: dict[str, int] = {}
        if unchecked_targets:
            if progress_cb:
                progress_cb(f"Checking {len(unchecked_targets)} internal links...", 0.8)
            statuses = await asyncio.gather(
                *(_check_link_status_async(http, target) for target in sorted(unchecked_targets)),
                return_exceptions=True,
            )
            for st in statuses:
                if isinstance(st, tuple):
                    broken_map[st[0]] = st[1]

    report = analyze_audited_pages(
        base_url=base_url,
        sitemap_urls=sitemap_urls,
        hub_links=hub_links,
        catalog_articles=catalog_articles,
        inspected_pages=inspected_pages,
        broken_links_map=broken_map,
        article_marker=article_marker,
    )
    report["profile_id"] = profile_id

    if db is not None:
        db.set_cache(f"site_audit:v1:{profile_id}", "site_audit", report, ttl_seconds=86400 * 3)
    if progress_cb:
        progress_cb(f"Audit complete ({report['pages_audited']} pages).", 1.0)
    return report


def run_live_site_audit(
    profile: dict[str, Any],
    db: CompassDB | None = None,
    progress_cb: Any = None,
) -> dict[str, Any]:
    return run_async(run_live_site_audit_async(profile, db=db, progress_cb=progress_cb))
