"""Intent classification, Automatic Topic Clustering, and 0–100 Opportunity Scorer."""

from __future__ import annotations

import re
from typing import Any

from .db import CompassDB
from .repo_scanner import compute_angle_fingerprint, evaluate_repo_fit
from .trends import AnchorTrendsEngine

QUESTION_STARTERS = (
    "how ", "what ", "why ", "when ", "where ", "who ", "which ",
    "should ", "can ", "does ", "do ", "is ", "are ", "will ",
)

COMPARISON_TERMS = {"vs", "versus", "or", "difference", "compared", "best", "worst", "matches"}
TOOL_INTENT_TERMS = {"calculator", "chart", "spread", "generator", "reading", "test", "quiz", "check", "compatibility"}


def classify_intent(keyword: str) -> dict[str, str]:
    low = keyword.strip().lower()
    tokens = set(re.sub(r"[^a-z0-9\s]+", " ", low).split())

    if low.startswith(QUESTION_STARTERS) or "?" in low:
        return {"intent": "Question / PAA", "funnel": "Top-of-Funnel (Snippet Target)"}
    if tokens & TOOL_INTENT_TERMS:
        return {"intent": "Interactive / Tool Fit", "funnel": "Mid-Funnel (Widget Bridge)"}
    if tokens & COMPARISON_TERMS:
        return {"intent": "Comparison / Evaluation", "funnel": "Mid-Funnel (Comparison)"}
    return {"intent": "Informational", "funnel": "Top-of-Funnel (Awareness)"}


def compute_attainability_score(keyword: str, intent_label: str) -> tuple[float, list[str]]:
    """Estimate organic attainability (0–100) from query specificity, structure, and timeliness."""
    low = keyword.strip().lower()
    words = [w for w in low.split() if w]
    wc = len(words)
    reasons: list[str] = []

    if wc <= 1:
        score = 18.0
        reasons.append("Ultra-broad 1-word head term (giant domains dominate)")
    elif wc == 2:
        score = 38.0
        reasons.append("Broad 2-word head term")
    elif wc == 3:
        score = 64.0
        reasons.append("Mid-tail 3-word phrase")
    elif 4 <= wc <= 7:
        score = 84.0
        reasons.append(f"Long-tail sweet spot ({wc} words)")
    else:
        score = 78.0
        reasons.append(f"Ultra-specific query ({wc} words)")

    if intent_label == "Question / PAA":
        score += 10.0
        reasons.append("Question format (PAA & Featured Snippet friendly)")
    elif intent_label == "Interactive / Tool Fit":
        score += 6.0
        reasons.append("Interactive tool intent synergy")

    if re.search(r"\b202[6-9]\b", low) or any(
        m in low
        for m in (
            "january", "february", "march", "april", "may", "june",
            "july", "august", "september", "october", "november", "december",
        )
    ):
        score += 10.0
        reasons.append("Timely dated query (lower entrenched authority lock-in)")

    return min(100.0, round(score, 1)), reasons


def cluster_and_score_keywords(
    raw_keywords: list[dict[str, Any]],
    profile: dict[str, Any],
    repo_scan: dict[str, Any],
    kanban_items: list[dict[str, Any]],
    db: CompassDB,
    trends_engine: AnchorTrendsEngine | None = None,
    run_trends: bool = True,
) -> dict[str, Any]:
    """Group raw suggestions into 1-Article-per-Cluster units, enrich with Trends, and compute Opportunity Score."""
    buckets: dict[str, list[dict[str, Any]]] = {}

    for row in raw_keywords:
        kw = row["keyword"]
        fp_info = compute_angle_fingerprint(kw)
        intent_info = classify_intent(kw)

        # Group by [Entities + Angle + Timeframe] so compatible questions & variants merge into ONE comprehensive article
        cluster_key = fp_info["fingerprint"]
        enriched = {
            **row,
            "fingerprint_info": fp_info,
            "intent_info": intent_info,
        }
        buckets.setdefault(cluster_key, []).append(enriched)

    # Pick the strongest Primary Keyword per cluster bucket
    preliminary_clusters: list[dict[str, Any]] = []
    for cluster_key, members in buckets.items():
        # Prefer 3-7 word natural queries with high suggest_score as the Primary Keyword
        members.sort(
            key=lambda m: (
                1 if 3 <= len(m["keyword"].split()) <= 7 else 0,
                m.get("suggest_score", 0.0),
                m.get("chrome_relevance", 0),
            ),
            reverse=True,
        )
        primary = members[0]
        supporting_all = [m["keyword"] for m in members[1:]]
        questions = [
            m["keyword"]
            for m in members
            if m["intent_info"]["intent"] == "Question / PAA" and m["keyword"] != primary["keyword"]
        ]
        supporting = [s for s in supporting_all if s not in questions][:8]

        repo_fit = evaluate_repo_fit(primary["keyword"], repo_scan, kanban_items, profile)
        intent_label = primary["intent_info"]["intent"]
        attain_score, attain_reasons = compute_attainability_score(primary["keyword"], intent_label)

        preliminary_clusters.append(
            {
                "cluster_key": cluster_key,
                "cluster_title": _humanize_cluster_title(primary["keyword"], repo_fit["angle"]),
                "primary_keyword": primary["keyword"],
                "supporting_keywords": supporting,
                "question_keywords": questions[:6],
                "member_count": len(members),
                "suggest_score": primary.get("suggest_score", 50.0),
                "chrome_relevance": primary.get("chrome_relevance", 600),
                "intent": intent_label,
                "funnel": primary["intent_info"]["funnel"],
                "attainability_score": attain_score,
                "attainability_reasons": attain_reasons,
                "repo_fit": repo_fit,
            }
        )

    # Sort preliminary clusters so we send the top non-duplicate candidates to Google Trends
    preliminary_clusters.sort(
        key=lambda c: (
            0 if c["repo_fit"]["status"] in {"already_covered", "in_kanban"} else 1,
            c["suggest_score"] * 0.5 + c["attainability_score"] * 0.25 + c["repo_fit"]["fit_score"] * 0.25,
        ),
        reverse=True,
    )

    trends_meta: dict[str, Any] = {"status": "disabled", "anchor": profile.get("anchor_keyword", ""), "metrics": {}}
    if run_trends and trends_engine is not None:
        top_for_trends = [
            c["primary_keyword"]
            for c in preliminary_clusters
            if c["repo_fit"]["status"] not in {"already_covered"}
        ][:16]
        trends_meta = trends_engine.score_candidates_with_anchor(
            candidates=top_for_trends,
            anchor_keyword=profile.get("anchor_keyword") or "daily horoscope",
            geo=profile.get("trends_geo") or "",
            max_candidates=16,
        )

    trends_metrics = trends_meta.get("metrics") or {}

    # Check if user imported any CSV metrics (Google Keyword Planner / Semrush / Ahrefs)
    all_primaries = [c["primary_keyword"] for c in preliminary_clusters]
    imported_map = db.get_imported_metrics_map(all_primaries)

    final_clusters: list[dict[str, Any]] = []
    for c in preliminary_clusters:
        pk = c["primary_keyword"]
        t_info = trends_metrics.get(pk)
        imp = imported_map.get(pk, {})

        if t_info:
            # Blend Chrome suggest score (55%) + Anchor Trends score (45%) + Momentum breakout bonus
            demand_score = c["suggest_score"] * 0.55 + t_info["trends_score"] * 0.45
            if t_info["momentum_ratio"] >= 1.35:
                demand_score = min(100.0, demand_score + 10.0)
            elif t_info["momentum_ratio"] >= 1.15:
                demand_score = min(100.0, demand_score + 5.0)
            trends_score = t_info["trends_score"]
            trend_badge = t_info["trend_badge"]
            trend_direction = t_info["trend_direction"]
            sparkline = t_info["sparkline"]
        else:
            demand_score = c["suggest_score"]
            trends_score = None
            trend_badge = "Autocomplete Signal"
            trend_direction = "neutral"
            sparkline = []

        demand_score = round(min(100.0, demand_score), 1)
        fit_score = c["repo_fit"]["fit_score"]
        attain_score = c["attainability_score"]

        # Weighted Opportunity Score (40% Demand, 30% Attainability, 30% Pillar-Safe Repo Fit)
        opp_score = round(demand_score * 0.40 + attain_score * 0.30 + fit_score * 0.30, 1)
        if c["repo_fit"]["status"] == "already_covered":
            # Hard cap so already-covered pillar duplicates never float to the top
            opp_score = min(opp_score, 28.0)
        elif c["repo_fit"]["status"] == "in_kanban":
            opp_score = min(opp_score, 35.0)

        suggested_slug = build_suggested_slug(pk, c["repo_fit"]["angle"], profile)

        final_clusters.append(
            {
                "cluster_key": c["cluster_key"],
                "cluster_title": c["cluster_title"],
                "primary_keyword": pk,
                "supporting_keywords": c["supporting_keywords"],
                "question_keywords": c["question_keywords"],
                "member_count": c["member_count"],
                "opportunity_score": opp_score,
                "demand_score": demand_score,
                "suggest_score": c["suggest_score"],
                "chrome_relevance": c["chrome_relevance"],
                "trends_score": trends_score,
                "trend_badge": trend_badge,
                "trend_direction": trend_direction,
                "sparkline": sparkline,
                "attainability_score": attain_score,
                "attainability_reasons": c["attainability_reasons"],
                "intent": c["intent"],
                "funnel": c["funnel"],
                "angle": c["repo_fit"]["angle"],
                "timeframe": c["repo_fit"]["timeframe"],
                "fingerprint": c["repo_fit"]["fingerprint"],
                "repo_status": c["repo_fit"]["status"],
                "repo_badge": c["repo_fit"]["badge"],
                "duplicate_source": c["repo_fit"]["duplicate_source"],
                "pillar_links": c["repo_fit"]["pillar_links"],
                "matched_widgets": c["repo_fit"]["matched_widgets"],
                "suggested_slug": suggested_slug,
                "imported_volume": imp.get("volume", ""),
                "imported_kd": imp.get("kd", ""),
                "imported_cpc": imp.get("cpc", ""),
                "imported_source": imp.get("source", ""),
            }
        )

    final_clusters.sort(key=lambda x: x["opportunity_score"], reverse=True)
    return {
        "trends_status": trends_meta.get("status", "disabled"),
        "anchor_keyword": trends_meta.get("anchor", profile.get("anchor_keyword", "")),
        "clusters": final_clusters,
    }


def _humanize_cluster_title(primary_kw: str, angle: str) -> str:
    label_map = {
        "lunar_event": "Lunar Transit Guide",
        "tarot": "Tarot Correspondence",
        "compatibility": "Synastry & Compatibility",
        "horoscope_reading_method": "Horoscope Reading Guide",
        "daily_forecast": "Forecast Hub",
        "season_guide": "Seasonal Astro Guide",
        "placements_big_three": "Natal Chart Placements",
        "retrograde_transit": "Planetary Transit Guide",
        "houses_nodes": "Houses & Nodes Guide",
        "numerology": "Numerology Insight",
        "comparison": "Comparison Guide",
        "checklist_howto": "Step-by-Step Guide",
        "core_pillar_traits": "Core Topic Overview",
    }
    tag = label_map.get(angle, "Article Cluster")
    return f"{primary_kw.title()} — {tag}"


def build_suggested_slug(primary_kw: str, angle: str, profile: dict[str, Any]) -> str:
    base_dir = profile.get("article_base_dir") or "articles"
    subfolder_map = {
        "lunar_event": "transits",
        "retrograde_transit": "transits",
        "tarot": "tarot",
        "compatibility": "compatibility",
        "season_guide": "seasons",
        "placements_big_three": "guides",
        "horoscope_reading_method": "guides",
        "checklist_howto": "guides",
    }
    sub = subfolder_map.get(angle, "guides")
    slug = re.sub(r"[^a-z0-9]+", "-", primary_kw.lower()).strip("-")
    slug = "-".join(slug.split("-")[:8])
    return f"{base_dir}/{sub}/{slug}.html"
