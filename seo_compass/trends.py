"""Anchor-Normalized Multi-Batch Google Trends Engine (Zero External Dependencies).

How Anchor Scaling solves Google Trends' 5-keyword limit:
- Every batch of up to 4 candidate keywords includes the SAME reference `anchor_keyword` at index 0.
- Within each batch, every candidate's mean 12-month interest is divided by the anchor's mean interest
  in that same batch (`anchor_ratio = kw_mean / anchor_mean`).
- Across all batches, `anchor_ratio` puts every candidate onto ONE consistent scale, which is then
  normalized to 0–100 (`trends_score`) alongside a 30-day breakout detector (`momentum_ratio`).
"""

from __future__ import annotations

import http.cookiejar
import json
import random
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from .db import CompassDB

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)


def _strip_google_xssi_prefix(raw_text: str) -> str:
    text = raw_text.lstrip()
    if text.startswith(")]}'"):
        newline_pos = text.find("\n")
        return text[newline_pos + 1 :] if newline_pos != -1 else ""
    return text


class AnchorTrendsEngine:
    """Direct HTTP client for Google Trends widget API with SQLite caching & polite rate-limiting."""

    def __init__(self, db: CompassDB) -> None:
        self.db = db
        self._cookie_jar = http.cookiejar.CookieJar()
        self._opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self._cookie_jar))
        self._warmed_up = False

    def _warmup_cookies(self) -> None:
        if self._warmed_up:
            return
        req = urllib.request.Request(
            "https://trends.google.com/?geo=US",
            headers={"User-Agent": USER_AGENT, "Accept-Language": "en-US,en;q=0.9"},
        )
        try:
            with self._opener.open(req, timeout=5.0) as resp:
                resp.read(1024)
            self._warmed_up = True
        except Exception:
            pass

    def _fetch_batch_timeseries(self, terms: list[str], geo: str = "", timeframe: str = "today 12-m") -> dict[str, Any]:
        """Fetch raw weekly 12-month interest arrays for up to 5 terms in a single Trends comparison."""
        norm_terms = [t.strip().lower() for t in terms if t.strip()][:5]
        cache_key = f"trends:v1:{geo}:{timeframe}:{'|'.join(norm_terms)}"
        cached = self.db.get_cache(cache_key)
        if cached is not None:
            cached["from_cache"] = True
            return cached

        self._warmup_cookies()
        comparison_item = [{"keyword": term, "geo": geo, "time": timeframe} for term in norm_terms]
        explore_req_obj = {"comparisonItem": comparison_item, "category": 0, "property": ""}
        explore_params = urllib.parse.urlencode(
            {
                "hl": "en-US",
                "tz": "0",
                "req": json.dumps(explore_req_obj, separators=(",", ":")),
            }
        )
        explore_url = f"https://trends.google.com/trends/api/explore?{explore_params}"
        req1 = urllib.request.Request(
            explore_url,
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "application/json, text/plain, */*",
                "Referer": "https://trends.google.com/trends/explore",
            },
        )
        with self._opener.open(req1, timeout=7.0) as resp1:
            body1 = _strip_google_xssi_prefix(resp1.read().decode("utf-8", errors="replace"))

        explore_data = json.loads(body1)
        widgets = explore_data.get("widgets") or []
        ts_widget = next((w for w in widgets if w.get("id") == "TIMESERIES"), None)
        if not ts_widget:
            raise ValueError("TIMESERIES widget not returned by Google Trends")

        multi_params = urllib.parse.urlencode(
            {
                "hl": "en-US",
                "tz": "0",
                "req": json.dumps(ts_widget["request"], separators=(",", ":")),
                "token": ts_widget["token"],
            }
        )
        multi_url = f"https://trends.google.com/trends/api/widgetdata/multiline?{multi_params}"
        req2 = urllib.request.Request(
            multi_url,
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "application/json, text/plain, */*",
                "Referer": "https://trends.google.com/trends/explore",
            },
        )
        with self._opener.open(req2, timeout=7.0) as resp2:
            body2 = _strip_google_xssi_prefix(resp2.read().decode("utf-8", errors="replace"))

        multi_data = json.loads(body2)
        timeline = multi_data.get("default", {}).get("timelineData") or []
        series_by_term: dict[str, list[int]] = {t: [] for t in norm_terms}
        for point in timeline:
            vals = point.get("value") or []
            for i, term in enumerate(norm_terms):
                v = int(vals[i]) if i < len(vals) else 0
                series_by_term[term].append(v)

        result = {"terms": norm_terms, "series": series_by_term, "from_cache": False}
        # Cache for 48 hours to protect against Google Trends 429 rate-limits
        self.db.set_cache(cache_key, "trends", result, ttl_seconds=172800)
        return result

    def score_candidates_with_anchor(
        self,
        candidates: list[str],
        anchor_keyword: str,
        geo: str = "",
        max_candidates: int = 20,
    ) -> dict[str, Any]:
        """Normalize >5 candidates onto one unified 0–100 Trends scale via a common anchor keyword."""
        anchor = anchor_keyword.strip().lower() or "daily horoscope"
        deduped: list[str] = []
        for kw in candidates:
            clean = kw.strip().lower()
            if clean and clean != anchor and clean not in deduped:
                deduped.append(clean)
            if len(deduped) >= max_candidates:
                break

        if not deduped:
            return {"status": "empty", "anchor": anchor, "metrics": {}}

        batches = [deduped[i : i + 4] for i in range(0, len(deduped), 4)]
        raw_ratios: dict[str, dict[str, Any]] = {}
        live_batches = 0
        cached_batches = 0
        rate_limited = False
        offline = False

        for b_idx, chunk in enumerate(batches):
            if b_idx > 0 and live_batches > 0:
                # Polite jitter between live uncached batches
                time.sleep(0.55 + random.uniform(0.1, 0.35))
            terms = [anchor] + chunk
            try:
                batch_res = self._fetch_batch_timeseries(terms, geo=geo)
                if batch_res.get("from_cache"):
                    cached_batches += 1
                else:
                    live_batches += 1
            except urllib.error.HTTPError as exc:
                if exc.code == 429:
                    rate_limited = True
                    break
                offline = True
                break
            except Exception:
                offline = True
                break

            series_map = batch_res.get("series", {})
            anchor_series = series_map.get(anchor) or []
            anchor_mean = (sum(anchor_series) / len(anchor_series)) if anchor_series else 0.0
            safe_anchor = max(anchor_mean, 0.5)

            for kw in chunk:
                s = series_map.get(kw) or []
                if not s:
                    raw_ratios[kw] = {
                        "anchor_ratio": 0.0,
                        "momentum_ratio": 1.0,
                        "sparkline": [],
                        "raw_mean": 0.0,
                    }
                    continue
                mean_12m = sum(s) / len(s)
                recent_slice = s[-5:] if len(s) >= 5 else s
                recent_mean = sum(recent_slice) / len(recent_slice)
                momentum = (recent_mean / max(mean_12m, 1.0)) if mean_12m > 0 else (1.5 if recent_mean > 0 else 1.0)
                # Compress series into 12 sparkline buckets for clean UI chart rendering
                sparkline = _downsample_series(s, 12)
                raw_ratios[kw] = {
                    "anchor_ratio": mean_12m / safe_anchor,
                    "momentum_ratio": round(momentum, 2),
                    "sparkline": sparkline,
                    "raw_mean": round(mean_12m, 1),
                }

        metrics_out = normalize_anchor_ratios(raw_ratios)
        if rate_limited and not metrics_out:
            status = "rate_limited"
        elif offline and not metrics_out:
            status = "offline"
        elif cached_batches > 0 and live_batches == 0:
            status = "cached"
        else:
            status = "live" if metrics_out else "partial"

        return {
            "status": status,
            "anchor": anchor,
            "batches_live": live_batches,
            "batches_cached": cached_batches,
            "rate_limited": rate_limited,
            "metrics": metrics_out,
        }


def normalize_anchor_ratios(raw_ratios: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Pure mathematical rescaling of cross-batch anchor ratios onto a unified 0–100 score."""
    if not raw_ratios:
        return {}
    max_ratio = max((v["anchor_ratio"] for v in raw_ratios.values()), default=0.0)
    out: dict[str, dict[str, Any]] = {}
    for kw, data in raw_ratios.items():
        ratio = data["anchor_ratio"]
        if max_ratio <= 0:
            norm_score = 0.0
        else:
            # Log-damped scaling prevents one giant head term from crushing all mid-tail terms to 0.1
            linear_part = (ratio / max_ratio) * 65.0
            rel_to_anchor_part = min(35.0, (ratio / (ratio + 0.35)) * 35.0)
            norm_score = round(min(100.0, linear_part + rel_to_anchor_part), 1)

        momentum = data["momentum_ratio"]
        if momentum >= 1.45 and data["raw_mean"] >= 2.0:
            trend_badge = f"Breakout (+{int((momentum - 1) * 100)}%)"
            trend_dir = "rising"
        elif momentum >= 1.15 and data["raw_mean"] >= 1.0:
            trend_badge = f"Rising (+{int((momentum - 1) * 100)}%)"
            trend_dir = "rising"
        elif momentum <= 0.78:
            trend_badge = "Cooling"
            trend_dir = "declining"
        else:
            trend_badge = "Steady"
            trend_dir = "stable"

        out[kw] = {
            "trends_score": norm_score,
            "anchor_ratio": round(ratio, 3),
            "momentum_ratio": momentum,
            "trend_direction": trend_dir,
            "trend_badge": trend_badge,
            "sparkline": data["sparkline"],
        }
    return out


def _downsample_series(values: list[int], buckets: int = 12) -> list[int]:
    if not values:
        return []
    if len(values) <= buckets:
        return values
    out: list[int] = []
    step = len(values) / buckets
    for i in range(buckets):
        start = int(i * step)
        end = max(start + 1, int((i + 1) * step))
        chunk = values[start:end]
        out.append(int(round(sum(chunk) / len(chunk))))
    return out
