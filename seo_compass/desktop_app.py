"""SEO Compass 3.0 — Synced CustomTkinter Desktop GUI powered by the unified `CompassAppContext`.

Shares the exact same SQLite database (`data/seo_compass.db`), project profiles, competitor sitemaps,
Kanban board, LLM Cascade, JSON-LD validator, live site index, and Site Health Auditor with the Web UI.
"""

from __future__ import annotations

import os
import signal
import sys
import threading
import urllib.parse
import webbrowser
from datetime import datetime
from pathlib import Path
from typing import Any

from . import __version__
from .article_keywords import research_article_keywords
from .astro_radar import (
    auto_draft_upcoming_transit_briefs,
    evaluate_seasonality,
    get_upcoming_celestial_events,
)
from .brief_generator import generate_content_brief
from .hub_clusters import build_hub_clusters, generate_hub_cluster_brief
from .i18n import get_translations, normalize_lang, t
from .repo_scanner import detect_title_fix, scan_repository
from .serp_peek import inspect_serp_top10
from .server import CompassAppContext, create_handler
from .site_monitor import (
    check_topic_similarity,
    find_related_live_articles,
    get_cached_site_index,
)

COLORS = {
    "bg_main": "#0F0F11",
    "bg_panel": "#16161A",
    "bg_card": "#1E1E24",
    "gold": "#D4AF37",
    "gold_hover": "#B8962E",
    "purple": "#9B59B6",
    "purple_hover": "#8E44AD",
    "green": "#2ECC71",
    "blue": "#3498DB",
    "orange": "#E67E22",
    "red": "#E74C3C",
    "yellow": "#F1C40F",
    "text": "#F4F4F6",
    "text_muted": "#9CA3AF",
    "border": "#2A2A32",
}


class DesktopController:
    """GUI-agnostic controller shared by the CustomTkinter window & headless unit tests."""

    def __init__(self, root_dir: Path, data_dir: Path | None = None) -> None:
        self.ctx = CompassAppContext(root_dir=root_dir, data_dir=data_dir)
        self.lang: str = self.ctx.get_ui_lang()
        profiles = self.ctx.profiles.list_profiles()
        self.active_profile: dict[str, Any] = profiles[0] if profiles else {}
        self.upcoming_events: list[dict[str, Any]] = get_upcoming_celestial_events(days_ahead=60)[:4]
        self.trend_records: list[dict[str, Any]] = []
        self.competitor_records: list[dict[str, Any]] = []
        self.cluster_records: list[dict[str, Any]] = []
        self.audit_records: list[dict[str, Any]] = []
        self.last_antigravity_prompt: str = ""
        self._load_cached_profile_views()

    def _load_cached_profile_views(self) -> None:
        if not self.active_profile:
            return
        pid = str(self.active_profile["id"])
        cached_comp = self.ctx.db.get_cache(f"competitor_gaps:v1:{pid}", allow_stale=True) or {}
        self.competitor_records = list(cached_comp.get("items") or [])
        cached_audit = self.ctx.db.get_cache(f"site_audit:v1:{pid}", allow_stale=True) or {}
        self.audit_records = list(cached_audit.get("rows") or [])
        self.rebuild_hub_clusters()

    def set_language(self, lang: str) -> str:
        self.lang = self.ctx.set_ui_lang(lang)
        self.relocalize_records()
        return self.lang

    def switch_profile(self, profile_id: str) -> dict[str, Any] | None:
        prof = self.ctx.profiles.get_profile(profile_id)
        if not prof:
            return None
        self.active_profile = prof
        self.trend_records = []
        self._load_cached_profile_views()
        return prof

    def get_site_index(self) -> dict[str, Any]:
        repo_scan = scan_repository(str(self.active_profile.get("repo_path") or ""))
        return get_cached_site_index(self.active_profile, self.ctx.db, repo_scan=repo_scan)

    def get_kanban_items(self) -> list[dict[str, Any]]:
        if not self.active_profile:
            return []
        return self.ctx.db.list_kanban(str(self.active_profile["id"]))

    def toggle_kanban_topic(self, row_obj: dict[str, Any]) -> str:
        """Add or remove a topic in the shared SQLite Kanban board."""
        if not self.active_profile:
            return "none"
        pid = str(self.active_profile["id"])
        topic = str(row_obj.get("topic") or row_obj.get("primary_keyword") or "").strip().lower()
        if not topic:
            return "none"

        existing_items = self.ctx.db.list_kanban(pid)
        for item in existing_items:
            if str(item.get("primary_keyword") or "").strip().lower() == topic:
                self.ctx.db.delete_kanban_item(int(item["id"]))
                self.relocalize_records()
                return "removed"

        self.ctx.db.upsert_kanban_item(
            pid,
            {
                "primary_keyword": topic,
                "cluster_title": topic.title(),
                "angle_key": str(row_obj.get("intent") or "general"),
                "status": "planned",
                "opportunity_score": float(row_obj.get("score") or row_obj.get("opportunity_score") or 70),
                "source": str(row_obj.get("source") or "Desktop"),
                "trend_tag": str(row_obj.get("trend_tag") or ""),
                "notes": f"Competitor: {row_obj['competitor_url']}" if row_obj.get("competitor_url") else "",
            },
        )
        self.relocalize_records()
        return "added"

    def relocalize_records(self) -> None:
        if not self.active_profile:
            return
        site_idx = self.get_site_index()
        kanban_items = self.get_kanban_items()
        for rec in self.trend_records + self.competitor_records:
            _, trend_tag = evaluate_seasonality(rec["topic"], self.upcoming_events, lang=self.lang)
            rec["trend_tag"] = trend_tag
            check = check_topic_similarity(
                rec["topic"], site_idx["articles"], kanban_items=kanban_items, lang=self.lang
            )
            rec["status_code"] = check["status_code"]
            rec["site_status"] = check["status_label"]
            rec["similarity"] = check["similarity"]
            rec["matched_article"] = check["matched_title"]
            rec["matched_url"] = check["matched_url"]
        self.rebuild_hub_clusters()

    def rebuild_hub_clusters(self) -> list[dict[str, Any]]:
        self.cluster_records = build_hub_clusters(self.trend_records + self.competitor_records)
        return self.cluster_records

    def filter_topic_rows(self, source_rows: list[dict[str, Any]], filter_idx: int) -> list[dict[str, Any]]:
        if filter_idx == 1:
            return [r for r in source_rows if r.get("status_code") == "unique"]
        if filter_idx == 2:
            return [r for r in source_rows if r.get("status_code") == "queued"]
        if filter_idx == 3:
            return [r for r in source_rows if "🔥" in str(r.get("trend_tag", "")) or "⚡" in str(r.get("trend_tag", ""))]
        if filter_idx == 4:
            return [r for r in source_rows if "Pinterest" in str(r.get("source", ""))]
        if filter_idx == 5:
            return [r for r in source_rows if "r/" in str(r.get("source", ""))]
        if filter_idx == 6:
            return [r for r in source_rows if r.get("status_code") in ("duplicate", "similar")]
        if filter_idx == 7:
            return [r for r in source_rows if "Low" in str(r.get("competition", "")) or len(str(r.get("topic", "")).split()) >= 5]
        if filter_idx == 8:
            return [
                r for r in source_rows
                if any(str(r.get("topic", "")).lower().startswith(q) for q in ("how", "why", "what", "when", "can", "is "))
            ]
        if filter_idx == 9:
            return [r for r in source_rows if int(r.get("score") or 0) >= 75]
        return list(source_rows)

    def format_inspector_brief(self, active_tab: str, row_obj: dict[str, Any], run_live_serp: bool = False) -> str:
        """Generate rich Inspector output (Audit Report, Hub Cluster Plan, or Full LLM/JSON-LD Brief)."""
        if active_tab == "audit":
            self.last_antigravity_prompt = (
                f"Fix technical SEO audit issue on {row_obj.get('url')} ({row_obj.get('issue_type')}): "
                f"{row_obj.get('details')} — {row_obj.get('fix_hint')}"
            )
            return (
                f"=== SEO HEALTH AUDIT REPORT ({self.active_profile.get('domain', '')}) ===\n"
                f"Severity: {row_obj.get('severity')}\n"
                f"Issue Type: {row_obj.get('issue_type')}\n"
                f"Page / Article: {row_obj.get('page_title')}\n"
                f"URL: {row_obj.get('url')}\n"
                f"Inbound Internal Links: {row_obj.get('inbound_links', 0)} "
                f"(from sibling articles: {row_obj.get('article_inbound_links', 0)})\n\n"
                f"DIAGNOSIS:\n   {row_obj.get('details')}\n\n"
                f"RECOMMENDED FIX:\n   {row_obj.get('fix_hint')}"
            )

        if active_tab == "clusters":
            plan = generate_hub_cluster_brief(
                row_obj, brand_name=str(self.active_profile.get("name") or "Astro Insight")
            )
            self.last_antigravity_prompt = plan
            return plan

        pk = str(row_obj.get("topic") or row_obj.get("primary_keyword") or "").strip().lower()
        repo_scan = scan_repository(str(self.active_profile.get("repo_path") or ""))
        site_idx = get_cached_site_index(self.active_profile, self.ctx.db, repo_scan=repo_scan)
        related_live = find_related_live_articles(pk, site_idx["articles"], limit=4)
        serp_data = (
            inspect_serp_top10(pk, self.ctx.db, fetch_headings=True)
            if run_live_serp and pk
            else None
        )
        title_fix = detect_title_fix(
            pk,
            repo_scan.get("pages", []),
            brand_name=str(self.active_profile.get("name") or ""),
        )

        ak = research_article_keywords(
            primary_keyword=pk,
            profile=self.active_profile,
            db=self.ctx.db,
            repo_scan=repo_scan,
            serp_data=serp_data,
            trends_engine=self.ctx.trends,
            run_serp=run_live_serp,
            run_trends=False,
        )

        cluster_payload: dict[str, Any] = {
            "primary_keyword": pk,
            "opportunity_score": float(row_obj.get("score") or row_obj.get("opportunity_score") or 75),
            "intent": str(row_obj.get("intent") or "Informational"),
            "funnel": "Unified Multi-Channel Discovery",
            "angle": str(row_obj.get("angle_key") or "general"),
            "repo_badge": str(row_obj.get("site_status") or row_obj.get("status") or "New Topic"),
            "trend_tag": str(row_obj.get("trend_tag") or ""),
            "source_label": str(row_obj.get("source") or "Desktop"),
            "competitor_url": str(row_obj.get("competitor_url") or ""),
            "live_status_code": str(row_obj.get("status_code") or "unique"),
            "live_similarity": int(row_obj.get("similarity") or 0),
            "live_matched_title": str(row_obj.get("matched_article") or ""),
            "live_matched_url": str(row_obj.get("matched_url") or ""),
            "supporting_keywords": list(row_obj.get("supporting_keywords") or []),
            "question_keywords": [],
            "pillar_links": [],
            "matched_widgets": [],
            "title_fix": title_fix,
        }

        brief = generate_content_brief(
            cluster=cluster_payload,
            profile=self.active_profile,
            serp_data=serp_data,
            article_keywords=ak,
            llm_client=self.ctx.llm,
            use_llm_cascade=True,
            related_live_articles=related_live,
        )
        self.last_antigravity_prompt = str(brief.get("antigravity_prompt") or "")
        return str(brief["brief_markdown"])


def launch_desktop_app(root_dir: Path | None = None, web_port: int = 8765) -> int:
    """Launch the CustomTkinter Desktop GUI synced with the shared SEO Compass 3.0 backend."""
    try:
        import tkinter as tk
        from tkinter import filedialog, messagebox, simpledialog, ttk
        import customtkinter as ctk  # type: ignore[import-not-found]
    except ImportError:
        print(
            "CustomTkinter is not installed in this Python environment.\n"
            "Install it with:  pip install customtkinter\n"
            "Or launch the full zero-dependency Web UI instead:  python3 run.py",
            file=sys.stderr,
        )
        return 1

    ctk.set_appearance_mode("dark")
    ctk.set_default_color_theme("dark-blue")

    base_root = Path(root_dir) if root_dir else Path(__file__).resolve().parent.parent

    class SEOCompassDesktopApp(ctk.CTk):
        def __init__(self) -> None:
            super().__init__()
            self.ctrl = DesktopController(root_dir=base_root)
            self.lang = self.ctrl.lang
            self.web_port = web_port
            self._web_server_started = False

            self.title(f"SEO COMPASS {__version__} — Unified Astro Radar, Competitor Spy & Site Health Suite")
            self.geometry("1540x910")
            self.minsize(1300, 780)
            self.configure(fg_color=COLORS["bg_main"])

            self.active_tab = "trends"  # 'trends' | 'competitors' | 'clusters' | 'queue' | 'audit'
            self.active_filter_idx = 0
            self.displayed_rows: list[dict[str, Any]] = []
            self.is_scanning = False
            self.sort_reverse = True

            self._setup_treeview_style()
            self._build_layout()
            self._apply_language(self.lang, initial=True)
            self.protocol("WM_DELETE_WINDOW", self.on_closing)

        def on_closing(self) -> None:
            self.is_scanning = False
            try:
                self.destroy()
            finally:
                os._exit(0)

        def _setup_treeview_style(self) -> None:
            style = ttk.Style()
            style.theme_use("clam")
            style.configure(
                "Astro.Treeview",
                background=COLORS["bg_panel"],
                foreground=COLORS["text"],
                fieldbackground=COLORS["bg_panel"],
                bordercolor=COLORS["border"],
                borderwidth=0,
                rowheight=32,
                font=("Segoe UI", 10),
            )
            style.configure(
                "Astro.Treeview.Heading",
                background=COLORS["bg_card"],
                foreground=COLORS["gold"],
                relief="flat",
                font=("Segoe UI", 10, "bold"),
            )
            style.map(
                "Astro.Treeview",
                background=[("selected", "#2E2545")],
                foreground=[("selected", COLORS["gold"])],
            )

        def _build_layout(self) -> None:
            self.grid_columnconfigure(0, weight=0)
            self.grid_columnconfigure(1, weight=1)
            self.grid_rowconfigure(0, weight=1)

            sidebar = ctk.CTkScrollableFrame(
                self,
                width=355,
                corner_radius=0,
                fg_color=COLORS["bg_panel"],
                border_width=1,
                border_color=COLORS["border"],
            )
            sidebar.grid(row=0, column=0, sticky="nsew")

            # Header + UA / HU / EN Switcher
            top_row = ctk.CTkFrame(sidebar, fg_color="transparent")
            top_row.pack(padx=14, pady=(12, 2), fill="x")

            ctk.CTkLabel(
                top_row,
                text="🧭 SEO COMPASS 3.0",
                font=("Segoe UI", 16, "bold"),
                text_color=COLORS["gold"],
            ).pack(side="left")

            self.lang_switch = ctk.CTkSegmentedButton(
                top_row,
                values=["EN", "UA", "HU"],
                width=110,
                height=26,
                font=("Segoe UI", 11, "bold"),
                fg_color=COLORS["bg_card"],
                selected_color=COLORS["gold"],
                selected_hover_color=COLORS["gold_hover"],
                unselected_color=COLORS["bg_card"],
                text_color=COLORS["text"],
                command=self._on_lang_switch_click,
            )
            code_to_ui = {"en": "EN", "uk": "UA", "hu": "HU"}
            self.lang_switch.set(code_to_ui.get(self.lang, "EN"))
            self.lang_switch.pack(side="right")

            self.subtitle_label = ctk.CTkLabel(
                sidebar, text="", font=("Segoe UI", 10), text_color=COLORS["text_muted"]
            )
            self.subtitle_label.pack(padx=14, pady=(0, 8), anchor="w")

            # Profile selector (synced with profiles/*.json)
            prof_names = [p["id"] for p in self.ctrl.ctx.profiles.list_profiles()]
            self.profile_combo = ctk.CTkComboBox(
                sidebar,
                values=prof_names or ["astro-insight"],
                command=self._on_profile_changed,
                fg_color=COLORS["bg_card"],
                border_color=COLORS["border"],
                button_color=COLORS["gold"],
                text_color=COLORS["text"],
            )
            if self.ctrl.active_profile:
                self.profile_combo.set(self.ctrl.active_profile["id"])
            self.profile_combo.pack(padx=14, pady=(0, 8), fill="x")

            # Live Site & Local Repo Block
            site_box = ctk.CTkFrame(
                sidebar, fg_color=COLORS["bg_card"], corner_radius=8, border_width=1, border_color=COLORS["border"]
            )
            site_box.pack(padx=14, pady=(0, 8), fill="x")

            self.site_header_label = ctk.CTkLabel(
                site_box, text="", font=("Segoe UI", 11, "bold"), text_color=COLORS["gold"]
            )
            self.site_header_label.pack(padx=12, pady=(6, 2), anchor="w")

            self.site_badge_label = ctk.CTkLabel(
                site_box, text="", font=("Segoe UI", 11), text_color=COLORS["green"], wraplength=290, justify="left"
            )
            self.site_badge_label.pack(padx=12, pady=(0, 5), anchor="w")

            sync_btn_row = ctk.CTkFrame(site_box, fg_color="transparent")
            sync_btn_row.pack(padx=12, pady=(0, 6), fill="x")

            self.sync_site_btn = ctk.CTkButton(
                sync_btn_row,
                text="",
                height=26,
                width=145,
                font=("Segoe UI", 11, "bold"),
                fg_color=COLORS["bg_panel"],
                hover_color="#2A2A35",
                border_width=1,
                border_color=COLORS["gold"],
                text_color=COLORS["gold"],
                command=self.manual_sync_site,
            )
            self.sync_site_btn.pack(side="left", padx=(0, 6))

            self.local_folder_btn = ctk.CTkButton(
                sync_btn_row,
                text="",
                height=26,
                width=125,
                font=("Segoe UI", 11),
                fg_color=COLORS["bg_panel"],
                hover_color="#2A2A35",
                border_width=1,
                border_color=COLORS["border"],
                text_color=COLORS["text"],
                command=self.select_local_drafts_folder,
            )
            self.local_folder_btn.pack(side="left")

            self.audit_site_btn = ctk.CTkButton(
                site_box,
                text="",
                height=27,
                font=("Segoe UI", 11, "bold"),
                fg_color="#1D2B24",
                hover_color="#263B30",
                border_width=1,
                border_color=COLORS["green"],
                text_color=COLORS["green"],
                command=self.start_site_audit,
            )
            self.audit_site_btn.pack(padx=12, pady=(0, 8), fill="x")

            # Competitor Spy Block
            comp_box = ctk.CTkFrame(
                sidebar, fg_color=COLORS["bg_card"], corner_radius=8, border_width=1, border_color=COLORS["border"]
            )
            comp_box.pack(padx=14, pady=(0, 8), fill="x")

            self.comp_header_label = ctk.CTkLabel(
                comp_box, text="", font=("Segoe UI", 11, "bold"), text_color=COLORS["blue"]
            )
            self.comp_header_label.pack(padx=12, pady=(6, 2), anchor="w")

            self.comp_badge_label = ctk.CTkLabel(
                comp_box, text="", font=("Segoe UI", 11), text_color=COLORS["text_muted"], wraplength=290, justify="left"
            )
            self.comp_badge_label.pack(padx=12, pady=(0, 5), anchor="w")

            comp_btn_row = ctk.CTkFrame(comp_box, fg_color="transparent")
            comp_btn_row.pack(padx=12, pady=(0, 7), fill="x")

            self.scan_comp_btn = ctk.CTkButton(
                comp_btn_row,
                text="",
                height=26,
                width=170,
                font=("Segoe UI", 11, "bold"),
                fg_color=COLORS["blue"],
                hover_color="#2980B9",
                text_color="#0F0F11",
                command=self.start_competitor_scan,
            )
            self.scan_comp_btn.pack(side="left", padx=(0, 6))

            self.add_comp_btn = ctk.CTkButton(
                comp_btn_row,
                text="➕ Sitemap",
                height=26,
                width=98,
                font=("Segoe UI", 11),
                fg_color=COLORS["bg_panel"],
                hover_color="#2A2A35",
                border_width=1,
                border_color=COLORS["border"],
                text_color=COLORS["text"],
                command=self.add_competitor_dialog,
            )
            self.add_comp_btn.pack(side="left")

            # Seed Keyword & Sources
            self.seed_label = ctk.CTkLabel(sidebar, text="", font=("Segoe UI", 11, "bold"), text_color=COLORS["text"])
            self.seed_label.pack(padx=14, pady=(0, 3), anchor="w")

            self.seed_entry = ctk.CTkEntry(
                sidebar, height=32, fg_color=COLORS["bg_card"], border_color=COLORS["border"], text_color=COLORS["text"]
            )
            self.seed_entry.insert(0, "mercury retrograde")
            self.seed_entry.pack(padx=14, pady=(0, 6), fill="x")

            self.var_google = ctk.BooleanVar(value=True)
            self.var_deep_az = ctk.BooleanVar(value=False)
            self.var_pinterest = ctk.BooleanVar(value=True)
            self.var_reddit = ctk.BooleanVar(value=True)
            self.var_trends = ctk.BooleanVar(value=True)
            self.var_serp = ctk.BooleanVar(value=False)

            self.chk_google_box = ctk.CTkCheckBox(sidebar, text="", variable=self.var_google, fg_color=COLORS["gold"])
            self.chk_google_box.pack(padx=14, pady=1, anchor="w")
            self.chk_az_box = ctk.CTkCheckBox(sidebar, text="", variable=self.var_deep_az, fg_color=COLORS["gold"])
            self.chk_az_box.pack(padx=14, pady=1, anchor="w")
            self.chk_pinterest_box = ctk.CTkCheckBox(sidebar, text="", variable=self.var_pinterest, fg_color=COLORS["orange"])
            self.chk_pinterest_box.pack(padx=14, pady=1, anchor="w")
            self.chk_reddit_box = ctk.CTkCheckBox(sidebar, text="", variable=self.var_reddit, fg_color=COLORS["purple"])
            self.chk_reddit_box.pack(padx=14, pady=1, anchor="w")
            self.chk_trends_box = ctk.CTkCheckBox(sidebar, text="", variable=self.var_trends, fg_color=COLORS["blue"])
            self.chk_trends_box.pack(padx=14, pady=1, anchor="w")
            self.chk_serp_box = ctk.CTkCheckBox(sidebar, text="", variable=self.var_serp, fg_color=COLORS["green"])
            self.chk_serp_box.pack(padx=14, pady=1, anchor="w")

            # Filter combo
            self.filter_title_label = ctk.CTkLabel(sidebar, text="", font=("Segoe UI", 11, "bold"), text_color=COLORS["text"])
            self.filter_title_label.pack(padx=14, pady=(6, 3), anchor="w")

            self.filter_combo = ctk.CTkComboBox(
                sidebar,
                values=get_translations(self.lang)["filters"],
                command=self._on_filter_selected,
                fg_color=COLORS["bg_card"],
                border_color=COLORS["border"],
                button_color=COLORS["gold"],
                text_color=COLORS["text"],
            )
            self.filter_combo.pack(padx=14, pady=(0, 8), fill="x")

            # Action buttons
            self.scan_btn = ctk.CTkButton(
                sidebar,
                text="",
                height=36,
                font=("Segoe UI", 12, "bold"),
                fg_color=COLORS["gold"],
                hover_color=COLORS["gold_hover"],
                text_color="#0F0F11",
                command=self.start_scan,
            )
            self.scan_btn.pack(padx=14, pady=(0, 6), fill="x")

            self.queue_toggle_btn = ctk.CTkButton(
                sidebar,
                text="",
                height=32,
                font=("Segoe UI", 11, "bold"),
                fg_color="#2B2612",
                hover_color="#3B3418",
                border_width=1,
                border_color=COLORS["yellow"],
                text_color=COLORS["yellow"],
                command=self.toggle_selected_work_queue,
            )
            self.queue_toggle_btn.pack(padx=14, pady=(0, 6), fill="x")

            self.brief_btn = ctk.CTkButton(
                sidebar,
                text="",
                height=32,
                font=("Segoe UI", 11, "bold"),
                fg_color=COLORS["purple"],
                hover_color=COLORS["purple_hover"],
                text_color=COLORS["text"],
                command=self.generate_seo_brief,
            )
            self.brief_btn.pack(padx=14, pady=(0, 6), fill="x")

            self.auto_transit_btn = ctk.CTkButton(
                sidebar,
                text="",
                height=30,
                font=("Segoe UI", 11, "bold"),
                fg_color="#1A2B36",
                hover_color="#243C4C",
                border_width=1,
                border_color=COLORS["blue"],
                text_color=COLORS["blue"],
                command=self.trigger_auto_transit_briefs,
            )
            self.auto_transit_btn.pack(padx=14, pady=(0, 6), fill="x")

            self.export_btn = ctk.CTkButton(
                sidebar,
                text="",
                height=29,
                font=("Segoe UI", 11),
                fg_color=COLORS["bg_card"],
                hover_color="#2A2A35",
                border_width=1,
                border_color=COLORS["border"],
                text_color=COLORS["text"],
                command=self.export_csv,
            )
            self.export_btn.pack(padx=14, pady=(0, 6), fill="x")

            self.open_web_btn = ctk.CTkButton(
                sidebar,
                text="",
                height=29,
                font=("Segoe UI", 11, "bold"),
                fg_color=COLORS["bg_card"],
                hover_color="#2A2A35",
                border_width=1,
                border_color=COLORS["gold"],
                text_color=COLORS["gold"],
                command=self.open_web_dashboard,
            )
            self.open_web_btn.pack(padx=14, pady=(0, 6), fill="x")

            self.progress_bar = ctk.CTkProgressBar(sidebar, progress_color=COLORS["gold"], fg_color=COLORS["bg_card"])
            self.progress_bar.set(0)
            self.progress_bar.pack(padx=14, pady=(2, 3), fill="x")

            self.status_label = ctk.CTkLabel(
                sidebar, text="", font=("Segoe UI", 11), text_color=COLORS["text_muted"], wraplength=310, justify="left"
            )
            self.status_label.pack(padx=14, pady=(0, 8), anchor="w")

            # --- RIGHT WORKSPACE ---
            workspace = ctk.CTkFrame(self, fg_color="transparent")
            workspace.grid(row=0, column=1, sticky="nsew", padx=18, pady=14)
            workspace.grid_columnconfigure(0, weight=1)
            workspace.grid_rowconfigure(3, weight=3)
            workspace.grid_rowconfigure(4, weight=2)

            transit_bar = ctk.CTkFrame(
                workspace, fg_color=COLORS["bg_panel"], corner_radius=10, border_width=1, border_color=COLORS["gold"]
            )
            transit_bar.grid(row=0, column=0, sticky="ew", pady=(0, 10))

            self.transit_header_label = ctk.CTkLabel(
                transit_bar, text="", font=("Segoe UI", 11, "bold"), text_color=COLORS["gold"]
            )
            self.transit_header_label.pack(anchor="w", padx=14, pady=(7, 3))

            self.events_row = ctk.CTkFrame(transit_bar, fg_color="transparent")
            self.events_row.pack(fill="x", padx=14, pady=(0, 8))

            kpi_row = ctk.CTkFrame(workspace, fg_color="transparent")
            kpi_row.grid(row=1, column=0, sticky="ew", pady=(0, 10))
            for i in range(5):
                kpi_row.grid_columnconfigure(i, weight=1)

            self.kpi_total_title, self.kpi_total = self._create_kpi_card(kpi_row, 0, "", "0", COLORS["gold"], 5)
            self.kpi_unique_title, self.kpi_unique = self._create_kpi_card(kpi_row, 1, "", "0", COLORS["green"], 5)
            self.kpi_queued_title, self.kpi_queued = self._create_kpi_card(kpi_row, 2, "", "0", COLORS["yellow"], 5)
            self.kpi_dups_title, self.kpi_dups = self._create_kpi_card(kpi_row, 3, "", "0", COLORS["red"], 5)
            self.kpi_clusters_title, self.kpi_clusters = self._create_kpi_card(kpi_row, 4, "", "0", COLORS["blue"], 5)

            tabs_bar = ctk.CTkFrame(workspace, fg_color="transparent")
            tabs_bar.grid(row=2, column=0, sticky="ew", pady=(0, 8))

            self.tab_trends_btn = ctk.CTkButton(
                tabs_bar, text="", height=31, font=("Segoe UI", 11, "bold"),
                command=lambda: self._switch_tab("trends"),
            )
            self.tab_trends_btn.pack(side="left", padx=(0, 6))
            self.tab_comp_btn = ctk.CTkButton(
                tabs_bar, text="", height=31, font=("Segoe UI", 11, "bold"),
                command=lambda: self._switch_tab("competitors"),
            )
            self.tab_comp_btn.pack(side="left", padx=(0, 6))
            self.tab_clusters_btn = ctk.CTkButton(
                tabs_bar, text="", height=31, font=("Segoe UI", 11, "bold"),
                command=lambda: self._switch_tab("clusters"),
            )
            self.tab_clusters_btn.pack(side="left", padx=(0, 6))
            self.tab_queue_btn = ctk.CTkButton(
                tabs_bar, text="", height=31, font=("Segoe UI", 11, "bold"),
                command=lambda: self._switch_tab("queue"),
            )
            self.tab_queue_btn.pack(side="left", padx=(0, 6))
            self.tab_audit_btn = ctk.CTkButton(
                tabs_bar, text="", height=31, font=("Segoe UI", 11, "bold"),
                command=lambda: self._switch_tab("audit"),
            )
            self.tab_audit_btn.pack(side="left")

            table_container = ctk.CTkFrame(
                workspace, fg_color=COLORS["bg_panel"], corner_radius=10, border_width=1, border_color=COLORS["border"]
            )
            table_container.grid(row=3, column=0, sticky="nsew", pady=(0, 10))
            table_container.grid_columnconfigure(0, weight=1)
            table_container.grid_rowconfigure(0, weight=1)

            columns = ("col1", "col2", "col3", "col4", "col5", "col6", "col7")
            self.tree = ttk.Treeview(
                table_container, columns=columns, show="headings", style="Astro.Treeview", selectmode="browse"
            )
            self.tree.tag_configure("duplicate", background="#2B191E", foreground="#F5B7B1")
            self.tree.tag_configure("similar", background="#2A2217", foreground="#FAD7A0")
            self.tree.tag_configure("queued", background="#292514", foreground="#F9E79F")
            self.tree.tag_configure("unique", background=COLORS["bg_panel"], foreground=COLORS["text"])
            self.tree.tag_configure("cluster_open", background="#16241D", foreground="#A9DFBF")
            self.tree.tag_configure("audit_crit", background="#2B191E", foreground="#F5B7B1")
            self.tree.tag_configure("audit_warn", background="#2A2217", foreground="#FAD7A0")
            self.tree.tag_configure("audit_ok", background="#16241D", foreground="#A9DFBF")

            scrollbar = ctk.CTkScrollbar(table_container, orientation="vertical", command=self.tree.yview)
            self.tree.configure(yscrollcommand=scrollbar.set)
            self.tree.grid(row=0, column=0, sticky="nsew", padx=(6, 0), pady=6)
            scrollbar.grid(row=0, column=1, sticky="ns", padx=(0, 4), pady=6)
            self.tree.bind("<Double-1>", lambda _e: self.generate_seo_brief())

            brief_container = ctk.CTkFrame(
                workspace, fg_color=COLORS["bg_panel"], corner_radius=10, border_width=1, border_color=COLORS["border"]
            )
            brief_container.grid(row=4, column=0, sticky="nsew")
            brief_container.grid_columnconfigure(0, weight=1)
            brief_container.grid_rowconfigure(1, weight=1)

            brief_header = ctk.CTkFrame(brief_container, fg_color="transparent")
            brief_header.grid(row=0, column=0, sticky="ew", padx=14, pady=(8, 4))

            self.inspector_header_label = ctk.CTkLabel(
                brief_header, text="", font=("Segoe UI", 11, "bold"), text_color=COLORS["gold"]
            )
            self.inspector_header_label.pack(side="left")

            self.copy_brief_btn = ctk.CTkButton(
                brief_header,
                text="",
                width=155,
                height=26,
                font=("Segoe UI", 11, "bold"),
                fg_color=COLORS["bg_card"],
                hover_color="#2A2A35",
                text_color=COLORS["green"],
                command=self._copy_brief,
            )
            self.copy_brief_btn.pack(side="right")

            self.copy_prompt_btn = ctk.CTkButton(
                brief_header,
                text="Copy Antigravity Prompt",
                width=185,
                height=26,
                font=("Segoe UI", 11, "bold"),
                fg_color=COLORS["gold"],
                hover_color=COLORS["gold_hover"],
                text_color="#111114",
                command=self._copy_antigravity_prompt,
            )
            self.copy_prompt_btn.pack(side="right", padx=(0, 8))

            self.brief_textbox = ctk.CTkTextbox(
                brief_container,
                fg_color=COLORS["bg_main"],
                text_color=COLORS["text"],
                font=("Consolas", 11),
                border_width=1,
                border_color=COLORS["border"],
            )
            self.brief_textbox.grid(row=1, column=0, sticky="nsew", padx=14, pady=(4, 10))

        def _create_kpi_card(self, parent: Any, col: int, title: str, value: str, accent: str, total_cols: int):
            card = ctk.CTkFrame(
                parent, fg_color=COLORS["bg_panel"], corner_radius=10, border_width=1, border_color=COLORS["border"]
            )
            padx = (0, 8) if col < total_cols - 1 else (0, 0)
            card.grid(row=0, column=col, sticky="ew", padx=padx)
            title_lbl = ctk.CTkLabel(card, text=title, font=("Segoe UI", 10, "bold"), text_color=COLORS["text_muted"])
            title_lbl.pack(padx=12, pady=(8, 2), anchor="w")
            val_label = ctk.CTkLabel(card, text=value, font=("Segoe UI", 17, "bold"), text_color=accent)
            val_label.pack(padx=12, pady=(0, 8), anchor="w")
            return title_lbl, val_label

        def _on_profile_changed(self, profile_id: str) -> None:
            if self.ctrl.switch_profile(profile_id):
                self._refresh_site_badge()
                self._refresh_competitor_badge()
                self._refresh_all_tab_labels()
                self._apply_filter()

        def _on_lang_switch_click(self, selected_ui_code: str) -> None:
            ui_to_code = {"EN": "en", "UA": "uk", "HU": "hu"}
            new_lang = ui_to_code.get(selected_ui_code, "en")
            if new_lang != self.lang:
                self._apply_language(new_lang, initial=False)

        def _apply_language(self, new_lang: str, initial: bool = False) -> None:
            self.lang = self.ctrl.set_language(new_lang)
            tr = get_translations(self.lang)
            self.subtitle_label.configure(text=tr["subtitle"])
            self.site_header_label.configure(text=tr["site_header"])
            self.sync_site_btn.configure(text=tr["btn_sync_site"])
            self.local_folder_btn.configure(text=tr["btn_drafts"])
            self.audit_site_btn.configure(text=tr["btn_audit"])
            self.comp_header_label.configure(text=tr["comp_header"])
            self.scan_comp_btn.configure(text=tr["btn_scan_comp"])
            self.add_comp_btn.configure(text=tr["btn_add_sitemap"])
            self.seed_label.configure(text=tr["seed_label"])
            self.seed_entry.configure(placeholder_text=tr["seed_placeholder"])
            self.chk_google_box.configure(text=tr["chk_google"])
            self.chk_az_box.configure(text=tr["chk_az"])
            self.chk_pinterest_box.configure(text=tr["chk_pinterest"])
            self.chk_reddit_box.configure(text=tr["chk_reddit"])
            self.chk_trends_box.configure(text=tr["chk_trends"])
            self.chk_serp_box.configure(text=tr["chk_serp"])
            self.filter_title_label.configure(text=tr["filter_label"])
            self.filter_combo.configure(values=tr["filters"])
            self.filter_combo.set(tr["filters"][min(self.active_filter_idx, len(tr["filters"]) - 1)])
            self.scan_btn.configure(text=tr["btn_scan_trends"])
            self.queue_toggle_btn.configure(text=tr["btn_queue_toggle"])
            self.brief_btn.configure(text=tr["btn_brief"])
            self.auto_transit_btn.configure(text=tr["btn_auto_transit"])
            self.export_btn.configure(text=tr["btn_export"])
            self.open_web_btn.configure(text=tr["btn_open_web"])
            self.transit_header_label.configure(text=tr["transit_header"])
            self.kpi_total_title.configure(text=tr["kpi_total"])
            self.kpi_unique_title.configure(text=tr["kpi_unique"])
            self.kpi_queued_title.configure(text=tr["kpi_queued"])
            self.kpi_dups_title.configure(text=tr["kpi_dups"])
            self.kpi_clusters_title.configure(text=tr["kpi_clusters"])
            self.inspector_header_label.configure(text=tr["inspector_header"])
            self.copy_brief_btn.configure(text=tr["btn_copy"])

            if initial:
                self.status_label.configure(text=tr["status_ready"])
                self.brief_textbox.delete("1.0", tk.END)
                self.brief_textbox.insert("1.0", tr["welcome_text"])

            self._rebuild_transit_buttons()
            self._refresh_site_badge()
            self._refresh_competitor_badge()
            self._refresh_all_tab_labels()
            self._switch_tab(self.active_tab)

        def _rebuild_transit_buttons(self) -> None:
            for child in self.events_row.winfo_children():
                child.destroy()
            for ev in self.ctrl.upcoming_events:
                days = int(ev.get("days_away", 0))
                date_str = str(ev.get("date", ""))[5:].replace("-", ".")
                if days > 0:
                    timing_txt = t(self.lang, "timing_in_days", days=days, date=date_str)
                elif days == 0:
                    timing_txt = t(self.lang, "timing_today", date=date_str)
                else:
                    timing_txt = t(self.lang, "timing_now", date=date_str)
                is_hot = 0 <= days <= 24
                btn = ctk.CTkButton(
                    self.events_row,
                    text=f"{'🔥' if is_hot else '🌙'} {ev['title']} — {timing_txt}",
                    height=28,
                    font=("Segoe UI", 11, "bold" if is_hot else "normal"),
                    fg_color="#2B2414" if is_hot else COLORS["bg_card"],
                    hover_color="#382E18",
                    border_width=1,
                    border_color=COLORS["gold"] if is_hot else COLORS["border"],
                    text_color=COLORS["text"],
                    command=lambda s=ev["recommended_seed"]: self._launch_transit_seed(s),
                )
                btn.pack(side="left", padx=(0, 8))

        def _launch_transit_seed(self, seed: str) -> None:
            self.seed_entry.delete(0, tk.END)
            self.seed_entry.insert(0, seed)
            self.start_scan()

        def _refresh_site_badge(self) -> None:
            idx = self.ctrl.get_site_index()
            synced = idx["last_synced"] or t(self.lang, "cache_empty")
            color = COLORS["green"] if idx["count"] > 0 else COLORS["orange"]
            self.site_badge_label.configure(
                text=t(self.lang, "site_badge", count=idx["count"], synced=synced),
                text_color=color,
            )

        def _refresh_competitor_badge(self) -> None:
            sitemaps = self.ctrl.ctx.get_profile_competitors(self.ctrl.active_profile)
            domains = [urllib.parse.urlparse(u).netloc.replace("www.", "") for u in sitemaps]
            preview = ", ".join(domains[:2]) + (f" (+{len(domains) - 2})" if len(domains) > 2 else "")
            self.comp_badge_label.configure(
                text=t(self.lang, "comp_badge", count=len(domains), preview=preview or "none")
            )

        def _refresh_all_tab_labels(self) -> None:
            tr = get_translations(self.lang)
            unique_gaps = sum(1 for r in self.ctrl.competitor_records if r.get("status_code") == "unique")
            issues_cnt = sum(1 for r in self.ctrl.audit_records if r.get("sev_code") in ("crit", "warn"))
            kanban_cnt = len(self.ctrl.get_kanban_items())
            self.tab_trends_btn.configure(text=tr["tab_trends"].format(count=len(self.ctrl.trend_records)))
            self.tab_comp_btn.configure(text=tr["tab_comp"].format(count=unique_gaps))
            self.tab_clusters_btn.configure(text=tr["tab_clusters"].format(count=len(self.ctrl.cluster_records)))
            self.tab_queue_btn.configure(text=tr["tab_queue"].format(count=kanban_cnt))
            self.tab_audit_btn.configure(text=tr["tab_audit"].format(count=issues_cnt))

        def _switch_tab(self, tab_name: str) -> None:
            self.active_tab = tab_name
            active_style = {"fg_color": COLORS["gold"], "text_color": "#0F0F11", "border_width": 0}
            inactive_style = {
                "fg_color": COLORS["bg_card"],
                "text_color": COLORS["text"],
                "border_width": 1,
                "border_color": COLORS["border"],
            }
            self.tab_trends_btn.configure(**(active_style if tab_name == "trends" else inactive_style))
            self.tab_comp_btn.configure(**(active_style if tab_name == "competitors" else inactive_style))
            self.tab_clusters_btn.configure(**(active_style if tab_name == "clusters" else inactive_style))
            self.tab_queue_btn.configure(**(active_style if tab_name == "queue" else inactive_style))
            self.tab_audit_btn.configure(**(active_style if tab_name == "audit" else inactive_style))
            self._apply_filter()

        def _configure_columns(self, mode: str) -> None:
            tr = get_translations(self.lang)
            specs = {
                "topics": (tr["cols_topics"], ["score", "site_status", "trend_tag", "topic", "matched_article", "source", "intent"], [72, 135, 155, 305, 210, 130, 145], ["center", "center", "center", "w", "w", "center", "center"]),
                "clusters": (tr["cols_clusters"], ["avg_score", "coverage_pct", "unique_count", "cluster_name", "pillar_topic", "total_topics", "existing_count"], [75, 125, 125, 220, 330, 100, 100], ["center", "center", "center", "w", "w", "center", "center"]),
                "queue": (tr["cols_queue"], ["opportunity_score", "status", "updated_at", "primary_keyword", "live_url", "source", "trend_tag"], [75, 145, 130, 315, 225, 115, 145], ["center", "center", "center", "w", "w", "center", "center"]),
                "audit": (tr["cols_audit"], ["severity", "issue_type", "inbound_links", "page_title", "url", "details", "fix_hint"], [105, 165, 90, 230, 210, 200, 175], ["center", "w", "center", "w", "w", "w", "w"]),
            }
            cols, keys, widths, anchors = specs[mode]
            for i in range(7):
                col_id = f"col{i + 1}"
                self.tree.heading(col_id, text=cols[i], command=lambda k=keys[i]: self._sort_by(k))
                self.tree.column(col_id, width=widths[i], anchor=anchors[i])

        def _on_filter_selected(self, chosen_text: str) -> None:
            filters_list = get_translations(self.lang)["filters"]
            self.active_filter_idx = filters_list.index(chosen_text) if chosen_text in filters_list else 0
            self._apply_filter()

        def _apply_filter(self) -> None:
            for row in self.tree.get_children():
                self.tree.delete(row)

            if self.active_tab == "clusters":
                self._configure_columns("clusters")
                self.displayed_rows = list(self.ctrl.cluster_records)
                for idx, cl in enumerate(self.displayed_rows):
                    tag = "cluster_open" if cl["unique_count"] > 0 else "duplicate"
                    self.tree.insert(
                        "", "end", iid=str(idx), tags=(tag,),
                        values=(f"{cl['avg_score']} / 100", f"{cl['coverage_pct']}%", f"🟢 +{cl['unique_count']}", cl["cluster_name"], cl["pillar_topic"], str(cl["total_topics"]), str(cl["existing_count"])),
                    )
            elif self.active_tab == "queue":
                self._configure_columns("queue")
                self.displayed_rows = self.ctrl.get_kanban_items()
                for idx, item in enumerate(self.displayed_rows):
                    is_pub = item.get("status") == "published"
                    tag = "cluster_open" if is_pub else "queued"
                    updated_str = datetime.fromtimestamp(float(item.get("updated_at") or 0)).strftime("%Y-%m-%d %H:%M") if item.get("updated_at") else "—"
                    self.tree.insert(
                        "", "end", iid=str(idx), tags=(tag,),
                        values=(
                            f"{int(round(float(item.get('opportunity_score') or 0)))} / 100",
                            t(self.lang, "q_live", sim=100) if is_pub else t(self.lang, "q_wip", stage=str(item.get("status", "planned")).title()),
                            updated_str,
                            item.get("primary_keyword", ""),
                            item.get("live_url") or item.get("suggested_slug") or t(self.lang, "q_wait"),
                            item.get("source", "Manual"),
                            item.get("trend_tag") or item.get("notes") or "—",
                        ),
                    )
            elif self.active_tab == "audit":
                self._configure_columns("audit")
                self.displayed_rows = list(self.ctrl.audit_records)
                for idx, item in enumerate(self.displayed_rows):
                    sev_code = item.get("sev_code", "ok")
                    tag = "audit_crit" if sev_code == "crit" else ("audit_warn" if sev_code == "warn" else "audit_ok")
                    self.tree.insert(
                        "", "end", iid=str(idx), tags=(tag,),
                        values=(item.get("severity", ""), item.get("issue_type", ""), str(item.get("inbound_links", 0)), item.get("page_title", ""), item.get("url", ""), item.get("details", ""), item.get("fix_hint", "")),
                    )
            else:
                self._configure_columns("topics")
                src = self.ctrl.trend_records if self.active_tab == "trends" else self.ctrl.competitor_records
                self.displayed_rows = self.ctrl.filter_topic_rows(src, self.active_filter_idx)
                for idx, rec in enumerate(self.displayed_rows):
                    tag = rec.get("status_code", "unique")
                    self.tree.insert(
                        "", "end", iid=str(idx), tags=(tag,),
                        values=(f"{rec['score']} / 100", rec.get("site_status", ""), rec.get("trend_tag", "🌲 Evergreen"), rec["topic"], rec.get("matched_article", "—"), rec.get("source", ""), rec.get("intent", "")),
                    )

            self._update_kpis()

        def _update_kpis(self) -> None:
            self.kpi_queued.configure(text=str(len(self.ctrl.get_kanban_items())))
            self.kpi_clusters.configure(text=str(len(self.ctrl.cluster_records)))
            total = len(self.displayed_rows)
            self.kpi_total.configure(text=str(total))
            if self.active_tab == "audit":
                self.kpi_unique.configure(text=str(sum(1 for r in self.displayed_rows if r.get("sev_code") == "ok")))
                self.kpi_dups.configure(text=str(sum(1 for r in self.displayed_rows if r.get("sev_code") in ("crit", "warn"))))
            elif self.active_tab == "clusters":
                self.kpi_unique.configure(text=str(sum(int(c.get("unique_count", 0)) for c in self.displayed_rows)))
                self.kpi_dups.configure(text=str(sum(int(c.get("existing_count", 0)) for c in self.displayed_rows)))
            elif self.active_tab == "queue":
                pub = sum(1 for r in self.displayed_rows if r.get("status") == "published")
                self.kpi_unique.configure(text=str(total - pub))
                self.kpi_dups.configure(text=str(pub))
            else:
                self.kpi_unique.configure(text=str(sum(1 for r in self.displayed_rows if r.get("status_code") == "unique")))
                self.kpi_dups.configure(text=str(sum(1 for r in self.displayed_rows if r.get("status_code") in ("duplicate", "similar"))))

        def _sort_by(self, col: str) -> None:
            if not self.displayed_rows:
                return
            self.sort_reverse = not self.sort_reverse
            self.displayed_rows.sort(
                key=lambda row: (0, row.get(col, 0)) if isinstance(row.get(col), (int, float)) else (1, str(row.get(col, "")).lower()),
                reverse=self.sort_reverse,
            )
            self._apply_filter()

        def start_scan(self) -> None:
            if self.is_scanning:
                return
            seed = self.seed_entry.get().strip()
            if not seed:
                messagebox.showwarning(t(self.lang, "msg_warn"), t(self.lang, "msg_enter_seed"))
                return
            if not (self.var_google.get() or self.var_pinterest.get() or self.var_reddit.get()):
                messagebox.showwarning(t(self.lang, "msg_warn"), t(self.lang, "msg_select_src"))
                return
            self.is_scanning = True
            self.scan_btn.configure(state="disabled", text=t(self.lang, "btn_scanning"))
            self.progress_bar.set(0.25)

            def worker() -> None:
                try:
                    res = self.ctrl.ctx.run_unified_research(
                        profile=self.ctrl.active_profile,
                        seeds=[s.strip() for s in seed.split(",") if s.strip()],
                        deep_mode=self.var_deep_az.get(),
                        run_trends=self.var_trends.get(),
                        run_serp=self.var_serp.get(),
                        use_google=self.var_google.get(),
                        use_pinterest=self.var_pinterest.get(),
                        use_reddit=self.var_reddit.get(),
                        ui_lang=self.lang,
                    )
                    self.ctrl.trend_records = list(res.get("trend_topics") or [])
                    self.ctrl.cluster_records = list(res.get("hub_clusters") or [])
                    self.after(0, lambda: self._finish_scan(len(self.ctrl.trend_records)))
                except Exception as exc:
                    self.after(0, lambda: self._finish_scan_error(str(exc)))

            threading.Thread(target=worker, daemon=True).start()

        def _finish_scan(self, count: int) -> None:
            self.is_scanning = False
            self.scan_btn.configure(state="normal", text=t(self.lang, "btn_scan_trends"))
            self.progress_bar.set(1.0)
            self._refresh_all_tab_labels()
            self._switch_tab("trends")
            self.status_label.configure(text=f"Done ({datetime.now().strftime('%H:%M:%S')}): {count} topics.")

        def _finish_scan_error(self, err: str) -> None:
            self.is_scanning = False
            self.scan_btn.configure(state="normal", text=t(self.lang, "btn_scan_trends"))
            self.progress_bar.set(0)
            self.status_label.configure(text=f"Error: {err}")

        def manual_sync_site(self) -> None:
            if self.is_scanning:
                return
            self.sync_site_btn.configure(state="disabled", text=t(self.lang, "btn_syncing"))
            self.progress_bar.set(0.15)

            def worker() -> None:
                def cb(msg: str, val: float) -> None:
                    self.after(0, lambda: self.status_label.configure(text=msg))
                    self.after(0, lambda: self.progress_bar.set(val))

                res = self.ctrl.ctx.run_site_sync(self.ctrl.active_profile, ui_lang=self.lang, progress_cb=cb)
                self.ctrl.relocalize_records()
                self.after(0, lambda: self._finish_sync(res["site_index"]["count"], res["release_sync"]["published_detected"]))

            threading.Thread(target=worker, daemon=True).start()

        def _finish_sync(self, count: int, promoted: int) -> None:
            self.sync_site_btn.configure(state="normal", text=t(self.lang, "btn_sync_site"))
            self._refresh_site_badge()
            self._refresh_all_tab_labels()
            self._apply_filter()
            self.status_label.configure(text=f"Synced {count} articles · Auto-published: {promoted}")

        def select_local_drafts_folder(self) -> None:
            folder = filedialog.askdirectory(title="Select local articles / drafts folder")
            if not folder:
                return
            res = self.ctrl.ctx.run_site_sync(self.ctrl.active_profile, local_folder=folder, ui_lang=self.lang)
            self.ctrl.relocalize_records()
            self._refresh_site_badge()
            self._refresh_all_tab_labels()
            self._apply_filter()
            self.status_label.configure(text=f"Indexed {res['site_index']['count']} live + local files.")

        def start_site_audit(self) -> None:
            if self.is_scanning:
                return
            self.is_scanning = True
            self.audit_site_btn.configure(state="disabled", text=t(self.lang, "btn_auditing"))
            self.progress_bar.set(0.1)

            def worker() -> None:
                def cb(msg: str, val: float) -> None:
                    self.after(0, lambda: self.status_label.configure(text=msg))
                    self.after(0, lambda: self.progress_bar.set(val))

                report = self.ctrl.ctx.run_site_health_audit(self.ctrl.active_profile, progress_cb=cb)
                self.ctrl.audit_records = list(report.get("rows") or [])
                self.after(0, lambda: self._finish_audit(report))

            threading.Thread(target=worker, daemon=True).start()

        def _finish_audit(self, report: dict[str, Any]) -> None:
            self.is_scanning = False
            self.audit_site_btn.configure(state="normal", text=t(self.lang, "btn_audit"))
            self.progress_bar.set(1.0)
            self._refresh_all_tab_labels()
            self._switch_tab("audit")
            self.status_label.configure(
                text=f"Audit done: {report.get('pages_audited', 0)} pages · Health {report.get('health_score', 0)}/100"
            )

        def add_competitor_dialog(self) -> None:
            url = simpledialog.askstring(
                t(self.lang, "dlg_add_comp_title"), t(self.lang, "dlg_add_comp_msg"), parent=self
            )
            if url:
                added, norm, _ = self.ctrl.ctx.add_profile_competitor(self.ctrl.active_profile["id"], url)
                if added:
                    self._refresh_competitor_badge()
                    self.status_label.configure(text=f"+ Sitemap: {norm}")

        def start_competitor_scan(self) -> None:
            if self.is_scanning:
                return
            self.is_scanning = True
            self.scan_comp_btn.configure(state="disabled", text=t(self.lang, "btn_scanning_short"))
            self.progress_bar.set(0.1)
            raw_seed = self.seed_entry.get().strip()
            kw_filter = "" if raw_seed.lower() == "mercury retrograde" else raw_seed

            def worker() -> None:
                def cb(msg: str, val: float) -> None:
                    self.after(0, lambda: self.status_label.configure(text=msg))
                    self.after(0, lambda: self.progress_bar.set(val))

                rep = self.ctrl.ctx.run_competitor_gap_scan(
                    self.ctrl.active_profile, keyword_filter=kw_filter, ui_lang=self.lang, progress_cb=cb
                )
                self.ctrl.competitor_records = list(rep.get("items") or [])
                self.ctrl.rebuild_hub_clusters()
                self.after(0, lambda: self._finish_comp(rep))

            threading.Thread(target=worker, daemon=True).start()

        def _finish_comp(self, rep: dict[str, Any]) -> None:
            self.is_scanning = False
            self.scan_comp_btn.configure(state="normal", text=t(self.lang, "btn_scan_comp"))
            self.progress_bar.set(1.0)
            self._refresh_all_tab_labels()
            self._switch_tab("competitors")
            self.status_label.configure(text=f"Competitor scan: {rep.get('unique_gap_count', 0)} unique gaps.")

        def toggle_selected_work_queue(self) -> None:
            selected = self.tree.selection()
            if not selected:
                messagebox.showinfo(t(self.lang, "msg_info"), t(self.lang, "msg_select_row"))
                return
            if self.active_tab in ("clusters", "audit"):
                messagebox.showinfo(t(self.lang, "msg_info"), t(self.lang, "msg_queue_tab_only"))
                return
            row_obj = self.displayed_rows[int(selected[0])]
            action = self.ctrl.toggle_kanban_topic(row_obj)
            self._refresh_all_tab_labels()
            self._apply_filter()
            topic_name = row_obj.get("topic") or row_obj.get("primary_keyword") or ""
            self.status_label.configure(text=f"{'📌 +' if action == 'added' else '🗑️ -'} {topic_name}")

        def trigger_auto_transit_briefs(self) -> None:
            summary = auto_draft_upcoming_transit_briefs(self.ctrl.active_profile, self.ctrl.ctx.db)
            self._refresh_all_tab_labels()
            self._apply_filter()
            self.status_label.configure(
                text=f"Auto-drafted {summary['drafted_count']} transit brief(s) into Kanban!"
            )

        def generate_seo_brief(self) -> None:
            selected = self.tree.selection()
            if not selected:
                if not self.displayed_rows:
                    messagebox.showinfo(t(self.lang, "msg_info"), t(self.lang, "msg_scan_first"))
                    return
                row_obj = self.displayed_rows[0]
            else:
                row_obj = self.displayed_rows[int(selected[0])]

            self.brief_textbox.delete("1.0", tk.END)
            self.brief_textbox.insert("1.0", "Generating LLM SEO Brief + Validated JSON-LD...")
            tab_snapshot = self.active_tab
            run_serp = self.var_serp.get()

            def worker() -> None:
                text = self.ctrl.format_inspector_brief(tab_snapshot, row_obj, run_live_serp=run_serp)
                self.after(0, lambda: self._set_brief_text(text))

            threading.Thread(target=worker, daemon=True).start()

        def _set_brief_text(self, text: str) -> None:
            self.brief_textbox.delete("1.0", tk.END)
            self.brief_textbox.insert("1.0", text)

        def _copy_brief(self) -> None:
            text = self.brief_textbox.get("1.0", tk.END).strip()
            if text:
                self.clipboard_clear()
                self.clipboard_append(text)
                self.status_label.configure(text=t(self.lang, "copied_msg"))

        def _copy_antigravity_prompt(self) -> None:
            prompt = (self.ctrl.last_antigravity_prompt or "").strip()
            if not prompt:
                prompt = self.brief_textbox.get("1.0", tk.END).strip()
            if prompt:
                self.clipboard_clear()
                self.clipboard_append(prompt)
                self.status_label.configure(text="Copied Antigravity Prompt to clipboard!")

        def export_csv(self) -> None:
            if not self.displayed_rows:
                messagebox.showwarning(t(self.lang, "msg_no_data"), t(self.lang, "msg_no_export"))
                return
            kind_map = {"clusters": "hub_clusters", "queue": "kanban", "audit": "audit", "competitors": "competitors", "trends": "trends"}
            kind = kind_map.get(self.active_tab, "trends")
            path = filedialog.asksaveasfilename(
                defaultextension=".csv",
                filetypes=[("CSV files", "*.csv")],
                initialfile=f"seo_compass_{kind}_{datetime.now().strftime('%Y%m%d_%H%M')}.csv",
            )
            if not path:
                return
            csv_text = self.ctrl.ctx.db.export_csv_rows(kind, self.displayed_rows, delimiter=";")
            Path(path).write_text(csv_text, encoding="utf-8")
            self.status_label.configure(text=t(self.lang, "saved_msg", name=Path(path).name))

        def open_web_dashboard(self) -> None:
            from http.server import ThreadingHTTPServer

            if not self._web_server_started:
                handler_cls = create_handler(self.ctrl.ctx)
                try:
                    httpd = ThreadingHTTPServer(("127.0.0.1", self.web_port), handler_cls)
                    threading.Thread(target=httpd.serve_forever, daemon=True).start()
                    self._web_server_started = True
                except OSError:
                    self._web_server_started = True
            webbrowser.open(f"http://127.0.0.1:{self.web_port}")

    signal.signal(signal.SIGINT, lambda *_: os._exit(0))
    app = SEOCompassDesktopApp()
    try:
        app.mainloop()
    except KeyboardInterrupt:
        app.on_closing()
    return 0
