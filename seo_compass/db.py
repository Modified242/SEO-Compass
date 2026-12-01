"""SQLite persistence for HTTP caching, Kanban editorial tracking, and imported metrics."""

from __future__ import annotations

import csv
import io
import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any


class CompassDB:
    """Thread-safe SQLite storage for cache, Kanban items, and external keyword metrics."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS http_cache (
                    cache_key TEXT PRIMARY KEY,
                    namespace TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    expires_at REAL NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_cache_expires ON http_cache(expires_at);

                CREATE TABLE IF NOT EXISTS kanban_items (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    profile_id TEXT NOT NULL,
                    primary_keyword TEXT NOT NULL,
                    cluster_title TEXT NOT NULL,
                    angle_key TEXT NOT NULL,
                    fingerprint TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'idea',
                    suggested_slug TEXT DEFAULT '',
                    supporting_json TEXT DEFAULT '[]',
                    opportunity_score REAL DEFAULT 0,
                    notes TEXT DEFAULT '',
                    brief_markdown TEXT DEFAULT '',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    UNIQUE(profile_id, primary_keyword)
                );

                CREATE INDEX IF NOT EXISTS idx_kanban_profile ON kanban_items(profile_id);

                CREATE TABLE IF NOT EXISTS imported_metrics (
                    keyword TEXT PRIMARY KEY,
                    volume TEXT DEFAULT '',
                    kd TEXT DEFAULT '',
                    cpc TEXT DEFAULT '',
                    source TEXT DEFAULT 'csv',
                    updated_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS search_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    profile_id TEXT NOT NULL,
                    seed_query TEXT NOT NULL,
                    cluster_count INTEGER NOT NULL DEFAULT 0,
                    results_json TEXT NOT NULL,
                    created_at REAL NOT NULL
                );
                """
            )

    # ---------------- Cache ----------------

    def get_cache(self, cache_key: str) -> Any | None:
        now = time.time()
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT payload_json, expires_at FROM http_cache WHERE cache_key = ?",
                (cache_key,),
            ).fetchone()
            if not row:
                return None
            if row["expires_at"] < now:
                conn.execute("DELETE FROM http_cache WHERE cache_key = ?", (cache_key,))
                return None
            try:
                return json.loads(row["payload_json"])
            except json.JSONDecodeError:
                return None

    def set_cache(self, cache_key: str, namespace: str, payload: Any, ttl_seconds: int = 86400) -> None:
        now = time.time()
        expires = now + max(60, ttl_seconds)
        serialized = json.dumps(payload, ensure_ascii=False)
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO http_cache (cache_key, namespace, payload_json, created_at, expires_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    namespace = excluded.namespace,
                    payload_json = excluded.payload_json,
                    created_at = excluded.created_at,
                    expires_at = excluded.expires_at
                """,
                (cache_key, namespace, serialized, now, expires),
            )

    def clear_cache(self, namespace: str | None = None) -> int:
        with self._lock, self._connect() as conn:
            if namespace:
                cur = conn.execute("DELETE FROM http_cache WHERE namespace = ?", (namespace,))
            else:
                cur = conn.execute("DELETE FROM http_cache")
            return cur.rowcount

    # ---------------- Kanban ----------------

    def list_kanban(self, profile_id: str) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM kanban_items
                WHERE profile_id = ?
                ORDER BY updated_at DESC
                """,
                (profile_id,),
            ).fetchall()
        items: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            try:
                d["supporting_keywords"] = json.loads(d.pop("supporting_json", "[]"))
            except json.JSONDecodeError:
                d["supporting_keywords"] = []
            items.append(d)
        return items

    def upsert_kanban_item(self, profile_id: str, data: dict[str, Any]) -> dict[str, Any]:
        now = time.time()
        primary_kw = str(data.get("primary_keyword", "")).strip().lower()
        if not primary_kw:
            raise ValueError("primary_keyword is required")

        cluster_title = str(data.get("cluster_title") or primary_kw.title()).strip()
        angle_key = str(data.get("angle_key") or "general").strip()
        fingerprint = str(data.get("fingerprint") or f"kw:{primary_kw}").strip()
        status = str(data.get("status") or "idea").strip().lower()
        if status not in {"idea", "planned", "drafting", "published"}:
            status = "idea"
        suggested_slug = str(data.get("suggested_slug") or "").strip()
        supporting = data.get("supporting_keywords") or []
        supporting_json = json.dumps(supporting, ensure_ascii=False)
        opp_score = float(data.get("opportunity_score") or 0.0)
        notes = str(data.get("notes") or "")
        brief_md = str(data.get("brief_markdown") or "")

        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO kanban_items (
                    profile_id, primary_keyword, cluster_title, angle_key, fingerprint,
                    status, suggested_slug, supporting_json, opportunity_score,
                    notes, brief_markdown, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(profile_id, primary_keyword) DO UPDATE SET
                    cluster_title = excluded.cluster_title,
                    angle_key = excluded.angle_key,
                    fingerprint = excluded.fingerprint,
                    status = excluded.status,
                    suggested_slug = CASE WHEN excluded.suggested_slug != '' THEN excluded.suggested_slug ELSE kanban_items.suggested_slug END,
                    supporting_json = excluded.supporting_json,
                    opportunity_score = CASE WHEN excluded.opportunity_score > 0 THEN excluded.opportunity_score ELSE kanban_items.opportunity_score END,
                    notes = CASE WHEN excluded.notes != '' THEN excluded.notes ELSE kanban_items.notes END,
                    brief_markdown = CASE WHEN excluded.brief_markdown != '' THEN excluded.brief_markdown ELSE kanban_items.brief_markdown END,
                    updated_at = excluded.updated_at
                """,
                (
                    profile_id,
                    primary_kw,
                    cluster_title,
                    angle_key,
                    fingerprint,
                    status,
                    suggested_slug,
                    supporting_json,
                    opp_score,
                    notes,
                    brief_md,
                    now,
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM kanban_items WHERE profile_id = ? AND primary_keyword = ?",
                (profile_id, primary_kw),
            ).fetchone()
        res = dict(row)
        res["supporting_keywords"] = json.loads(res.pop("supporting_json", "[]"))
        return res

    def update_kanban_status(self, item_id: int, status: str, notes: str | None = None) -> dict[str, Any] | None:
        if status not in {"idea", "planned", "drafting", "published"}:
            raise ValueError(f"Invalid status: {status}")
        now = time.time()
        with self._lock, self._connect() as conn:
            if notes is not None:
                conn.execute(
                    "UPDATE kanban_items SET status = ?, notes = ?, updated_at = ? WHERE id = ?",
                    (status, notes, now, item_id),
                )
            else:
                conn.execute(
                    "UPDATE kanban_items SET status = ?, updated_at = ? WHERE id = ?",
                    (status, now, item_id),
                )
            row = conn.execute("SELECT * FROM kanban_items WHERE id = ?", (item_id,)).fetchone()
        if not row:
            return None
        res = dict(row)
        res["supporting_keywords"] = json.loads(res.pop("supporting_json", "[]"))
        return res

    def delete_kanban_item(self, item_id: int) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM kanban_items WHERE id = ?", (item_id,))
            return cur.rowcount > 0

    # ---------------- External CSV Metrics ----------------

    def import_csv_text(self, csv_text: str, source_label: str = "csv") -> int:
        """Import keyword metrics from Google Keyword Planner, Ahrefs, or Semrush CSV exports."""
        cleaned = csv_text.lstrip("\ufeff").strip()
        if not cleaned:
            return 0

        lines = cleaned.splitlines()
        # Google Keyword Planner CSVs sometimes have 2 metadata header lines before the actual table
        header_idx = 0
        for idx, line in enumerate(lines[:10]):
            low = line.lower()
            if "keyword" in low or "kulcssz" in low or "query" in low:
                header_idx = idx
                break

        sample = "\n".join(lines[header_idx : header_idx + 5])
        delimiter = "\t" if "\t" in sample and sample.count("\t") >= sample.count(",") else ","
        reader = csv.DictReader(io.StringIO("\n".join(lines[header_idx:])), delimiter=delimiter)

        now = time.time()
        imported = 0
        with self._lock, self._connect() as conn:
            for row in reader:
                if not row:
                    continue
                norm = {str(k or "").strip().lower(): str(v or "").strip() for k, v in row.items()}
                kw = (
                    norm.get("keyword")
                    or norm.get("keywords")
                    or norm.get("top queries")
                    or norm.get("query")
                    or norm.get("kulcsszó")
                    or ""
                ).strip().lower()
                if not kw:
                    continue
                vol = (
                    norm.get("avg. monthly searches")
                    or norm.get("search volume")
                    or norm.get("volume")
                    or norm.get("impressions")
                    or norm.get("átlagos havi keresések száma")
                    or ""
                )
                kd = (
                    norm.get("keyword difficulty")
                    or norm.get("kd")
                    or norm.get("kd %")
                    or norm.get("difficulty")
                    or norm.get("competition")
                    or ""
                )
                cpc = norm.get("cpc") or norm.get("cpc (usd)") or norm.get("top of page bid (high range)") or ""
                conn.execute(
                    """
                    INSERT INTO imported_metrics (keyword, volume, kd, cpc, source, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(keyword) DO UPDATE SET
                        volume = CASE WHEN excluded.volume != '' THEN excluded.volume ELSE imported_metrics.volume END,
                        kd = CASE WHEN excluded.kd != '' THEN excluded.kd ELSE imported_metrics.kd END,
                        cpc = CASE WHEN excluded.cpc != '' THEN excluded.cpc ELSE imported_metrics.cpc END,
                        source = excluded.source,
                        updated_at = excluded.updated_at
                    """,
                    (kw, vol, kd, cpc, source_label, now),
                )
                imported += 1
        return imported

    def get_imported_metrics_map(self, keywords: list[str]) -> dict[str, dict[str, str]]:
        if not keywords:
            return {}
        unique = list({k.strip().lower() for k in keywords if k.strip()})
        placeholders = ",".join("?" for _ in unique)
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                f"SELECT keyword, volume, kd, cpc, source FROM imported_metrics WHERE keyword IN ({placeholders})",
                unique,
            ).fetchall()
        return {
            r["keyword"]: {
                "volume": r["volume"],
                "kd": r["kd"],
                "cpc": r["cpc"],
                "source": r["source"],
            }
            for r in rows
        }

    # ---------------- Search History ----------------

    def save_search_history(self, profile_id: str, seed_query: str, clusters: list[dict[str, Any]]) -> None:
        now = time.time()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO search_history (profile_id, seed_query, cluster_count, results_json, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (profile_id, seed_query, len(clusters), json.dumps(clusters, ensure_ascii=False), now),
            )
            # Keep most recent 25 searches per profile
            conn.execute(
                """
                DELETE FROM search_history
                WHERE profile_id = ? AND id NOT IN (
                    SELECT id FROM search_history WHERE profile_id = ? ORDER BY created_at DESC LIMIT 25
                )
                """,
                (profile_id, profile_id),
            )

    def list_recent_searches(self, profile_id: str, limit: int = 8) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, profile_id, seed_query, cluster_count, created_at
                FROM search_history
                WHERE profile_id = ?
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (profile_id, limit),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_search_by_id(self, search_id: int) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM search_history WHERE id = ?",
                (search_id,),
            ).fetchone()
        if not row:
            return None
        d = dict(row)
        d["clusters"] = json.loads(d.pop("results_json", "[]"))
        return d
