"""Multi-threaded HTTP server & Unified Service Layer for SEO Compass 3.0.

Serves both the modular ES6 Web UI and the shared Python `CompassAppContext` used by
the synced CustomTkinter Desktop GUI (`desktop.py`).
"""

from __future__ import annotations

import asyncio
import json
import mimetypes
import re
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from . import __version__
from .article_keywords import extract_keywords, research_article_keywords
from .astro_radar import (
    auto_draft_upcoming_transit_briefs,
    evaluate_seasonality,
    get_upcoming_celestial_events,
)
from .async_http import HAS_AIOHTTP, run_async
from .autocomplete import harvest_autocomplete_async, harvest_oracle_questions
from .brief_generator import generate_content_brief
from .competitor_gap import normalize_sitemap_url, scan_competitor_gaps_async
from .db import CompassDB
from .env_loader import load_dotenv_file
from .hub_clusters import build_hub_clusters, generate_hub_cluster_brief
from .i18n import get_translations, normalize_lang
from .llm_cascade import LLMCascadeClient
from .profiles import ProfileManager, ProfileValidationError
from .repo_scanner import (
    build_competitor_brand_stems,
    build_internal_link_graph,
    check_local_cannibalization,
    detect_competitor_brand_noise,
    detect_title_fix,
    find_title_fix_opportunities,
    generate_smart_discovery_seeds,
    scan_repository,
)
from .schema_validator import generate_astrology_json_ld, validate_json_ld_payload
from .scorer import cluster_and_score_keywords
from .serp_peek import inspect_serp_top10
from .site_audit import run_live_site_audit_async
from .site_monitor import (
    check_topic_similarity,
    find_related_live_articles,
    get_cached_site_index,
    import_local_drafts_folder,
    sync_kanban_release_status,
    sync_live_site_async,
)
from .social_trends import (
    fetch_pinterest_trends_async,
    fetch_reddit_trends_async,
    merge_multi_channel_topics,
)
from .trends import AnchorTrendsEngine


def _normalize_extraction_mode(raw_mode: Any) -> str:
    mode = str(raw_mode or "consensus").strip().lower()
    return "edge" if mode == "edge" else "consensus"


def _build_articles_corpus(serp_data: dict[str, Any] | None) -> list[str]:
    if not serp_data or not isinstance(serp_data.get("results"), list):
        return []
    corpus: list[str] = []
    for row in serp_data["results"]:
        if not isinstance(row, dict):
            continue
        combined = " ".join(
            part
            for part in (
                str(row.get("title") or "").strip(),
                str(row.get("snippet") or "").strip(),
                " ".join(str(h) for h in (row.get("headings") or [])),
                str(row.get("body_text") or "").strip(),
            )
            if part
        )
        if combined:
            corpus.append(combined)
    return corpus


async def _harvest_multi_channel_async(
    seeds: list[str],
    db: CompassDB,
    lang: str,
    country: str,
    deep_mode: bool,
    astro_mode: bool,
    use_google: bool,
    use_pinterest: bool,
    use_reddit: bool,
    subreddits: list[str] | None,
) -> dict[str, Any]:
    google_tasks = (
        [
            harvest_autocomplete_async(
                seed=sd,
                db=db,
                lang=lang,
                country=country,
                deep_mode=deep_mode,
                astro_mode=astro_mode,
            )
            for sd in seeds
        ]
        if use_google
        else []
    )
    pinterest_tasks = (
        [fetch_pinterest_trends_async(seed=sd, db=db) for sd in seeds[:2]]
        if use_pinterest
        else []
    )
    reddit_tasks = (
        [fetch_reddit_trends_async(seed=seeds[0], db=db, subreddits=subreddits)]
        if (use_reddit and seeds)
        else []
    )

    g_res, p_res, r_res = await asyncio.gather(
        asyncio.gather(*google_tasks) if google_tasks else asyncio.sleep(0, result=[]),
        asyncio.gather(*pinterest_tasks) if pinterest_tasks else asyncio.sleep(0, result=[]),
        asyncio.gather(*reddit_tasks) if reddit_tasks else asyncio.sleep(0, result=[]),
    )

    return {
        "google": list(g_res),
        "pinterest": list(p_res),
        "reddit": list(r_res),
    }


class CompassAppContext:
    """Shared application services used by BOTH the HTTP Web Server and Desktop GUI."""

    def __init__(self, root_dir: Path, data_dir: Path | None = None) -> None:
        load_dotenv_file(Path(root_dir) / ".env")
        self.root_dir = Path(root_dir)
        self.web_dir = self.root_dir / "web"
        actual_data_dir = Path(data_dir) if data_dir else (self.root_dir / "data")
        self.db = CompassDB(actual_data_dir / "seo_compass.db")
        # Strictly validates all profile JSON schemas BEFORE server binds port!
        self.profiles = ProfileManager(self.root_dir / "profiles", strict_startup_validation=True)
        self.trends = AnchorTrendsEngine(self.db)
        self.llm = LLMCascadeClient(db=self.db)

    def get_ui_lang(self) -> str:
        return normalize_lang(self.db.get_pref("ui_lang", "en"))

    def set_ui_lang(self, lang: str) -> str:
        norm = normalize_lang(lang)
        self.db.set_pref("ui_lang", norm)
        return norm

    def get_profile_competitors(self, profile: dict[str, Any]) -> list[str]:
        pid = str(profile.get("id") or "astro-insight")
        stored = self.db.list_competitors(pid)
        if stored:
            return stored
        defaults = [normalize_sitemap_url(u) for u in (profile.get("competitor_sitemaps") or []) if u]
        for sm in defaults:
            self.db.add_competitor(pid, sm)
        return self.db.list_competitors(pid) or defaults

    def add_profile_competitor(self, profile_id: str, raw_url: str) -> tuple[bool, str, list[str]]:
        norm = normalize_sitemap_url(raw_url)
        if not norm:
            return False, "", self.db.list_competitors(profile_id)
        added = self.db.add_competitor(profile_id, norm)
        return added, norm, self.db.list_competitors(profile_id)

    def remove_profile_competitor(self, profile_id: str, sitemap_url: str) -> tuple[bool, list[str]]:
        removed = self.db.remove_competitor(profile_id, sitemap_url)
        return removed, self.db.list_competitors(profile_id)

    def run_site_sync(
        self,
        profile: dict[str, Any],
        local_folder: str | None = None,
        ui_lang: str | None = None,
        progress_cb: Any = None,
    ) -> dict[str, Any]:
        lang = normalize_lang(ui_lang or self.get_ui_lang())
        local_drafts = None
        if local_folder:
            local_drafts = import_local_drafts_folder(
                local_folder, brand_name=str(profile.get("name") or "Astro Insight")
            )
        site_index = run_async(
            sync_live_site_async(profile, self.db, local_drafts=local_drafts, progress_cb=progress_cb)
        )
        release_sync = sync_kanban_release_status(
            self.db, str(profile["id"]), site_index["articles"], lang=lang
        )
        return {
            "site_index": site_index,
            "release_sync": release_sync,
        }

    def run_site_health_audit(
        self, profile: dict[str, Any], progress_cb: Any = None
    ) -> dict[str, Any]:
        return run_async(run_live_site_audit_async(profile, db=self.db, progress_cb=progress_cb))

    def find_profile_title_fixes(
        self,
        profile: dict[str, Any],
        extra_keywords: list[str | dict[str, Any]] | None = None,
        limit: int = 30,
    ) -> dict[str, Any]:
        """Run the $0 Missing Title Word Detector against the profile's local HTML repo."""
        pid = str(profile.get("id") or "astro-insight")
        repo_scan = scan_repository(str(profile.get("repo_path") or ""))
        candidates: list[str | dict[str, Any]] = list(extra_keywords or [])

        if not candidates:
            # Aggregate recent search clusters, cached competitor gaps, and profile seed suggestions
            for hist in self.db.list_recent_searches(pid, limit=5):
                rec = self.db.get_search_by_id(int(hist["id"]))
                if rec and isinstance(rec.get("clusters"), list):
                    for c in rec["clusters"]:
                        if isinstance(c, dict) and c.get("primary_keyword"):
                            candidates.append(c)
                            for sk in (c.get("supporting_keywords") or [])[:4]:
                                candidates.append(
                                    {
                                        "keyword": sk,
                                        "score": float(c.get("opportunity_score") or 65.0),
                                        "source": "Search History",
                                    }
                                )
            cached_comp = self.db.get_cache(f"competitor_gaps:v1:{pid}", allow_stale=True) or {}
            for item in (cached_comp.get("items") or [])[:120]:
                if isinstance(item, dict) and not item.get("is_brand_noise"):
                    candidates.append(item)
            for seed in (profile.get("seed_suggestions") or []):
                candidates.append({"keyword": str(seed), "score": 72.0, "source": "Profile Seed"})
            if pid == "astro-insight" and len(candidates) < 12:
                for probe in (
                    "sagittarius zodiac sign traits",
                    "scorpio zodiac sign traits",
                    "aries zodiac sign traits",
                    "sun moon rising big three meaning",
                    "mercury retrograde 2026 dates",
                    "saturn return age meaning",
                    "north south lunar nodes meaning",
                ):
                    candidates.append({"keyword": probe, "score": 74.0, "source": "Built-in Audit"})

        fixes = find_title_fix_opportunities(
            candidates,
            repo_scan=repo_scan,
            profile=profile,
            limit=limit,
        )
        return {
            "profile_id": pid,
            "repo_accessible": bool(repo_scan.get("accessible")),
            "repo_page_count": int(repo_scan.get("page_count") or 0),
            "candidate_count": len(candidates),
            "count": len(fixes),
            "title_fixes": fixes,
        }

    def run_competitor_gap_scan(
        self,
        profile: dict[str, Any],
        keyword_filter: str = "",
        ui_lang: str | None = None,
        progress_cb: Any = None,
    ) -> dict[str, Any]:
        lang = normalize_lang(ui_lang or self.get_ui_lang())
        sitemaps = self.get_profile_competitors(profile)
        repo_scan = scan_repository(str(profile.get("repo_path") or ""))
        site_index = get_cached_site_index(profile, self.db, repo_scan=repo_scan)
        kanban_items = self.db.list_kanban(str(profile["id"]))
        events = (
            get_upcoming_celestial_events(days_ahead=60)
            if profile.get("toggles", {}).get("astro_radar_enabled", True)
            else []
        )
        report = run_async(
            scan_competitor_gaps_async(
                profile=profile,
                sitemaps=sitemaps,
                site_articles=site_index["articles"],
                kanban_items=kanban_items,
                db=self.db,
                lang=lang,
                keyword_filter=keyword_filter,
                upcoming_events=events,
                progress_cb=progress_cb,
            )
        )
        report["hub_clusters"] = build_hub_clusters(report.get("items") or [])
        return report

    def run_unified_research(
        self,
        profile: dict[str, Any],
        seeds: list[str],
        *,
        deep_mode: bool = False,
        run_trends: bool = True,
        run_serp: bool = True,
        use_google: bool = True,
        use_pinterest: bool = False,
        use_reddit: bool = False,
        extraction_mode: str = "consensus",
        raw_corpus: list[str] | None = None,
        ui_lang: str | None = None,
    ) -> dict[str, Any]:
        lang = normalize_lang(ui_lang or self.get_ui_lang())
        clean_seeds = [str(s).strip() for s in seeds if str(s).strip()][:4]
        astro_enabled = bool(profile.get("toggles", {}).get("astro_radar_enabled", False))
        subreddits = list(profile.get("subreddits") or []) or None

        multi = run_async(
            _harvest_multi_channel_async(
                seeds=clean_seeds,
                db=self.db,
                lang=str(profile.get("language", "en")),
                country=str(profile.get("country", "us")),
                deep_mode=deep_mode,
                astro_mode=astro_enabled and (use_pinterest or use_reddit),
                use_google=use_google,
                use_pinterest=use_pinterest,
                use_reddit=use_reddit,
                subreddits=subreddits,
            )
        )

        combined_google: dict[str, dict[str, Any]] = {}
        autocomplete_statuses: list[str] = []
        for harvest in multi["google"]:
            autocomplete_statuses.append(str(harvest.get("source_status", "unknown")))
            for kw_item in harvest.get("keywords", []):
                k = str(kw_item["keyword"])
                if k not in combined_google or kw_item["suggest_score"] > combined_google[k]["suggest_score"]:
                    combined_google[k] = kw_item

        pinterest_items: list[dict[str, Any]] = []
        pinterest_status = "disabled"
        for p_out in multi["pinterest"]:
            pinterest_status = str(p_out.get("source_status", "offline"))
            pinterest_items.extend(p_out.get("items") or [])

        reddit_items: list[dict[str, Any]] = []
        reddit_status = "disabled"
        for r_out in multi["reddit"]:
            reddit_status = str(r_out.get("source_status", "offline"))
            reddit_items.extend(r_out.get("items") or [])

        fused_topics = merge_multi_channel_topics(
            google_keywords=list(combined_google.values()),
            pinterest_items=pinterest_items,
            reddit_items=reddit_items,
        )

        repo_scan = scan_repository(str(profile.get("repo_path") or ""))
        site_index = get_cached_site_index(profile, self.db, repo_scan=repo_scan)
        kanban_items = self.db.list_kanban(str(profile["id"]))
        upcoming_events = get_upcoming_celestial_events(days_ahead=60) if astro_enabled else []
        comp_sitemaps = self.get_profile_competitors(profile)
        brand_patterns = build_competitor_brand_stems(
            competitor_urls=comp_sitemaps,
            own_domain=str(profile.get("domain") or ""),
            own_brand_name=str(profile.get("name") or ""),
            include_astro_defaults=astro_enabled,
        )

        # Enrich every flat trend topic with seasonality, brand-noise check & fuzzy live/kanban status
        for rec in fused_topics:
            season_bonus, trend_tag = (
                evaluate_seasonality(rec["topic"], upcoming_events, lang=lang)
                if upcoming_events
                else (0, "🌲 Evergreen")
            )
            rec["score"] = min(100, int(rec["score"]) + season_bonus)
            rec["seasonality_bonus"] = season_bonus
            rec["trend_tag"] = trend_tag
            brand_check = detect_competitor_brand_noise(rec["topic"], brand_patterns)
            rec["is_brand_noise"] = bool(brand_check["is_brand_noise"])
            rec["matched_brand"] = str(brand_check["matched_brand"])
            if rec["is_brand_noise"]:
                rec["score"] = min(int(rec["score"]), 15)
            check = check_topic_similarity(
                rec["topic"], site_index["articles"], kanban_items=kanban_items, lang=lang
            )
            rec["status_code"] = check["status_code"]
            rec["site_status"] = check["status_label"]
            rec["similarity"] = check["similarity"]
            rec["matched_article"] = check["matched_title"]
            rec["matched_url"] = check["matched_url"]

        fused_topics.sort(key=lambda r: (not r.get("is_brand_noise", False), r["score"], r["hit_count"]), reverse=True)

        # Feed fused multi-channel items into SEO Compass 1-Article-per-Cluster Scorer
        profile_with_comps = {**profile, "competitor_sitemaps": comp_sitemaps}
        scored = cluster_and_score_keywords(
            raw_keywords=fused_topics,
            profile=profile_with_comps,
            repo_scan=repo_scan,
            kanban_items=kanban_items,
            db=self.db,
            trends_engine=self.trends,
            run_trends=run_trends,
            seeds=clean_seeds,
            site_articles=site_index["articles"],
            upcoming_events=upcoming_events,
            lang=lang,
        )

        clusters = scored["clusters"]
        self.db.save_search_history(str(profile["id"]), ", ".join(clean_seeds), clusters)

        # Surface $0 Title-Fix Quick Wins from discovered clusters + raw queries against local repo
        title_fixes = find_title_fix_opportunities(
            clusters + fused_topics,
            repo_scan=repo_scan,
            profile=profile_with_comps,
            limit=25,
        )

        # Build Hub & Spokes clusters combining current trends + cached competitor gaps (excluding brand noise)
        cached_comp = self.db.get_cache(f"competitor_gaps:v1:{profile['id']}", allow_stale=True) or {}
        comp_items = [it for it in (cached_comp.get("items") or []) if not it.get("is_brand_noise")]
        hub_clusters = build_hub_clusters(
            [t for t in fused_topics if not t.get("is_brand_noise")] + comp_items
        )

        # Dual-Mode TF-IDF Engine over Top-20 SERP corpus
        norm_mode = _normalize_extraction_mode(extraction_mode)
        serp_xray: dict[str, Any] | None = None
        if isinstance(raw_corpus, list):
            articles_corpus = [str(doc) for doc in raw_corpus if isinstance(doc, str)]
        elif run_serp and clean_seeds:
            serp_data = inspect_serp_top10(clean_seeds[0], self.db, fetch_headings=True)
            serp_xray = serp_data.get("serp_xray")
            articles_corpus = _build_articles_corpus(serp_data)
        else:
            articles_corpus = []

        keywords_data = extract_keywords(articles_corpus, mode=norm_mode)

        brand_noise_count = sum(1 for r in fused_topics if r.get("is_brand_noise"))
        kpis = {
            "total": len(fused_topics),
            "unique_gaps": sum(
                1 for r in fused_topics if r.get("status_code") == "unique" and not r.get("is_brand_noise")
            ),
            "in_kanban": len(kanban_items),
            "duplicates": sum(1 for r in fused_topics if r.get("status_code") in ("duplicate", "similar")),
            "hub_clusters": len(hub_clusters),
            "title_fixes": len(title_fixes),
            "brand_noise": brand_noise_count,
        }

        return {
            "profile_id": profile["id"],
            "seeds": clean_seeds,
            "raw_keyword_count": len(fused_topics),
            "cluster_count": len(clusters),
            "autocomplete_status": (
                "live"
                if "live" in autocomplete_statuses
                else (autocomplete_statuses[0] if autocomplete_statuses else ("disabled" if not use_google else "unknown"))
            ),
            "pinterest_status": pinterest_status,
            "reddit_status": reddit_status,
            "trends_status": scored["trends_status"],
            "anchor_keyword": scored["anchor_keyword"],
            "repo_accessible": repo_scan["accessible"],
            "repo_page_count": repo_scan["page_count"],
            "live_indexed_count": site_index["count"],
            "recommendations": scored["recommendations"],
            "clusters": clusters,
            "trend_topics": fused_topics,
            "hub_clusters": hub_clusters,
            "title_fixes": title_fixes,
            "title_fix_count": len(title_fixes),
            "brand_noise_count": brand_noise_count,
            "serp_xray": serp_xray,
            "kpis": kpis,
            "keywords": keywords_data,
            "mode_used": norm_mode,
            "serp_corpus_count": len(articles_corpus),
        }


def create_handler(ctx: CompassAppContext) -> type[BaseHTTPRequestHandler]:
    class CompassRequestHandler(BaseHTTPRequestHandler):
        server_version = f"SEOCompass/{__version__}"

        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def _send_json(self, payload: Any, status: int = 200) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _send_text(
            self,
            text: str,
            content_type: str = "text/plain; charset=utf-8",
            status: int = 200,
            extra_headers: dict[str, str] | None = None,
        ) -> None:
            body = text.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            if extra_headers:
                for k, v in extra_headers.items():
                    self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _read_json_body(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0:
                return {}
            raw = self.rfile.read(min(length, 5_000_000)).decode("utf-8", errors="replace")
            try:
                data = json.loads(raw)
                return data if isinstance(data, dict) else {}
            except json.JSONDecodeError:
                return {}

        # ---------------- GET ----------------

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)

            if path == "/api/health":
                self._send_json(
                    {
                        "ok": True,
                        "service": "seo-compass",
                        "version": __version__,
                        "async_transport": "aiohttp" if HAS_AIOHTTP else "asyncio_urllib",
                        "llm_providers_configured": ctx.llm.has_any_provider_key(),
                        "ui_lang": ctx.get_ui_lang(),
                        "features": [
                            "multi_channel_trends",
                            "competitor_sitemap_gap",
                            "live_site_monitor",
                            "site_health_audit",
                            "hub_spokes_clusters",
                            "llm_brief_cascade",
                            "dual_mode_tfidf",
                            "astro_ephemeris_eclipses",
                            "i18n_en_uk_hu",
                            "title_fix_detector",
                            "brand_noise_quarantine",
                            "serp_beatable_xray",
                            "antigravity_prompt_handoff",
                        ],
                    }
                )
                return

            if path == "/api/i18n":
                lang = normalize_lang((qs.get("lang") or [ctx.get_ui_lang()])[0])
                self._send_json({"lang": lang, "translations": get_translations(lang)})
                return

            if path == "/api/prefs":
                self._send_json(
                    {
                        "ui_lang": ctx.get_ui_lang(),
                        "theme": ctx.db.get_pref("ui_theme", "dark"),
                    }
                )
                return

            if path == "/api/profiles":
                self._send_json({"profiles": ctx.profiles.list_profiles()})
                return

            if path == "/api/repo-scan":
                profile_id = (qs.get("profile_id") or ["astro-insight"])[0]
                prof = ctx.profiles.get_profile(profile_id)
                if not prof:
                    self._send_json({"error": "Profile not found"}, 404)
                    return
                scan = scan_repository(prof.get("repo_path", ""))
                site_idx = get_cached_site_index(prof, ctx.db, repo_scan=scan)
                slim_pages = [
                    {k: v for k, v in p.items() if k != "internal_links"}
                    for p in scan.get("pages", [])
                ]
                self._send_json(
                    {
                        "profile_id": prof["id"],
                        "accessible": scan["accessible"],
                        "mode": scan["mode"],
                        "repo_path": scan["repo_path"],
                        "page_count": scan["page_count"],
                        "live_indexed_count": site_idx["count"],
                        "live_last_synced": site_idx["last_synced"],
                        "avg_social_score": scan.get("avg_social_score", 0),
                        "pages": slim_pages,
                    }
                )
                return

            if path == "/api/site-monitor":
                profile_id = (qs.get("profile_id") or ["astro-insight"])[0]
                prof = ctx.profiles.get_profile(profile_id)
                if not prof:
                    self._send_json({"error": "Profile not found"}, 404)
                    return
                repo_scan = scan_repository(prof.get("repo_path", ""))
                site_idx = get_cached_site_index(prof, ctx.db, repo_scan=repo_scan)
                self._send_json(site_idx)
                return

            if path == "/api/site-audit":
                profile_id = (qs.get("profile_id") or ["astro-insight"])[0]
                cached = ctx.db.get_cache(f"site_audit:v1:{profile_id}", allow_stale=True)
                self._send_json(cached or {"profile_id": profile_id, "pages_audited": 0, "rows": []})
                return

            if path == "/api/competitors":
                profile_id = (qs.get("profile_id") or ["astro-insight"])[0]
                prof = ctx.profiles.get_profile(profile_id)
                if not prof:
                    self._send_json({"error": "Profile not found"}, 404)
                    return
                sitemaps = ctx.get_profile_competitors(prof)
                cached_scan = ctx.db.get_cache(f"competitor_gaps:v1:{profile_id}", allow_stale=True) or {}
                self._send_json(
                    {
                        "profile_id": profile_id,
                        "sitemaps": sitemaps,
                        "last_scan": cached_scan,
                    }
                )
                return

            if path == "/api/astro-radar":
                days = int((qs.get("days") or ["75"])[0])
                days = max(14, min(180, days))
                events = get_upcoming_celestial_events(days_ahead=days)
                self._send_json({"days_ahead": days, "events": events})
                return

            if path == "/api/smart-discovery":
                profile_id = (qs.get("profile_id") or ["astro-insight"])[0]
                prof = ctx.profiles.get_profile(profile_id)
                if not prof:
                    self._send_json({"error": "Profile not found"}, 404)
                    return
                scan = scan_repository(prof.get("repo_path", ""))
                astro_events = (
                    get_upcoming_celestial_events(days_ahead=60)
                    if prof["toggles"].get("astro_radar_enabled")
                    else []
                )
                seeds = generate_smart_discovery_seeds(scan, astro_events, prof)
                self._send_json({"profile_id": prof["id"], "seeds": seeds})
                return

            if path == "/api/title-fixes":
                profile_id = (qs.get("profile_id") or ["astro-insight"])[0]
                prof = ctx.profiles.get_profile(profile_id)
                if not prof:
                    self._send_json({"error": "Profile not found"}, 404)
                    return
                kw_param = (qs.get("keywords") or [""])[0]
                extra_kws = [k.strip() for k in kw_param.split(",") if k.strip()] if kw_param else None
                limit = int((qs.get("limit") or ["30"])[0])
                limit = max(1, min(100, limit))
                res = ctx.find_profile_title_fixes(prof, extra_keywords=extra_kws, limit=limit)
                self._send_json(res)
                return

            if path == "/api/kanban":
                profile_id = (qs.get("profile_id") or ["astro-insight"])[0]
                items = ctx.db.list_kanban(profile_id)
                self._send_json({"profile_id": profile_id, "items": items})
                return

            if path == "/api/history":
                profile_id = (qs.get("profile_id") or ["astro-insight"])[0]
                rows = ctx.db.list_recent_searches(profile_id)
                self._send_json({"profile_id": profile_id, "history": rows})
                return

            if path == "/api/db/export":
                target = (qs.get("target") or ["d1"])[0].lower()
                if target == "kv":
                    self._send_json({"target": "cloudflare_kv", "entries": ctx.db.export_kv_json()})
                else:
                    sql_dump = ctx.db.export_d1_sql()
                    self._send_text(sql_dump, content_type="application/sql; charset=utf-8")
                return

            hist_match = re.match(r"^/api/history/(\d+)$", path)
            if hist_match:
                record = ctx.db.get_search_by_id(int(hist_match.group(1)))
                if not record:
                    self._send_json({"error": "History item not found"}, 404)
                    return
                self._send_json(record)
                return

            self._serve_static(path)

        # ---------------- POST ----------------

        def do_POST(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            body = self._read_json_body()

            if path == "/api/prefs":
                if "ui_lang" in body:
                    ctx.set_ui_lang(str(body["ui_lang"]))
                if "theme" in body:
                    ctx.db.set_pref("ui_theme", str(body["theme"]))
                self._send_json(
                    {
                        "ui_lang": ctx.get_ui_lang(),
                        "theme": ctx.db.get_pref("ui_theme", "dark"),
                        "translations": get_translations(ctx.get_ui_lang()),
                    }
                )
                return

            if path == "/api/profiles":
                try:
                    saved = ctx.profiles.save_profile(body, strict=bool(body.get("strict", False)))
                except ProfileValidationError as exc:
                    self._send_json({"error": str(exc)}, 400)
                    return
                self._send_json({"profile": saved})
                return

            if path == "/api/profiles/toggles":
                profile_id = str(body.get("profile_id") or "astro-insight")
                toggles = body.get("toggles") if isinstance(body.get("toggles"), dict) else {}
                updated = ctx.profiles.update_toggles(profile_id, toggles)
                if not updated:
                    self._send_json({"error": "Profile not found"}, 404)
                    return
                self._send_json({"profile": updated})
                return

            if path == "/api/research":
                profile_id = str(body.get("profile_id") or "astro-insight")
                prof = ctx.profiles.get_profile(profile_id)
                if not prof:
                    self._send_json({"error": "Profile not found"}, 404)
                    return

                raw_seeds = body.get("seeds")
                if isinstance(raw_seeds, list):
                    seeds = [str(s).strip() for s in raw_seeds if str(s).strip()]
                else:
                    seed_str = str(body.get("seed") or "").strip()
                    seeds = [s.strip() for s in seed_str.split(",") if s.strip()]

                if not seeds:
                    self._send_json({"error": "Please enter at least one seed keyword."}, 400)
                    return

                toggles = prof.get("toggles") or {}
                result = ctx.run_unified_research(
                    profile=prof,
                    seeds=seeds,
                    deep_mode=bool(body.get("deep_mode", False)),
                    run_trends=bool(body.get("trends_enabled", toggles.get("trends_enabled", True))),
                    run_serp=bool(body.get("serp_enabled", toggles.get("serp_peek_enabled", True))),
                    use_google=bool(body.get("use_google", True)),
                    use_pinterest=bool(body.get("use_pinterest", False)),
                    use_reddit=bool(body.get("use_reddit", False)),
                    extraction_mode=_normalize_extraction_mode(body.get("extraction_mode")),
                    raw_corpus=body.get("articles_corpus") if isinstance(body.get("articles_corpus"), list) else None,
                    ui_lang=str(body.get("lang") or ctx.get_ui_lang()),
                )
                self._send_json(result)
                return

            if path == "/api/site-monitor/sync":
                profile_id = str(body.get("profile_id") or "astro-insight")
                prof = ctx.profiles.get_profile(profile_id)
                if not prof:
                    self._send_json({"error": "Profile not found"}, 404)
                    return
                local_folder = str(body.get("local_folder") or "").strip() or None
                lang = str(body.get("lang") or ctx.get_ui_lang())
                res = ctx.run_site_sync(prof, local_folder=local_folder, ui_lang=lang)
                self._send_json(res)
                return

            if path == "/api/kanban/sync-releases":
                profile_id = str(body.get("profile_id") or "astro-insight")
                prof = ctx.profiles.get_profile(profile_id)
                if not prof:
                    self._send_json({"error": "Profile not found"}, 404)
                    return
                repo_scan = scan_repository(prof.get("repo_path", ""))
                site_idx = get_cached_site_index(prof, ctx.db, repo_scan=repo_scan)
                if not site_idx["articles"]:
                    res = ctx.run_site_sync(prof, ui_lang=str(body.get("lang") or ctx.get_ui_lang()))
                    self._send_json(res["release_sync"])
                    return
                sync_res = sync_kanban_release_status(
                    ctx.db,
                    profile_id,
                    site_idx["articles"],
                    lang=str(body.get("lang") or ctx.get_ui_lang()),
                )
                self._send_json(sync_res)
                return

            if path == "/api/site-audit":
                profile_id = str(body.get("profile_id") or "astro-insight")
                prof = ctx.profiles.get_profile(profile_id)
                if not prof:
                    self._send_json({"error": "Profile not found"}, 404)
                    return
                report = ctx.run_site_health_audit(prof)
                self._send_json(report)
                return

            if path == "/api/competitors":
                profile_id = str(body.get("profile_id") or "astro-insight")
                raw_url = str(body.get("url") or body.get("sitemap_url") or "").strip()
                if not raw_url:
                    self._send_json({"error": "Sitemap URL or domain is required"}, 400)
                    return
                added, norm, all_sitemaps = ctx.add_profile_competitor(profile_id, raw_url)
                self._send_json({"added": added, "sitemap_url": norm, "sitemaps": all_sitemaps})
                return

            if path == "/api/competitors/scan":
                profile_id = str(body.get("profile_id") or "astro-insight")
                prof = ctx.profiles.get_profile(profile_id)
                if not prof:
                    self._send_json({"error": "Profile not found"}, 404)
                    return
                kw_filter = str(body.get("keyword_filter") or "").strip()
                lang = str(body.get("lang") or ctx.get_ui_lang())
                report = ctx.run_competitor_gap_scan(prof, keyword_filter=kw_filter, ui_lang=lang)
                self._send_json(report)
                return

            if path == "/api/hub-clusters":
                records = body.get("records") if isinstance(body.get("records"), list) else []
                hubs = build_hub_clusters(records)
                self._send_json({"hub_clusters": hubs, "count": len(hubs)})
                return

            if path == "/api/hub-clusters/brief":
                cluster = body.get("cluster") if isinstance(body.get("cluster"), dict) else {}
                profile_id = str(body.get("profile_id") or "astro-insight")
                prof = ctx.profiles.get_profile(profile_id) or {"name": "Astro Insight"}
                text = generate_hub_cluster_brief(cluster, brand_name=str(prof.get("name") or "Astro Insight"))
                self._send_json({"brief_text": text})
                return

            if path == "/api/title-fixes":
                profile_id = str(body.get("profile_id") or "astro-insight")
                prof = ctx.profiles.get_profile(profile_id)
                if not prof:
                    self._send_json({"error": "Profile not found"}, 404)
                    return
                raw_kws = body.get("keywords")
                extra_kws = raw_kws if isinstance(raw_kws, list) else None
                limit = max(1, min(100, int(body.get("limit") or 30)))
                res = ctx.find_profile_title_fixes(prof, extra_keywords=extra_kws, limit=limit)
                self._send_json(res)
                return

            if path == "/api/cannibalization":
                profile_id = str(body.get("profile_id") or "astro-insight")
                prof = ctx.profiles.get_profile(profile_id)
                if not prof:
                    self._send_json({"error": "Profile not found"}, 404)
                    return
                keyword = str(body.get("keyword") or "").strip()
                if not keyword:
                    self._send_json({"error": "keyword is required"}, 400)
                    return
                repo_scan = scan_repository(prof.get("repo_path", ""))
                repo_dir = str(repo_scan.get("repo_path") or prof.get("repo_path") or "")
                res = check_local_cannibalization(repo_dir, keyword)
                link_graph = build_internal_link_graph(repo_dir, str(prof.get("domain") or ""))
                res["internal_link_graph_size"] = len(link_graph)
                self._send_json(res)
                return

            if path == "/api/export/csv":
                kind = str(body.get("kind") or "trends").strip().lower()
                rows = body.get("rows") if isinstance(body.get("rows"), list) else []
                delimiter = str(body.get("delimiter") or ";")
                csv_text = ctx.db.export_csv_rows(kind, rows, delimiter=delimiter)
                self._send_text(
                    csv_text,
                    content_type="text/csv; charset=utf-8",
                    extra_headers={
                        "Content-Disposition": f'attachment; filename="seo_compass_{kind}.csv"'
                    },
                )
                return

            if path == "/api/serp-peek":
                keyword = str(body.get("keyword") or "").strip()
                if not keyword:
                    self._send_json({"error": "keyword is required"}, 400)
                    return
                fetch_headings = bool(body.get("fetch_headings", True))
                serp = inspect_serp_top10(keyword, ctx.db, fetch_headings=fetch_headings)
                self._send_json(serp)
                return

            if path == "/api/brief":
                profile_id = str(body.get("profile_id") or "astro-insight")
                prof = ctx.profiles.get_profile(profile_id)
                if not prof:
                    self._send_json({"error": "Profile not found"}, 404)
                    return
                cluster = body.get("cluster") if isinstance(body.get("cluster"), dict) else {}
                serp_data = body.get("serp_data") if isinstance(body.get("serp_data"), dict) else None
                article_keywords = body.get("article_keywords") if isinstance(body.get("article_keywords"), dict) else None
                pk = str(cluster.get("primary_keyword") or cluster.get("topic") or "").strip()
                if not pk:
                    self._send_json({"error": "cluster.primary_keyword is required"}, 400)
                    return
                cluster = {**cluster, "primary_keyword": pk}

                extraction_mode = _normalize_extraction_mode(body.get("extraction_mode"))
                repo_scan = scan_repository(prof.get("repo_path", ""))
                site_idx = get_cached_site_index(prof, ctx.db, repo_scan=repo_scan)
                related_live = find_related_live_articles(pk, site_idx["articles"], limit=4)

                if not cluster.get("title_fix") and repo_scan.get("pages"):
                    detected_fix = detect_title_fix(
                        pk, repo_scan["pages"], brand_name=str(prof.get("name") or "")
                    )
                    if detected_fix:
                        cluster = {**cluster, "title_fix": detected_fix}

                if article_keywords is None:
                    run_serp = bool(prof["toggles"].get("serp_peek_enabled", True))
                    run_trends_in_brief = bool(body.get("run_trends", False))
                    if serp_data is None and run_serp:
                        serp_data = inspect_serp_top10(pk, ctx.db, fetch_headings=True)
                    article_keywords = research_article_keywords(
                        primary_keyword=pk,
                        profile=prof,
                        db=ctx.db,
                        repo_scan=repo_scan,
                        serp_data=serp_data,
                        trends_engine=ctx.trends,
                        run_serp=run_serp,
                        run_trends=run_trends_in_brief,
                        extraction_mode=extraction_mode,
                    )

                brief_mode = str(body.get("brief_mode") or "").strip() or None
                brief = generate_content_brief(
                    cluster,
                    prof,
                    serp_data=serp_data,
                    article_keywords=article_keywords,
                    llm_client=ctx.llm,
                    use_llm_cascade=bool(body.get("use_llm", True)),
                    related_live_articles=related_live,
                    brief_mode=brief_mode,
                )
                brief["mode_used"] = extraction_mode
                brief["keywords"] = (article_keywords or {}).get("tfidf_keywords", [])
                self._send_json(brief)
                return

            if path == "/api/oracle-mining":
                profile_id = str(body.get("profile_id") or "astro-insight")
                prof = ctx.profiles.get_profile(profile_id) or {"language": "en", "country": "us"}
                topic = str(body.get("topic") or "tarot").strip()
                res = harvest_oracle_questions(
                    topic=topic,
                    db=ctx.db,
                    lang=str(prof.get("language", "en")),
                    country=str(prof.get("country", "us")),
                )
                self._send_json(res)
                return

            if path == "/api/astro-radar/auto-briefs":
                profile_id = str(body.get("profile_id") or "astro-insight")
                prof = ctx.profiles.get_profile(profile_id)
                if not prof:
                    self._send_json({"error": "Profile not found"}, 404)
                    return
                window = int(body.get("window_days") or prof.get("thresholds", {}).get("transit_auto_brief_days", 14))
                summary = auto_draft_upcoming_transit_briefs(prof, ctx.db, window_days=window)
                self._send_json(summary)
                return

            if path == "/api/schema/generate":
                profile_id = str(body.get("profile_id") or "astro-insight")
                prof = ctx.profiles.get_profile(profile_id) or {}
                schema_kind = str(body.get("schema_kind") or "article")
                doc = generate_astrology_json_ld(schema_kind, prof, body)
                validation = validate_json_ld_payload(doc)
                self._send_json({"json_ld": doc, "validation": validation})
                return

            if path == "/api/schema/validate":
                raw_payload = body.get("json_ld")
                if raw_payload is None:
                    self._send_json({"error": "json_ld field is required"}, 400)
                    return
                validation = validate_json_ld_payload(raw_payload)
                self._send_json({"validation": validation})
                return

            if path == "/api/kanban":
                profile_id = str(body.get("profile_id") or "astro-insight")
                try:
                    item = ctx.db.upsert_kanban_item(profile_id, body)
                except ValueError as exc:
                    self._send_json({"error": str(exc)}, 400)
                    return
                self._send_json({"item": item})
                return

            if path == "/api/import-csv":
                csv_text = str(body.get("csv_text") or "")
                source = str(body.get("source") or "csv")
                count = ctx.db.import_csv_text(csv_text, source_label=source)
                self._send_json({"imported_count": count})
                return

            if path == "/api/cache/clear":
                ns = body.get("namespace")
                cleared = ctx.db.clear_cache(str(ns) if ns else None)
                self._send_json({"cleared_entries": cleared})
                return

            self._send_json({"error": f"Unknown endpoint: {path}"}, 404)

        def do_PATCH(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            m = re.match(r"^/api/kanban/(\d+)$", parsed.path)
            if not m:
                self._send_json({"error": "Not found"}, 404)
                return
            body = self._read_json_body()
            status = str(body.get("status") or "idea")
            notes = body.get("notes")
            live_url = body.get("live_url")
            try:
                updated = ctx.db.update_kanban_status(
                    int(m.group(1)),
                    status,
                    str(notes) if notes is not None else None,
                    str(live_url) if live_url is not None else None,
                )
            except ValueError as exc:
                self._send_json({"error": str(exc)}, 400)
                return
            if not updated:
                self._send_json({"error": "Kanban item not found"}, 404)
                return
            self._send_json({"item": updated})

        def do_DELETE(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(parsed.query)
            if parsed.path == "/api/competitors":
                profile_id = (qs.get("profile_id") or ["astro-insight"])[0]
                sm_url = (qs.get("url") or [""])[0]
                if not sm_url:
                    self._send_json({"error": "url query parameter is required"}, 400)
                    return
                removed, remaining = ctx.remove_profile_competitor(profile_id, sm_url)
                self._send_json({"deleted": removed, "sitemaps": remaining})
                return
            m = re.match(r"^/api/kanban/(\d+)$", parsed.path)
            if m:
                ok = ctx.db.delete_kanban_item(int(m.group(1)))
                self._send_json({"deleted": ok})
                return
            pm = re.match(r"^/api/profiles/([a-z0-9-]+)$", parsed.path)
            if pm:
                ok = ctx.profiles.delete_profile(pm.group(1))
                self._send_json({"deleted": ok})
                return
            self._send_json({"error": "Not found"}, 404)

        def _serve_static(self, req_path: str) -> None:
            rel = "index.html" if req_path in {"", "/"} else req_path.lstrip("/")
            target = (ctx.web_dir / rel).resolve()
            web_root = ctx.web_dir.resolve()
            if not str(target).startswith(str(web_root)) or not target.is_file():
                self.send_error(HTTPStatus.NOT_FOUND, "File not found")
                return
            ctype, _ = mimetypes.guess_type(str(target))
            if target.suffix == ".js":
                ctype = "application/javascript; charset=utf-8"
            data = target.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", ctype or "application/octet-stream")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    return CompassRequestHandler


def run_server(root_dir: Path, host: str = "127.0.0.1", port: int = 8765) -> ThreadingHTTPServer:
    ctx = CompassAppContext(root_dir)
    handler_cls = create_handler(ctx)
    return ThreadingHTTPServer((host, port), handler_cls)
