"""Hub & Spokes Topical SEO Cluster Coverage Matrix & Pillar Architecture Generator."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from .site_monitor import extract_core_tokens

CLUSTER_ANCHORS: list[str] = [
    "mercury retrograde", "venus retrograde", "saturn return", "full moon", "new moon",
    "solar eclipse", "lunar eclipse", "synastry", "compatibility", "tarot spread",
    "8th house", "12th house", "7th house", "10th house", "natal chart", "north node",
    "lilith", "chiron", "pluto", "aries", "taurus", "gemini", "cancer", "leo",
    "virgo", "libra", "scorpio", "sagittarius", "capricorn", "aquarius", "pisces",
]


def build_hub_clusters(
    records: list[dict[str, Any]],
    custom_anchors: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Group multi-channel & competitor topics into Hub & Spokes SEO Clusters with site coverage metrics."""
    if not records:
        return []

    anchors = custom_anchors if custom_anchors is not None else CLUSTER_ANCHORS
    buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
    seen_keys: set[str] = set()

    for rec in records:
        topic = str(rec.get("topic") or rec.get("primary_keyword") or "").strip()
        if not topic:
            continue
        t_low = topic.lower()
        if t_low in seen_keys:
            continue
        seen_keys.add(t_low)

        matched_anchor: str | None = None
        for anchor in anchors:
            if anchor in t_low:
                matched_anchor = anchor.title()
                break

        if not matched_anchor:
            core_words = extract_core_tokens(t_low)
            if len(core_words) >= 2:
                matched_anchor = f"{core_words[0].title()} {core_words[1].title()}"
            elif core_words:
                matched_anchor = core_words[0].title()
            else:
                matched_anchor = "General Topic Hub"

        norm_status = rec.get("status_code")
        if not norm_status:
            repo_st = rec.get("repo_status")
            if repo_st == "already_covered":
                norm_status = "duplicate"
            elif repo_st == "in_kanban":
                norm_status = "queued"
            else:
                norm_status = "unique"

        normalized_item = {
            "topic": topic,
            "score": int(round(float(rec.get("score") or rec.get("opportunity_score") or 50))),
            "source": str(rec.get("source") or "Google US"),
            "intent": str(rec.get("intent") or "Informational"),
            "trend_tag": str(rec.get("trend_tag") or rec.get("trend_badge") or "🌲 Evergreen"),
            "status_code": norm_status,
            "matched_article": str(rec.get("matched_article") or rec.get("duplicate_source") or "—"),
            "matched_url": str(rec.get("matched_url") or ""),
            "competitor_url": str(rec.get("competitor_url") or ""),
        }
        buckets[matched_anchor].append(normalized_item)

    clusters: list[dict[str, Any]] = []
    for hub_name, items in buckets.items():
        items.sort(key=lambda x: x["score"], reverse=True)
        total_cnt = len(items)
        unique_items = [i for i in items if i["status_code"] == "unique"]
        queued_items = [i for i in items if i["status_code"] == "queued"]
        live_items = [i for i in items if i["status_code"] in ("duplicate", "similar")]
        coverage_pct = int(round(((len(live_items) + len(queued_items)) / total_cnt) * 100)) if total_cnt else 0
        avg_demand = int(round(sum(i["score"] for i in items) / total_cnt)) if total_cnt else 0

        pillar_candidate = unique_items[0]["topic"] if unique_items else items[0]["topic"]
        clusters.append(
            {
                "cluster_name": hub_name,
                "total_topics": total_cnt,
                "unique_count": len(unique_items),
                "queued_count": len(queued_items),
                "existing_count": len(live_items),
                "coverage_pct": coverage_pct,
                "avg_score": avg_demand,
                "pillar_topic": pillar_candidate,
                "items": items,
            }
        )

    clusters.sort(key=lambda c: (c["unique_count"], c["avg_score"]), reverse=True)
    return clusters


def generate_hub_cluster_brief(cluster: dict[str, Any], brand_name: str = "Astro Insight") -> str:
    """Build a complete Hub & Spokes Architecture Plan for a selected topical hub."""
    items = cluster.get("items") or []
    unique_spokes = [i for i in items if i.get("status_code") == "unique"]
    queued_spokes = [i for i in items if i.get("status_code") == "queued"]
    existing_spokes = [i for i in items if i.get("status_code") in ("duplicate", "similar")]

    new_list = "\n".join(
        f"   {idx + 1}. [NEW GAP] {it['topic']} (Score: {it['score']}/100 | {it['source']} | {it.get('trend_tag', '')})"
        for idx, it in enumerate(unique_spokes[:15])
    ) or "   All discovered topics in this cluster are already live or queued!"

    queued_list = "\n".join(
        f"   - [IN KANBAN] {it['topic']} ({it.get('matched_article', '')})"
        for it in queued_spokes[:8]
    ) or "   - None currently queued."

    existing_list = "\n".join(
        f"   - [LIVE] {it.get('matched_article', it['topic'])} -> {it.get('matched_url', '')}"
        for it in existing_spokes[:8]
    ) or "   - No live articles in this hub yet."

    pillar = str(cluster.get("pillar_topic") or cluster.get("cluster_name") or "").title()
    return (
        f"=== SEO TOPIC CLUSTER ARCHITECTURE (HUB & SPOKES) — {brand_name.upper()} ===\n"
        f"Cluster Hub Name: {cluster.get('cluster_name')}\n"
        f"Site Coverage: {cluster.get('coverage_pct', 0)}% "
        f"({cluster.get('existing_count', 0)} live · {cluster.get('queued_count', 0)} queued / {cluster.get('total_topics', 0)} total)\n"
        f"Recommended Pillar Page (Main Guide): {pillar}\n\n"
        f"1. CONTENT GAP — NEW ARTICLES TO CREATE ({len(unique_spokes)} missing spokes):\n"
        f"{new_list}\n\n"
        f"2. CURRENTLY IN KANBAN / WORK QUEUE ({len(queued_spokes)}):\n"
        f"{queued_list}\n\n"
        f"3. ALREADY PUBLISHED ON SITE (Link all new spokes UPWARD to these — Pillar-Safe Rule):\n"
        f"{existing_list}\n\n"
        f"4. INTERNAL LINKING ARCHITECTURE:\n"
        f"   Keep finished pillar articles untouched. Every new spoke article must link up to the Pillar Page\n"
        f"   ('{pillar}') and cross-link to 2 related articles within the '{cluster.get('cluster_name')}' hub."
    )
