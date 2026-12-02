"""Multi-threaded HTTP server exposing the SEO Compass REST API and modular ES6 Web UI."""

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

from .article_keywords import extract_keywords, research_article_keywords
from .astro_radar import auto_draft_upcoming_transit_briefs, get_upcoming_celestial_events
from .async_http import HAS_AIOHTTP, run_async
from .autocomplete import harvest_autocomplete_async, harvest_oracle_questions
from .brief_generator import generate_content_brief
from .db import CompassDB
from .env_loader import load_dotenv_file
from .llm_cascade import LLMCascadeClient
from .profiles import ProfileManager, ProfileValidationError
from .repo_scanner import generate_smart_discovery_seeds, scan_repository
from .schema_validator import generate_astrology_json_ld, validate_json_ld_payload
from .scorer import cluster_and_score_keywords
from .serp_peek import inspect_serp_top10
from .trends import AnchorTrendsEngine


class CompassAppContext:
    """Shared application services across HTTP worker threads."""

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


async def _harvest_multiple_seeds_async(
    seeds: list[str],
    db: CompassDB,
    lang: str,
    country: str,
    deep_mode: bool,
) -> list[dict[str, Any]]:
    tasks = [
        harvest_autocomplete_async(seed=sd, db=db, lang=lang, country=country, deep_mode=deep_mode)
        for sd in seeds
    ]
    return list(await asyncio.gather(*tasks))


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


def create_handler(ctx: CompassAppContext) -> type[BaseHTTPRequestHandler]:
    class CompassRequestHandler(BaseHTTPRequestHandler):
        server_version = "SEOCompass/2.0"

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

        def _send_text(self, text: str, content_type: str = "text/plain; charset=utf-8", status: int = 200) -> None:
            body = text.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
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
                        "version": "2.0.0",
                        "async_transport": "aiohttp" if HAS_AIOHTTP else "asyncio_urllib",
                        "llm_providers_configured": ctx.llm.has_any_provider_key(),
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
                        "avg_social_score": scan.get("avg_social_score", 0),
                        "pages": slim_pages,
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

                # 1. Read extraction mode from frontend payload (default to consensus)
                extraction_mode = _normalize_extraction_mode(body.get("extraction_mode"))

                raw_seeds = body.get("seeds")
                if isinstance(raw_seeds, list):
                    seeds = [str(s).strip() for s in raw_seeds if str(s).strip()]
                else:
                    seed_str = str(body.get("seed") or "").strip()
                    seeds = [s.strip() for s in seed_str.split(",") if s.strip()]

                if not seeds:
                    self._send_json({"error": "Please enter at least one seed keyword."}, 400)
                    return

                deep_mode = bool(body.get("deep_mode", False))
                run_trends = bool(body.get("trends_enabled", prof["toggles"].get("trends_enabled", True)))
                run_serp = bool(body.get("serp_enabled", prof["toggles"].get("serp_peek_enabled", True)))

                harvest_list = run_async(
                    _harvest_multiple_seeds_async(
                        seeds=seeds[:4],
                        db=ctx.db,
                        lang=prof.get("language", "en"),
                        country=prof.get("country", "us"),
                        deep_mode=deep_mode,
                    )
                )

                combined_raw: dict[str, dict[str, Any]] = {}
                autocomplete_statuses: list[str] = []
                for harvest in harvest_list:
                    autocomplete_statuses.append(str(harvest["source_status"]))
                    for kw_item in harvest.get("keywords", []):
                        k = str(kw_item["keyword"])
                        if k not in combined_raw or kw_item["suggest_score"] > combined_raw[k]["suggest_score"]:
                            combined_raw[k] = kw_item

                repo_scan = scan_repository(prof.get("repo_path", ""))
                kanban_items = ctx.db.list_kanban(prof["id"])

                scored = cluster_and_score_keywords(
                    raw_keywords=list(combined_raw.values()),
                    profile=prof,
                    repo_scan=repo_scan,
                    kanban_items=kanban_items,
                    db=ctx.db,
                    trends_engine=ctx.trends,
                    run_trends=run_trends,
                    seeds=seeds[:4],
                )

                clusters = scored["clusters"]
                ctx.db.save_search_history(prof["id"], ", ".join(seeds[:4]), clusters)

                # 2. Pass Top-20 SERP article corpus to the dual-mode TF-IDF engine
                raw_corpus = body.get("articles_corpus")
                if isinstance(raw_corpus, list):
                    articles_corpus = [str(doc) for doc in raw_corpus if isinstance(doc, str)]
                elif run_serp:
                    serp_data = inspect_serp_top10(seeds[0], ctx.db, fetch_headings=True)
                    articles_corpus = _build_articles_corpus(serp_data)
                else:
                    articles_corpus = []

                keywords_data = extract_keywords(articles_corpus, mode=extraction_mode)

                self._send_json(
                    {
                        "profile_id": prof["id"],
                        "seeds": seeds[:4],
                        "raw_keyword_count": len(combined_raw),
                        "cluster_count": len(clusters),
                        "autocomplete_status": "live" if "live" in autocomplete_statuses else (autocomplete_statuses[0] if autocomplete_statuses else "unknown"),
                        "trends_status": scored["trends_status"],
                        "anchor_keyword": scored["anchor_keyword"],
                        "repo_accessible": repo_scan["accessible"],
                        "repo_page_count": repo_scan["page_count"],
                        "recommendations": scored["recommendations"],
                        "clusters": clusters,
                        "keywords": keywords_data,
                        "mode_used": extraction_mode,
                        "serp_corpus_count": len(articles_corpus),
                    }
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
                pk = str(cluster.get("primary_keyword") or "").strip()
                if not pk:
                    self._send_json({"error": "cluster.primary_keyword is required"}, 400)
                    return

                extraction_mode = _normalize_extraction_mode(body.get("extraction_mode"))

                if article_keywords is None:
                    repo_scan = scan_repository(prof.get("repo_path", ""))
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

                brief = generate_content_brief(
                    cluster,
                    prof,
                    serp_data=serp_data,
                    article_keywords=article_keywords,
                    llm_client=ctx.llm,
                    use_llm_cascade=bool(body.get("use_llm", True)),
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
            try:
                updated = ctx.db.update_kanban_status(
                    int(m.group(1)), status, str(notes) if notes is not None else None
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
