"""Intent classification, Automatic Topic Clustering, 0–100 Opportunity Scorer,
and Data-Backed In-Search Keyword Recommender Engine."""

from __future__ import annotations

import re
from typing import Any

from .astro_radar import evaluate_seasonality
from .db import CompassDB
from .repo_scanner import (
    STOPWORDS,
    build_competitor_brand_stems,
    compute_angle_fingerprint,
    detect_competitor_brand_noise,
    evaluate_repo_fit,
)
from .site_monitor import check_topic_similarity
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


def _score_member_keyword_candidate(member: dict[str, Any], has_imported_vol: bool = False) -> float:
    """Compute a 0–100 data-backed keyword selection score for ranking variants inside a cluster."""
    kw = member["keyword"]
    wc = len(kw.split())
    suggest = float(member.get("suggest_score") or 50.0)
    best_rank = int(member.get("best_rank") or 5)
    hits = int(member.get("hit_count") or 1)
    is_question = member.get("intent_info", {}).get("intent") == "Question / PAA"

    # Optimal primary keyword length is 3–6 words (specific enough to rank, concise enough for <title>/URL)
    if 3 <= wc <= 6:
        length_fit = 100.0
    elif wc == 7:
        length_fit = 92.0
    elif wc >= 8:
        length_fit = 76.0
    elif wc == 2:
        length_fit = 58.0
    else:
        length_fit = 30.0

    rank_score = max(20.0, 100.0 - (best_rank - 1) * 9.0)
    hit_bonus = min(12.0, (hits - 1) * 4.5)
    # Clean topic noun-phrases make slightly stronger <title>/slug primaries than 'what/why' questions (which shine as FAQ H2s)
    phrasing_adj = -3.5 if is_question else 2.5
    csv_bonus = 4.0 if has_imported_vol else 0.0

    total = suggest * 0.54 + length_fit * 0.24 + rank_score * 0.22 + hit_bonus + phrasing_adj + csv_bonus
    return round(min(100.0, max(0.0, total)), 1)


def _build_member_recommendations(
    sorted_members: list[dict[str, Any]],
    imported_map: dict[str, dict[str, str]],
) -> tuple[list[dict[str, Any]], str]:
    """Build ranked, data-evidenced keyword recommendations inside a single topic cluster."""
    recs: list[dict[str, Any]] = []
    h2_slots_used = 0

    for idx, m in enumerate(sorted_members[:14]):
        kw = m["keyword"]
        wc = len(kw.split())
        rel = int(m.get("chrome_relevance") or 600)
        sug = round(float(m.get("suggest_score") or 50.0), 1)
        best_rank = int(m.get("best_rank") or 5)
        hits = int(m.get("hit_count") or 1)
        intent_lbl = m["intent_info"]["intent"]
        sel_score = m["selection_score"]
        imp = imported_map.get(kw, {})

        if idx == 0:
            role = "Primary Target (<title> & <h1>)"
            role_code = "primary"
        elif intent_lbl == "Question / PAA":
            role = "FAQ / Featured Snippet (<h2>)"
            role_code = "faq"
        elif h2_slots_used < 3 and wc >= 3:
            role = "Recommended Subheading (<h2>)"
            role_code = "h2"
            h2_slots_used += 1
        else:
            role = "Semantic Body / Anchor Keyword"
            role_code = "semantic"

        proof_parts = [
            f"Chrome Rel {rel}",
            f"Suggest Slot #{best_rank}",
        ]
        if hits > 1:
            proof_parts.append(f"{hits}x cross-prompt hits")
        if 4 <= wc <= 7:
            proof_parts.append(f"{wc}-word sweet spot")
        else:
            proof_parts.append(f"{wc} words")
        if imp.get("volume"):
            proof_parts.append(f"CSV Vol {imp['volume']}")

        recs.append(
            {
                "keyword": kw,
                "role": role,
                "role_code": role_code,
                "selection_score": sel_score,
                "chrome_relevance": rel,
                "suggest_score": sug,
                "best_rank": best_rank,
                "hit_count": hits,
                "word_count": wc,
                "intent": intent_lbl,
                "imported_volume": imp.get("volume", ""),
                "imported_kd": imp.get("kd", ""),
                "evidence_summary": " · ".join(proof_parts),
            }
        )

    # Explain with concrete numbers why #1 was selected as Primary Keyword
    top = recs[0]
    if len(recs) > 1:
        runner_up = recs[1]
        rel_diff = top["chrome_relevance"] - runner_up["chrome_relevance"]
        diff_note = (
            f"+{rel_diff} higher Chrome Relevance than runner-up"
            if rel_diff > 0
            else f"better {top['word_count']}-word phrasing balance than '{runner_up['keyword']}'"
        )
        why_primary = (
            f"Selected #1 out of {len(sorted_members)} variants ({top['selection_score']}/100 Selection Score): "
            f"Autocomplete Slot #{top['best_rank']}, Chrome Rel {top['chrome_relevance']} ({diff_note})."
        )
    else:
        why_primary = (
            f"Direct match ({top['selection_score']}/100 Selection Score): "
            f"Autocomplete Slot #{top['best_rank']}, Chrome Rel {top['chrome_relevance']}, {top['word_count']}-word phrasing."
        )

    return recs, why_primary


def cluster_and_score_keywords(
    raw_keywords: list[dict[str, Any]],
    profile: dict[str, Any],
    repo_scan: dict[str, Any],
    kanban_items: list[dict[str, Any]],
    db: CompassDB,
    trends_engine: AnchorTrendsEngine | None = None,
    run_trends: bool = True,
    seeds: list[str] | None = None,
    site_articles: list[dict[str, Any]] | None = None,
    upcoming_events: list[dict[str, Any]] | None = None,
    lang: str = "en",
) -> dict[str, Any]:
    """Group raw suggestions into 1-Article-per-Cluster units, enrich with Trends,
    compute Opportunity Score, and generate Data-Backed In-Search Keyword Recommendations."""
    buckets: dict[str, list[dict[str, Any]]] = {}

    all_raw_kw_strings = [r["keyword"] for r in raw_keywords]
    imported_map = db.get_imported_metrics_map(all_raw_kw_strings)

    # Compute overall relevance distribution across all harvested queries for percentile proof
    all_relevances = sorted((int(r.get("chrome_relevance") or 600) for r in raw_keywords))
    total_raw = max(1, len(all_relevances))

    def _relevance_top_pct(rel_val: int) -> int:
        # Returns e.g. 5 meaning "Top 5% of harvested queries"
        higher = sum(1 for v in all_relevances if v > rel_val)
        pct = max(1, int(round(((higher + 1) / total_raw) * 100)))
        return min(99, pct)

    for row in raw_keywords:
        kw = row["keyword"]
        fp_info = compute_angle_fingerprint(kw)
        intent_info = classify_intent(kw)
        enriched = {
            **row,
            "fingerprint_info": fp_info,
            "intent_info": intent_info,
        }
        enriched["selection_score"] = _score_member_keyword_candidate(
            enriched, has_imported_vol=bool(imported_map.get(kw, {}).get("volume"))
        )
        buckets.setdefault(fp_info["fingerprint"], []).append(enriched)

    # Pick the strongest Primary Keyword per cluster bucket
    preliminary_clusters: list[dict[str, Any]] = []
    for cluster_key, members in buckets.items():
        members.sort(
            key=lambda m: (
                m["selection_score"],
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

        member_recs, why_primary = _build_member_recommendations(members, imported_map)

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
                "recommended_keywords": member_recs,
                "primary_recommendation_proof": why_primary,
                "relevance_top_pct": _relevance_top_pct(int(primary.get("chrome_relevance") or 600)),
                "best_rank": int(primary.get("best_rank") or 1),
                "hit_count": int(primary.get("hit_count") or 1),
                "member_count": len(members),
                "suggest_score": primary.get("suggest_score", 50.0),
                "chrome_relevance": primary.get("chrome_relevance", 600),
                "intent": intent_label,
                "funnel": primary["intent_info"]["funnel"],
                "attainability_score": attain_score,
                "attainability_reasons": attain_reasons,
                "repo_fit": repo_fit,
                "source_label": str(primary.get("source") or "Google US"),
                "channels": list(primary.get("channels") or ["google"]),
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

    brand_patterns = build_competitor_brand_stems(
        competitor_urls=list(profile.get("competitor_sitemaps") or []),
        own_domain=str(profile.get("domain") or ""),
        own_brand_name=str(profile.get("name") or ""),
        include_astro_defaults=bool((profile.get("toggles") or {}).get("astro_radar_enabled", True)),
    )

    final_clusters: list[dict[str, Any]] = []
    for c in preliminary_clusters:
        pk = c["primary_keyword"]
        t_info = trends_metrics.get(pk)
        imp = imported_map.get(pk, {})
        brand_check = detect_competitor_brand_noise(pk, brand_patterns)
        is_brand_noise = bool(brand_check["is_brand_noise"])
        matched_brand = str(brand_check["matched_brand"])
        title_fix = c["repo_fit"].get("title_fix") if not is_brand_noise else None

        if t_info:
            demand_score = c["suggest_score"] * 0.55 + t_info["trends_score"] * 0.45
            if t_info["momentum_ratio"] >= 1.35:
                demand_score = min(100.0, demand_score + 10.0)
            elif t_info["momentum_ratio"] >= 1.15:
                demand_score = min(100.0, demand_score + 5.0)
            trends_score = t_info["trends_score"]
            anchor_ratio = t_info.get("anchor_ratio", 0.0)
            momentum_ratio = t_info.get("momentum_ratio", 1.0)
            trend_badge = t_info["trend_badge"]
            trend_direction = t_info["trend_direction"]
            sparkline = t_info["sparkline"]
        else:
            demand_score = c["suggest_score"]
            trends_score = None
            anchor_ratio = None
            momentum_ratio = 1.0
            trend_badge = "Autocomplete Signal"
            trend_direction = "neutral"
            sparkline = []

        season_bonus, trend_tag = (
            evaluate_seasonality(pk, upcoming_events, lang=lang)
            if upcoming_events
            else (0, "🌲 Evergreen")
        )
        demand_score = round(min(100.0, demand_score + season_bonus * 0.65), 1)
        fit_score = c["repo_fit"]["fit_score"]
        attain_score = c["attainability_score"]

        live_check = (
            check_topic_similarity(pk, site_articles, kanban_items=kanban_items, lang=lang)
            if site_articles
            else None
        )

        weights = profile.get("scoring_weights") or {}
        w_demand = float(weights.get("demand", 0.40))
        w_attain = float(weights.get("attainability", 0.30))
        w_repo = float(weights.get("repo_fit", 0.30))

        opp_score = round(
            demand_score * w_demand + attain_score * w_attain + fit_score * w_repo, 1
        )
        repo_status = c["repo_fit"]["status"]
        repo_badge = c["repo_fit"]["badge"]
        dup_source = c["repo_fit"]["duplicate_source"]
        if live_check and live_check["status_code"] == "duplicate" and repo_status not in {"already_covered", "in_kanban"}:
            repo_status = "already_covered"
            repo_badge = live_check["status_label"]
            dup_source = live_check["matched_url"] or live_check["matched_title"]

        if is_brand_noise:
            opp_score = min(opp_score, 12.0)
        elif repo_status == "already_covered":
            opp_score = min(opp_score, 28.0)
        elif repo_status == "in_kanban":
            opp_score = min(opp_score, 35.0)

        if is_brand_noise:
            action_type = "brand_noise"
        elif title_fix:
            action_type = "title_fix"
        elif repo_status in {"already_covered", "in_kanban"}:
            action_type = "covered"
        else:
            action_type = "new_page"

        suggested_slug = build_suggested_slug(pk, c["repo_fit"]["angle"], profile)

        final_clusters.append(
            {
                "cluster_key": c["cluster_key"],
                "cluster_title": c["cluster_title"],
                "primary_keyword": pk,
                "supporting_keywords": c["supporting_keywords"],
                "question_keywords": c["question_keywords"],
                "recommended_keywords": c["recommended_keywords"],
                "primary_recommendation_proof": c["primary_recommendation_proof"],
                "relevance_top_pct": c["relevance_top_pct"],
                "best_rank": c["best_rank"],
                "hit_count": c["hit_count"],
                "member_count": c["member_count"],
                "opportunity_score": opp_score,
                "demand_score": demand_score,
                "suggest_score": c["suggest_score"],
                "chrome_relevance": c["chrome_relevance"],
                "trends_score": trends_score,
                "anchor_ratio": anchor_ratio,
                "momentum_ratio": momentum_ratio,
                "trend_badge": trend_badge,
                "trend_tag": trend_tag,
                "seasonality_bonus": season_bonus,
                "trend_direction": trend_direction,
                "sparkline": sparkline,
                "attainability_score": attain_score,
                "attainability_reasons": c["attainability_reasons"],
                "intent": c["intent"],
                "funnel": c["funnel"],
                "angle": c["repo_fit"]["angle"],
                "timeframe": c["repo_fit"]["timeframe"],
                "fingerprint": c["repo_fit"]["fingerprint"],
                "repo_status": repo_status,
                "repo_badge": repo_badge,
                "duplicate_source": dup_source,
                "action_type": action_type,
                "is_brand_noise": is_brand_noise,
                "matched_brand": matched_brand,
                "title_fix": title_fix,
                "live_status_code": live_check["status_code"] if live_check else ("duplicate" if repo_status == "already_covered" else ("queued" if repo_status == "in_kanban" else "unique")),
                "live_site_status": live_check["status_label"] if live_check else repo_badge,
                "live_similarity": live_check["similarity"] if live_check else 0,
                "live_matched_title": live_check["matched_title"] if live_check else (dup_source or "—"),
                "live_matched_url": live_check["matched_url"] if live_check else "",
                "source_label": c.get("source_label", "Google US"),
                "channels": c.get("channels", ["google"]),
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

    recommendations = build_search_recommendations(
        clusters=final_clusters,
        raw_keywords=raw_keywords,
        seeds=seeds or [],
        anchor_keyword=trends_meta.get("anchor", profile.get("anchor_keyword", "")),
        brand_patterns=brand_patterns,
    )

    return {
        "trends_status": trends_meta.get("status", "disabled"),
        "anchor_keyword": trends_meta.get("anchor", profile.get("anchor_keyword", "")),
        "clusters": final_clusters,
        "recommendations": recommendations,
        "brand_noise_count": sum(1 for c in final_clusters if c.get("is_brand_noise")),
        "title_fix_count": sum(1 for c in final_clusters if c.get("title_fix")),
    }


def build_search_recommendations(
    clusters: list[dict[str, Any]],
    raw_keywords: list[dict[str, Any]],
    seeds: list[str],
    anchor_keyword: str,
    brand_patterns: dict[str, tuple[str, ...]] | None = None,
) -> dict[str, Any]:
    """Generate data-evidenced Top Keyword Picks + In-Search Sub-Topic Modifier Radar."""
    non_brand = [c for c in clusters if not c.get("is_brand_noise")]
    eligible = [
        c for c in non_brand
        if c["repo_status"] not in {"already_covered", "in_kanban"}
    ]
    if not eligible:
        eligible = list(non_brand or clusters)

    total_harvested = len(raw_keywords)
    top_picks: list[dict[str, Any]] = []
    used_primaries: set[str] = set()

    def _format_pick(c: dict[str, Any], badge_title: str, archetype: str, headline_reason: str) -> dict[str, Any]:
        wc = len(c["primary_keyword"].split())
        evidence_points = [
            f"Demand Rank: Top {c['relevance_top_pct']}% of {total_harvested} queries (Chrome Rel {c['chrome_relevance']}, Suggest Slot #{c['best_rank']})",
        ]
        if c.get("trends_score") is not None:
            evidence_points.append(
                f"Google Trends: {c['trends_score']}/100 vs '{anchor_keyword}' ({c['trend_badge']})"
            )
        else:
            evidence_points.append(
                f"Cross-Prompt Signal: Surfaced across {c['hit_count']} expansion prompt(s), {c['member_count']} cluster variants"
            )
        evidence_points.append(
            f"Specificity: {wc}-word {c['intent']} ({c['attainability_score']}/100 attainability)"
        )
        if c["pillar_links"] or c["matched_widgets"]:
            p_cnt = len(c["pillar_links"])
            w_list = ", ".join(w["url"] for w in c["matched_widgets"]) or "none"
            evidence_points.append(
                f"Repo Synergy: {c['repo_badge']} · {p_cnt} upward pillar link(s) · CTA: {w_list}"
            )
        else:
            evidence_points.append(f"Repo Status: {c['repo_badge']} (0% overlap with protected pages)")

        # Top 3 sub-keywords recommended inside this article
        sub_recs = [
            {"keyword": r["keyword"], "role": r["role"], "chrome_relevance": r["chrome_relevance"]}
            for r in (c.get("recommended_keywords") or [])[1:4]
        ]

        return {
            "archetype": archetype,
            "badge_title": badge_title,
            "primary_keyword": c["primary_keyword"],
            "opportunity_score": c["opportunity_score"],
            "suggested_slug": c["suggested_slug"],
            "angle": c["angle"],
            "intent": c["intent"],
            "headline_reason": headline_reason,
            "evidence_points": evidence_points,
            "sub_keywords": sub_recs,
        }

    # 1. #1 Best Overall Keyword Pick
    if eligible:
        best = eligible[0]
        used_primaries.add(best["primary_keyword"])
        top_picks.append(
            _format_pick(
                best,
                "🥇 #1 Best Overall Keyword",
                "best_overall",
                f"Highest combined Opportunity Score ({best['opportunity_score']}/100) balancing demand, ranking ease, and repo fit.",
            )
        )

    # 2. Fastest Quick-Win / Long-Tail Snippet Pick
    remaining = [c for c in eligible if c["primary_keyword"] not in used_primaries]
    if remaining:
        quick = max(
            remaining,
            key=lambda c: (
                c["attainability_score"] * 0.62
                + c["demand_score"] * 0.38
                + (8.0 if c["intent"] == "Question / PAA" else 0.0)
            ),
        )
        used_primaries.add(quick["primary_keyword"])
        top_picks.append(
            _format_pick(
                quick,
                "⚡ Best Quick-Win Long-Tail",
                "quick_win",
                f"Strongest fast-ranking specificity ({quick['attainability_score']}/100 attainability) for newer domains & Featured Snippets.",
            )
        )

    # 3. Highest Demand / Momentum Pick
    remaining2 = [c for c in eligible if c["primary_keyword"] not in used_primaries]
    if remaining2:
        hot = max(
            remaining2,
            key=lambda c: (
                c["demand_score"]
                + (15.0 if c.get("momentum_ratio", 1.0) >= 1.2 else 0.0)
                + c["hit_count"] * 2.5
            ),
        )
        used_primaries.add(hot["primary_keyword"])
        top_picks.append(
            _format_pick(
                hot,
                "🔥 Top Demand / Momentum Pick",
                "high_demand",
                f"Peak search interest signal ({hot['demand_score']}/100 demand, {hot['trend_badge']}) among unwritten angles.",
            )
        )

    # 4. In-Search Sub-Topic Modifier Radar (aggregates non-seed modifier tokens across all raw suggestions)
    seed_tokens: set[str] = set()
    primary_seed = seeds[0].strip().lower() if seeds else ""
    for s in seeds:
        seed_tokens.update(re.sub(r"[^a-z0-9\s]+", " ", s.lower()).split())

    mod_stats: dict[str, dict[str, Any]] = {}
    for row in raw_keywords:
        kw = row["keyword"]
        if brand_patterns and detect_competitor_brand_noise(kw, brand_patterns)["is_brand_noise"]:
            continue
        rel = int(row.get("chrome_relevance") or 600)
        tokens = [
            t for t in re.sub(r"[^a-z0-9\s]+", " ", kw.lower()).split()
            if len(t) >= 3 and t not in STOPWORDS and t not in seed_tokens
        ]
        for tok in set(tokens):
            entry = mod_stats.get(tok)
            if not entry:
                mod_stats[tok] = {
                    "modifier": tok,
                    "query_count": 1,
                    "rel_sum": rel,
                    "max_relevance": rel,
                    "best_example": kw,
                }
            else:
                entry["query_count"] += 1
                entry["rel_sum"] += rel
                if rel > entry["max_relevance"]:
                    entry["max_relevance"] = rel
                    entry["best_example"] = kw

    modifier_radar: list[dict[str, Any]] = []
    for tok, st in mod_stats.items():
        if st["query_count"] < 2:
            continue
        avg_rel = int(round(st["rel_sum"] / st["query_count"]))
        drill_seed = f"{primary_seed} {tok}".strip() if primary_seed else st["best_example"]
        modifier_radar.append(
            {
                "modifier": tok,
                "query_count": st["query_count"],
                "avg_relevance": avg_rel,
                "max_relevance": st["max_relevance"],
                "best_example": st["best_example"],
                "drilldown_seed": drill_seed,
                "power_score": round(st["query_count"] * (avg_rel / 100.0), 1),
            }
        )

    modifier_radar.sort(key=lambda m: (m["power_score"], m["avg_relevance"]), reverse=True)

    return {
        "total_evaluated_queries": total_harvested,
        "eligible_cluster_count": len(eligible),
        "top_picks": top_picks,
        "modifier_radar": modifier_radar[:10],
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
