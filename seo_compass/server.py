"""Multi-threaded HTTP server exposing the SEO Compass REST API and static English Web UI."""

from __future__ import annotations

import json
import mimetypes
import re
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .article_keywords import research_article_keywords
from .astro_radar import get_upcoming_celestial_events
from .autocomplete import harvest_autocomplete
from .brief_generator import generate_content_brief
from .db import CompassDB
from .profiles import ProfileManager
from .repo_scanner import generate_smart_discovery_seeds, scan_repository
from .scorer import cluster_and_score_keywords
from .serp_peek import inspect_serp_top10
from .trends import AnchorTrendsEngine


class CompassAppContext:
    """Shared application services across HTTP worker threads."""

    def __init__(self, root_dir: Path, data_dir: Path | None = None) -> None:
        self.root_dir = Path(root_dir)
        self.web_dir = self.root_dir / "web"
        actual_data_dir = Path(data_dir) if data_dir else (self.root_dir / "data")
        self.db = CompassDB(actual_data_dir / "seo_compass.db")
        self.profiles = ProfileManager(self.root_dir / "profiles")
        self.trends = AnchorTrendsEngine(self.db)


def create_handler(ctx: CompassAppContext) -> type[BaseHTTPRequestHandler]:
    class CompassRequestHandler(BaseHTTPRequestHandler):
        server_version = "SEOCompass/1.0"

        def log_message(self, fmt: str, *args: Any) -> None:
            # Keep console logs clean and quiet unless errors occur
            return

        def _send_json(self, payload: Any, status: int = 200) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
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

        # ---------------- Routing ----------------

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)

            if path == "/api/health":
                self._send_json({"ok": True, "service": "seo-compass", "version": "1.0.0"})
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
                # Strip verbose internal_links arrays from summary payload to keep UI snappy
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

            hist_match = re.match(r"^/api/history/(\d+)$", path)
            if hist_match:
                record = ctx.db.get_search_by_id(int(hist_match.group(1)))
                if not record:
                    self._send_json({"error": "History item not found"}, 404)
                    return
                self._send_json(record)
                return

            # Static SPA files
            self._serve_static(path)

        def do_POST(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            body = self._read_json_body()

            if path == "/api/profiles":
                saved = ctx.profiles.save_profile(body)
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

                deep_mode = bool(body.get("deep_mode", False))
                run_trends = bool(body.get("trends_enabled", prof["toggles"].get("trends_enabled", True)))

                combined_raw: dict[str, dict[str, Any]] = {}
                autocomplete_statuses: list[str] = []

                for sd in seeds[:4]:
                    harvest = harvest_autocomplete(
                        seed=sd,
                        db=ctx.db,
                        lang=prof.get("language", "en"),
                        country=prof.get("country", "us"),
                        deep_mode=deep_mode,
                    )
                    autocomplete_statuses.append(harvest["source_status"])
                    for kw_item in harvest.get("keywords", []):
                        k = kw_item["keyword"]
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

                # Run live In-Article Topic Keyword Research automatically when not yet supplied!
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
                    )

                brief = generate_content_brief(
                    cluster,
                    prof,
                    serp_data=serp_data,
                    article_keywords=article_keywords,
                )
                self._send_json(brief)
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
                updated = ctx.db.update_kanban_status(int(m.group(1)), status, str(notes) if notes is not None else None)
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
    server = ThreadingHTTPServer((host, port), handler_cls)
    return server
