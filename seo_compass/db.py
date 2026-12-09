"""Database & Edge Storage Abstraction Layer (SQLite, Cloudflare D1, Workers KV).

Architecture:
- `StorageBackend` Protocol decouples all business logic from raw SQLite queries.
- `SQLiteStorageBackend` provides WAL-mode thread-safe local persistence fronted by an
  in-memory LRU hot cache + Stale-While-Error recovery (`allow_stale=True`).
- `CloudflareD1Adapter` & `CloudflareKVAdapter` enable direct edge deployment or
  one-click migration exports (`export_d1_sql()` and `export_kv_json()`).
"""

from __future__ import annotations

import csv
import io
import json
import sqlite3
import threading
import time
import urllib.request
from collections import OrderedDict
from pathlib import Path
from typing import Any, Protocol


class _LRUCache:
    """Thread-safe in-memory hot cache reducing redundant SQLite / KV reads."""

    def __init__(self, capacity: int = 512) -> None:
        self.capacity = max(32, capacity)
        self._store: OrderedDict[str, tuple[float, Any]] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: str, allow_stale: bool = False) -> tuple[bool, Any]:
        now = time.time()
        with self._lock:
            entry = self._store.get(key)
            if entry is None:
                return False, None
            expires_at, val = entry
            if expires_at < now and not allow_stale:
                return False, None
            self._store.move_to_end(key)
            return True, val

    def set(self, key: str, value: Any, expires_at: float) -> None:
        with self._lock:
            self._store[key] = (expires_at, value)
            self._store.move_to_end(key)
            while len(self._store) > self.capacity:
                self._store.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._store.clear()


class StorageBackend(Protocol):
    """Dialect-neutral storage contract for local SQLite, Cloudflare D1, or KV stores."""

    def get_cache(self, cache_key: str, allow_stale: bool = False) -> Any | None: ...
    def set_cache(self, cache_key: str, namespace: str, payload: Any, ttl_seconds: int = 86400) -> None: ...
    def clear_cache(self, namespace: str | None = None) -> int: ...
    def list_kanban(self, profile_id: str) -> list[dict[str, Any]]: ...
    def upsert_kanban_item(self, profile_id: str, data: dict[str, Any]) -> dict[str, Any]: ...
    def update_kanban_status(
        self, item_id: int, status: str, notes: str | None = None, live_url: str | None = None
    ) -> dict[str, Any] | None: ...
    def delete_kanban_item(self, item_id: int) -> bool: ...
    def get_pref(self, key: str, default: str = "") -> str: ...
    def set_pref(self, key: str, value: str) -> None: ...
    def list_competitors(self, profile_id: str) -> list[str]: ...
    def add_competitor(self, profile_id: str, sitemap_url: str) -> bool: ...
    def remove_competitor(self, profile_id: str, sitemap_url: str) -> bool: ...
    def upsert_imported_metrics(self, rows: list[tuple[str, str, str, str, str, float]]) -> int: ...
    def get_imported_metrics_map(self, keywords: list[str]) -> dict[str, dict[str, str]]: ...
    def save_search_history(self, profile_id: str, seed_query: str, clusters: list[dict[str, Any]]) -> None: ...
    def list_recent_searches(self, profile_id: str, limit: int = 8) -> list[dict[str, Any]]: ...
    def get_search_by_id(self, search_id: int) -> dict[str, Any] | None: ...
    def export_d1_sql(self) -> str: ...
    def export_kv_json(self) -> list[dict[str, Any]]: ...


SCHEMA_DDL = """
CREATE TABLE IF NOT EXISTS http_cache (
    cache_key TEXT PRIMARY KEY,
    namespace TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_cache_expires ON http_cache(expires_at);
CREATE INDEX IF NOT EXISTS idx_cache_ns ON http_cache(namespace);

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
    live_url TEXT DEFAULT '',
    source TEXT DEFAULT 'Manual',
    trend_tag TEXT DEFAULT '',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    UNIQUE(profile_id, primary_keyword)
);

CREATE INDEX IF NOT EXISTS idx_kanban_profile ON kanban_items(profile_id);

CREATE TABLE IF NOT EXISTS competitor_sitemaps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id TEXT NOT NULL,
    sitemap_url TEXT NOT NULL,
    created_at REAL NOT NULL,
    UNIQUE(profile_id, sitemap_url)
);

CREATE TABLE IF NOT EXISTS app_prefs (
    pref_key TEXT PRIMARY KEY,
    pref_value TEXT NOT NULL,
    updated_at REAL NOT NULL
);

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


class SQLiteStorageBackend:
    """Thread-safe local SQLite storage with hot LRU cache and D1/KV edge export capabilities."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._lru = _LRUCache(capacity=512)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("PRAGMA journal_mode=WAL;")
                conn.executescript(SCHEMA_DDL)
                # Safe non-destructive migration for existing v2 SQLite databases
                cols = {str(r["name"]) for r in conn.execute("PRAGMA table_info(kanban_items)").fetchall()}
                if "live_url" not in cols:
                    conn.execute("ALTER TABLE kanban_items ADD COLUMN live_url TEXT DEFAULT ''")
                if "source" not in cols:
                    conn.execute("ALTER TABLE kanban_items ADD COLUMN source TEXT DEFAULT 'Manual'")
                if "trend_tag" not in cols:
                    conn.execute("ALTER TABLE kanban_items ADD COLUMN trend_tag TEXT DEFAULT ''")
                conn.commit()
            finally:
                conn.close()

    def get_cache(self, cache_key: str, allow_stale: bool = False) -> Any | None:
        hit, mem_val = self._lru.get(cache_key, allow_stale=allow_stale)
        if hit:
            return json.loads(json.dumps(mem_val))

        now = time.time()
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT payload_json, expires_at FROM http_cache WHERE cache_key = ?",
                    (cache_key,),
                ).fetchone()
                if not row:
                    return None
                expires_at = float(row["expires_at"])
                if expires_at < now and not allow_stale:
                    return None
                val = json.loads(row["payload_json"])
                self._lru.set(cache_key, val, expires_at)
                return val
            except json.JSONDecodeError:
                return None
            finally:
                conn.close()

    def set_cache(self, cache_key: str, namespace: str, payload: Any, ttl_seconds: int = 86400) -> None:
        now = time.time()
        expires = now + max(60, ttl_seconds)
        serialized = json.dumps(payload, ensure_ascii=False)
        self._lru.set(cache_key, json.loads(serialized), expires)
        with self._lock:
            conn = self._connect()
            try:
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
                conn.commit()
            finally:
                conn.close()

    def clear_cache(self, namespace: str | None = None) -> int:
        self._lru.clear()
        with self._lock:
            conn = self._connect()
            try:
                if namespace:
                    cur = conn.execute("DELETE FROM http_cache WHERE namespace = ?", (namespace,))
                else:
                    cur = conn.execute("DELETE FROM http_cache")
                conn.commit()
                return int(cur.rowcount)
            finally:
                conn.close()

    def list_kanban(self, profile_id: str) -> list[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT * FROM kanban_items WHERE profile_id = ? ORDER BY updated_at DESC",
                    (profile_id,),
                ).fetchall()
            finally:
                conn.close()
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
        supporting_json = json.dumps(data.get("supporting_keywords") or [], ensure_ascii=False)
        opp_score = float(data.get("opportunity_score") or 0.0)
        notes = str(data.get("notes") or "")
        brief_md = str(data.get("brief_markdown") or "")
        live_url = str(data.get("live_url") or "")
        source = str(data.get("source") or "Manual")
        trend_tag = str(data.get("trend_tag") or "")

        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO kanban_items (
                        profile_id, primary_keyword, cluster_title, angle_key, fingerprint,
                        status, suggested_slug, supporting_json, opportunity_score,
                        notes, brief_markdown, live_url, source, trend_tag, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                        live_url = CASE WHEN excluded.live_url != '' THEN excluded.live_url ELSE kanban_items.live_url END,
                        source = CASE WHEN excluded.source != '' AND excluded.source != 'Manual' THEN excluded.source ELSE kanban_items.source END,
                        trend_tag = CASE WHEN excluded.trend_tag != '' THEN excluded.trend_tag ELSE kanban_items.trend_tag END,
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
                        live_url,
                        source,
                        trend_tag,
                        now,
                        now,
                    ),
                )
                conn.commit()
                row = conn.execute(
                    "SELECT * FROM kanban_items WHERE profile_id = ? AND primary_keyword = ?",
                    (profile_id, primary_kw),
                ).fetchone()
            finally:
                conn.close()
        res = dict(row)
        res["supporting_keywords"] = json.loads(res.pop("supporting_json", "[]"))
        return res

    def update_kanban_status(
        self,
        item_id: int,
        status: str,
        notes: str | None = None,
        live_url: str | None = None,
    ) -> dict[str, Any] | None:
        if status not in {"idea", "planned", "drafting", "published"}:
            raise ValueError(f"Invalid status: {status}")
        now = time.time()
        sets = ["status = ?", "updated_at = ?"]
        params: list[Any] = [status, now]
        if notes is not None:
            sets.append("notes = ?")
            params.append(notes)
        if live_url is not None:
            sets.append("live_url = ?")
            params.append(live_url)
        params.append(item_id)
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(f"UPDATE kanban_items SET {', '.join(sets)} WHERE id = ?", params)
                conn.commit()
                row = conn.execute("SELECT * FROM kanban_items WHERE id = ?", (item_id,)).fetchone()
            finally:
                conn.close()
        if not row:
            return None
        res = dict(row)
        res["supporting_keywords"] = json.loads(res.pop("supporting_json", "[]"))
        return res

    def delete_kanban_item(self, item_id: int) -> bool:
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute("DELETE FROM kanban_items WHERE id = ?", (item_id,))
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    def get_pref(self, key: str, default: str = "") -> str:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT pref_value FROM app_prefs WHERE pref_key = ?", (key,)).fetchone()
                return str(row["pref_value"]) if row else default
            finally:
                conn.close()

    def set_pref(self, key: str, value: str) -> None:
        now = time.time()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO app_prefs (pref_key, pref_value, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(pref_key) DO UPDATE SET
                        pref_value = excluded.pref_value,
                        updated_at = excluded.updated_at
                    """,
                    (key, value, now),
                )
                conn.commit()
            finally:
                conn.close()

    def list_competitors(self, profile_id: str) -> list[str]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT sitemap_url FROM competitor_sitemaps WHERE profile_id = ? ORDER BY id ASC",
                    (profile_id,),
                ).fetchall()
                return [str(r["sitemap_url"]) for r in rows]
            finally:
                conn.close()

    def add_competitor(self, profile_id: str, sitemap_url: str) -> bool:
        now = time.time()
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    """
                    INSERT OR IGNORE INTO competitor_sitemaps (profile_id, sitemap_url, created_at)
                    VALUES (?, ?, ?)
                    """,
                    (profile_id, sitemap_url, now),
                )
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    def remove_competitor(self, profile_id: str, sitemap_url: str) -> bool:
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    "DELETE FROM competitor_sitemaps WHERE profile_id = ? AND sitemap_url = ?",
                    (profile_id, sitemap_url),
                )
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    def upsert_imported_metrics(self, rows: list[tuple[str, str, str, str, str, float]]) -> int:
        with self._lock:
            conn = self._connect()
            try:
                conn.executemany(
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
                    rows,
                )
                conn.commit()
                return len(rows)
            finally:
                conn.close()

    def get_imported_metrics_map(self, keywords: list[str]) -> dict[str, dict[str, str]]:
        if not keywords:
            return {}
        unique = list({k.strip().lower() for k in keywords if k.strip()})
        if not unique:
            return {}
        placeholders = ",".join("?" for _ in unique)
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    f"SELECT keyword, volume, kd, cpc, source FROM imported_metrics WHERE keyword IN ({placeholders})",
                    unique,
                ).fetchall()
            finally:
                conn.close()
        return {
            str(r["keyword"]): {
                "volume": str(r["volume"]),
                "kd": str(r["kd"]),
                "cpc": str(r["cpc"]),
                "source": str(r["source"]),
            }
            for r in rows
        }

    def save_search_history(
        self, profile_id: str, seed_query: str, clusters: list[dict[str, Any]]
    ) -> None:
        now = time.time()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO search_history (profile_id, seed_query, cluster_count, results_json, created_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (profile_id, seed_query, len(clusters), json.dumps(clusters, ensure_ascii=False), now),
                )
                conn.execute(
                    """
                    DELETE FROM search_history
                    WHERE profile_id = ? AND id NOT IN (
                        SELECT id FROM search_history WHERE profile_id = ? ORDER BY created_at DESC LIMIT 25
                    )
                    """,
                    (profile_id, profile_id),
                )
                conn.commit()
            finally:
                conn.close()

    def list_recent_searches(self, profile_id: str, limit: int = 8) -> list[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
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
            finally:
                conn.close()
        return [dict(r) for r in rows]

    def get_search_by_id(self, search_id: int) -> dict[str, Any] | None:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM search_history WHERE id = ?", (search_id,)).fetchone()
            finally:
                conn.close()
        if not row:
            return None
        d = dict(row)
        d["clusters"] = json.loads(d.pop("results_json", "[]"))
        return d

    def export_d1_sql(self) -> str:
        """Export complete database state as Cloudflare D1-compatible SQL (`wrangler d1 execute`)."""
        lines: list[str] = [
            "-- Cloudflare D1 Migration & Data Export generated by SEO-Compass",
            SCHEMA_DDL.strip(),
            "",
        ]

        def _sql_lit(v: Any) -> str:
            if v is None:
                return "NULL"
            if isinstance(v, (int, float)):
                return str(v)
            escaped = str(v).replace("'", "''")
            return f"'{escaped}'"

        with self._lock:
            conn = self._connect()
            try:
                for table in ("kanban_items", "imported_metrics", "http_cache", "competitor_sitemaps", "app_prefs"):
                    rows = conn.execute(f"SELECT * FROM {table}").fetchall()
                    for r in rows:
                        cols = list(r.keys())
                        vals = ", ".join(_sql_lit(r[c]) for c in cols)
                        col_list = ", ".join(cols)
                        lines.append(f"INSERT OR REPLACE INTO {table} ({col_list}) VALUES ({vals});")
            finally:
                conn.close()
        return "\n".join(lines) + "\n"

    def export_kv_json(self) -> list[dict[str, Any]]:
        """Export cache, Kanban, and metrics as Cloudflare Workers KV bulk JSON (`wrangler kv bulk put`)."""
        kv_entries: list[dict[str, Any]] = []
        with self._lock:
            conn = self._connect()
            try:
                for r in conn.execute("SELECT * FROM http_cache").fetchall():
                    kv_entries.append(
                        {
                            "key": f"cache:{r['cache_key']}",
                            "value": r["payload_json"],
                            "expiration": int(r["expires_at"]),
                        }
                    )
                for r in conn.execute("SELECT * FROM kanban_items").fetchall():
                    kv_entries.append(
                        {
                            "key": f"kanban:{r['profile_id']}:{r['primary_keyword']}",
                            "value": json.dumps(dict(r), ensure_ascii=False),
                        }
                    )
                for r in conn.execute("SELECT * FROM imported_metrics").fetchall():
                    kv_entries.append(
                        {
                            "key": f"metric:{r['keyword']}",
                            "value": json.dumps(dict(r), ensure_ascii=False),
                        }
                    )
            finally:
                conn.close()
        return kv_entries


class CloudflareD1RestAdapter(SQLiteStorageBackend):
    """Edge adapter syncing parameterized SQL statements to Cloudflare D1 HTTP API."""

    def __init__(
        self,
        db_path: Path,
        account_id: str,
        database_id: str,
        api_token: str,
    ) -> None:
        super().__init__(db_path)
        self.account_id = account_id
        self.database_id = database_id
        self.api_token = api_token

    def execute_remote_d1_sql(self, sql: str, params: list[Any] | None = None) -> dict[str, Any]:
        url = (
            f"https://api.cloudflare.com/client/v4/accounts/{self.account_id}"
            f"/d1/database/{self.database_id}/query"
        )
        payload = json.dumps({"sql": sql, "params": params or []}).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=payload,
            headers={
                "Authorization": f"Bearer {self.api_token}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=8.0) as resp:
            return dict(json.loads(resp.read().decode("utf-8")))


class CompassDB:
    """High-level database facade delegating to `StorageBackend` (SQLite / D1 / KV)."""

    def __init__(self, db_path: Path, backend: StorageBackend | None = None) -> None:
        self.db_path = Path(db_path)
        self.backend: StorageBackend = backend or SQLiteStorageBackend(self.db_path)

    def get_cache(self, cache_key: str, allow_stale: bool = False) -> Any | None:
        return self.backend.get_cache(cache_key, allow_stale=allow_stale)

    def set_cache(self, cache_key: str, namespace: str, payload: Any, ttl_seconds: int = 86400) -> None:
        self.backend.set_cache(cache_key, namespace, payload, ttl_seconds=ttl_seconds)

    def clear_cache(self, namespace: str | None = None) -> int:
        return self.backend.clear_cache(namespace=namespace)

    def list_kanban(self, profile_id: str) -> list[dict[str, Any]]:
        return self.backend.list_kanban(profile_id)

    def upsert_kanban_item(self, profile_id: str, data: dict[str, Any]) -> dict[str, Any]:
        return self.backend.upsert_kanban_item(profile_id, data)

    def update_kanban_status(
        self,
        item_id: int,
        status: str,
        notes: str | None = None,
        live_url: str | None = None,
    ) -> dict[str, Any] | None:
        return self.backend.update_kanban_status(item_id, status, notes=notes, live_url=live_url)

    def delete_kanban_item(self, item_id: int) -> bool:
        return self.backend.delete_kanban_item(item_id)

    def get_pref(self, key: str, default: str = "") -> str:
        return self.backend.get_pref(key, default=default)

    def set_pref(self, key: str, value: str) -> None:
        self.backend.set_pref(key, value)

    def list_competitors(self, profile_id: str) -> list[str]:
        return self.backend.list_competitors(profile_id)

    def add_competitor(self, profile_id: str, sitemap_url: str) -> bool:
        return self.backend.add_competitor(profile_id, sitemap_url)

    def remove_competitor(self, profile_id: str, sitemap_url: str) -> bool:
        return self.backend.remove_competitor(profile_id, sitemap_url)

    @staticmethod
    def export_csv_rows(kind: str, rows: list[dict[str, Any]], delimiter: str = ";") -> str:
        """Export rows for any SEO Compass 3.0 view into Excel-ready UTF-8-BOM CSV text."""
        field_map: dict[str, list[str]] = {
            "clusters": [
                "opportunity_score", "primary_keyword", "suggested_slug", "demand_score",
                "trends_score", "trend_tag", "intent", "angle", "repo_badge", "source_label",
            ],
            "hub_clusters": [
                "cluster_name", "avg_score", "coverage_pct", "total_topics",
                "unique_count", "queued_count", "existing_count", "pillar_topic",
            ],
            "kanban": [
                "opportunity_score", "status", "primary_keyword", "suggested_slug",
                "live_url", "source", "trend_tag", "notes",
            ],
            "audit": [
                "severity", "issue_type", "inbound_links", "article_inbound_links",
                "page_title", "url", "details", "fix_hint",
            ],
            "competitors": [
                "score", "site_status", "similarity", "trend_tag", "topic",
                "matched_article", "matched_url", "source", "intent", "lastmod", "competitor_url",
            ],
            "trends": [
                "score", "site_status", "similarity", "trend_tag", "topic",
                "matched_article", "matched_url", "source", "intent", "competition", "meta",
            ],
        }
        fields = field_map.get(kind, field_map["trends"])
        buf = io.StringIO()
        buf.write("\ufeff")
        writer = csv.DictWriter(buf, fieldnames=fields, delimiter=delimiter, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            if isinstance(row, dict):
                writer.writerow(row)
        return buf.getvalue()

    def import_csv_text(self, csv_text: str, source_label: str = "csv") -> int:
        cleaned = csv_text.lstrip("\ufeff").strip()
        if not cleaned:
            return 0

        lines = cleaned.splitlines()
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
        batch: list[tuple[str, str, str, str, str, float]] = []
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
            batch.append((kw, vol, kd, cpc, source_label, now))

        if not batch:
            return 0
        return self.backend.upsert_imported_metrics(batch)

    def get_imported_metrics_map(self, keywords: list[str]) -> dict[str, dict[str, str]]:
        return self.backend.get_imported_metrics_map(keywords)

    def save_search_history(
        self, profile_id: str, seed_query: str, clusters: list[dict[str, Any]]
    ) -> None:
        self.backend.save_search_history(profile_id, seed_query, clusters)

    def list_recent_searches(self, profile_id: str, limit: int = 8) -> list[dict[str, Any]]:
        return self.backend.list_recent_searches(profile_id, limit=limit)

    def get_search_by_id(self, search_id: int) -> dict[str, Any] | None:
        return self.backend.get_search_by_id(search_id)

    def export_d1_sql(self) -> str:
        return self.backend.export_d1_sql()

    def export_kv_json(self) -> list[dict[str, Any]]:
        return self.backend.export_kv_json()
