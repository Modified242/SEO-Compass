"""1-Click SEO Content Brief, Multi-Provider LLM Strategy Cascade & JSON-LD Schema Generator.

Enforces the Pillar-Safe Linking Rule:
- Existing finished pillar articles are NEVER edited or rewritten.
- The new article links UPWARD to relevant pillar articles + interactive widgets.
- Only central index/hub files (e.g. pages/articles.html, sitemap.xml) receive the new entry.
"""

from __future__ import annotations

import json
from typing import Any

from .llm_cascade import CascadeResult, LLMCascadeClient
from .schema_validator import generate_astrology_json_ld, validate_json_ld_payload


def generate_content_brief(
    cluster: dict[str, Any],
    profile: dict[str, Any],
    serp_data: dict[str, Any] | None = None,
    article_keywords: dict[str, Any] | None = None,
    llm_client: LLMCascadeClient | None = None,
    use_llm_cascade: bool = True,
    related_live_articles: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build a structured SEO Content Brief + LLM Strategy + Validated JSON-LD + Antigravity Prompt."""
    pk = str(cluster.get("primary_keyword") or "").strip()
    brand = str(profile.get("name") or "Project")
    domain = str(profile.get("domain") or "https://example.com").rstrip("/")
    slug = str(cluster.get("suggested_slug") or f"articles/{pk.replace(' ', '-')}.html")
    canonical_url = f"{domain}/{slug.lstrip('/')}"
    angle = str(cluster.get("angle") or "general")

    seo_title = _craft_seo_title(pk, brand)
    meta_desc = _craft_meta_description(pk, cluster, brand)

    supporting = list(cluster.get("supporting_keywords") or [])
    questions = list(cluster.get("question_keywords") or [])
    pillars = list(cluster.get("pillar_links") or [])
    widgets = list(cluster.get("matched_widgets") or [])
    hub_pages = list(profile.get("central_hub_pages") or ["pages/articles.html", "sitemap.xml"])

    ak_groups = (article_keywords or {}).get("groups") or {}
    ak_h2_selected = [k for k in ak_groups.get("h2", []) if k.get("selected", True)]
    ak_sem_selected = [k for k in ak_groups.get("semantic", []) if k.get("selected", True)]
    ak_faq_selected = [k for k in ak_groups.get("faq", []) if k.get("selected", True)]

    ak_h2 = [str(k["keyword"]) for k in ak_h2_selected]
    ak_sem = [str(k["keyword"]) for k in ak_sem_selected]
    ak_faq = [str(k["keyword"]) for k in ak_faq_selected]

    if ak_faq:
        questions = ak_faq
    if ak_sem:
        supporting = ak_sem

    competitor_h2s: list[str] = []
    if serp_data and serp_data.get("results"):
        for r in serp_data["results"][:4]:
            for h in r.get("headings", []):
                if h not in competitor_h2s and len(competitor_h2s) < 8:
                    competitor_h2s.append(str(h))

    h2_outline = _build_h2_outline(
        pk, angle, supporting, questions, competitor_h2s, widgets, keyword_h2s=ak_h2
    )

    # Multi-Provider LLM Strategy Cascade (Groq -> OpenRouter -> Gemini -> Local Deterministic)
    cascade = llm_client or LLMCascadeClient()
    all_in_topic = ak_h2 + ak_sem
    if use_llm_cascade:
        llm_strategy: CascadeResult = cascade.synthesize_brief_strategy(
            primary_keyword=pk,
            brand_name=brand,
            angle=angle,
            in_topic_keywords=all_in_topic or supporting,
            competitor_h2s=competitor_h2s,
        )
    else:
        llm_strategy = cascade._deterministic_fallback(
            pk, brand, angle, all_in_topic or supporting, []
        )

    # Generate & validate structured JSON-LD for this brief
    schema_kind = (
        "astrological_event"
        if angle == "lunar_event"
        else ("daily_horoscope" if angle == "daily_forecast" else "article")
    )
    faq_pairs = [
        {
            "question": q.rstrip("?") + "?",
            "answer": f"[40–60 word verified editorial answer addressing '{q.rstrip('?')}']",
        }
        for q in questions[:4]
    ]
    json_ld_doc = generate_astrology_json_ld(
        schema_kind=schema_kind,
        profile=profile,
        data={
            "slug": slug,
            "url": canonical_url,
            "headline": seo_title,
            "description": meta_desc,
            "start_date": cluster.get("event_start_date"),
            "event_name": cluster.get("event_title") or pk.title(),
            "faqs": faq_pairs,
        },
    )
    schema_validation = validate_json_ld_payload(json_ld_doc)

    # Assemble Markdown Content Brief
    extra_meta_lines: list[str] = []
    if cluster.get("trend_tag"):
        extra_meta_lines.append(f"- **Seasonality / Timing:** {cluster['trend_tag']}")
    if cluster.get("source_label") or cluster.get("source"):
        extra_meta_lines.append(f"- **Discovery Channel(s):** `{cluster.get('source_label') or cluster.get('source')}`")
    if cluster.get("competitor_url"):
        extra_meta_lines.append(f"- **Competitor Reference (Topic Idea Only):** `{cluster['competitor_url']}`")
    if cluster.get("live_status_code") == "duplicate":
        extra_meta_lines.append(
            f"- **⚠️ Live Duplicate Warning ({cluster.get('live_similarity', 80)}%):** "
            f"`{cluster.get('live_matched_title', '')}` ({cluster.get('live_matched_url', '')})"
        )
    elif cluster.get("live_status_code") == "similar":
        extra_meta_lines.append(
            f"- **🟠 Overlap Advisory ({cluster.get('live_similarity', 60)}%):** "
            f"Differentiate from `{cluster.get('live_matched_title', '')}` ({cluster.get('live_matched_url', '')})"
        )

    md_lines: list[str] = [
        f"# SEO Content Brief: {pk.title()}",
        "",
        f"- **Project Profile:** {brand} (`{domain}`)",
        f"- **Target File Path:** `{slug}`",
        f"- **Canonical URL:** `{canonical_url}`",
        f"- **Primary Keyword:** `{pk}`",
        f"- **Search Intent:** {cluster.get('intent', 'Informational')} ({cluster.get('funnel', '')})",
        f"- **Opportunity Score:** {cluster.get('opportunity_score', 0)} / 100 ({cluster.get('repo_badge', '')})",
        f"- **Strategy Engine:** `{llm_strategy['provider_used']}` (`{llm_strategy['model_used']}`)",
        *extra_meta_lines,
        "",
        "---",
        "",
        "## 1. Metadata & Editorial Strategy",
        f"- **`<title>` ({len(seo_title)} chars):** `{seo_title}`",
        f"- **`<meta name=\"description\">` ({len(meta_desc)} chars):** `{meta_desc}`",
        f"- **`<h1>`:** `{pk.title()}: Complete Guide & Insights`",
        f"- **Editorial Hook:** {llm_strategy['editorial_hook']}",
        f"- **Differentiation Angle:** {llm_strategy['differentiation_angle']}",
    ]

    if llm_strategy.get("section_talking_points"):
        md_lines.append("- **Key Talking Points:**")
        for tp in llm_strategy["section_talking_points"]:
            md_lines.append(f"  - {tp}")

    md_lines.extend(
        [
            "",
            "## 2. Recommended In-Article Keywords (Data-Backed)",
            f"- **Primary Focus Keyword (use in `<title>`, `<h1>`, first 100 words, and 1 `<h2>`):** `{pk}`",
        ]
    )

    if ak_groups:
        md_lines.extend(
            _render_article_keyword_tables(
                article_keywords or {},
                ak_h2_selected,
                ak_sem_selected,
                ak_faq_selected,
            )
        )
    else:
        if supporting:
            md_lines.append("- **Supporting Semantic Concepts (weave naturally into body copy):**")
            for s in supporting:
                md_lines.append(f"  - `{s}`")
        if questions:
            md_lines.append("- **Reader FAQ Questions (answer concisely in 40–60 words):**")
            for q in questions:
                md_lines.append(f"  - `{q}`")

    md_lines.extend(["", "## 3. Recommended Article Structure (`<h2>` Outline)"])
    for idx, heading in enumerate(h2_outline, 1):
        md_lines.append(f"{idx}. **{heading}**")

    if competitor_h2s:
        md_lines.extend(["", "### Live SERP Competitor Subheadings (Reference Only — Improve & Differentiate)"])
        for ch in competitor_h2s[:6]:
            md_lines.append(f"- *{ch}*")

    md_lines.extend(
        [
            "",
            "## 4. Pillar-Safe Internal Linking Plan",
            "> **Editorial Rule:** Keep existing finished pillar articles **100% untouched**. Build authority via upward links inside this new article + central hub listing only.",
            "",
            "### A. Upward Links to Include *Inside* This New Article:",
        ]
    )
    if pillars:
        for p in pillars:
            md_lines.append(f"- Link to **`{p['rel_path']}`** ({p['title']})")
    elif related_live_articles:
        for la in related_live_articles[:4]:
            md_lines.append(f"- Link to **[{la.get('title', la.get('slug', ''))}]({la.get('url', '')})**")
    else:
        md_lines.append("- Link upward to the main homepage (`/`) and primary category hub.")

    if widgets:
        md_lines.append("")
        md_lines.append("### B. Interactive Tool CTA Blocks to Embed:")
        for w in widgets:
            md_lines.append(f"- **{w['name']} (`{w['url']}`):** {w['cta_copy']}")

    md_lines.append("")
    md_lines.append("### C. Central Index Files to Register This New Article:")
    for hp in hub_pages:
        md_lines.append(f"- Add article card / URL entry in `{hp}`")

    md_lines.extend(
        [
            "",
            f"## 5. Validated JSON-LD Structured Data (`{', '.join(schema_validation['detected_types'])}`)",
            f"- **Schema.org Valid:** `{schema_validation['schema_org_valid']}` · **Google Rich-Result Eligible:** `{schema_validation['google_rich_result_eligible']}`",
            "```json",
            json.dumps(json_ld_doc, indent=2, ensure_ascii=False),
            "```",
        ]
    )

    pillar_list_str = ", ".join(p["rel_path"] for p in pillars) if pillars else "index.html"
    widget_list_str = ", ".join(f"{w['name']} ({w['url']})" for w in widgets) if widgets else "homepage CTA"
    keyword_instructions = ""
    if ak_h2:
        keyword_instructions += f"Dedicate <h2> subtopic sections to these in-topic concepts: {'; '.join(ak_h2)}. "
    if ak_sem:
        keyword_instructions += f"Naturally weave these in-article semantic entities & terms into the body paragraphs (1–2x each, zero keyword stuffing): {', '.join(ak_sem)}. "
    if ak_faq:
        keyword_instructions += f"Answer these real reader questions in a 40–60 word FAQ section with FAQPage schema: {'; '.join(ak_faq)}. "

    agy_prompt = (
        f"Create a new SEO-optimized article at `{slug}` for {brand} targeting the primary keyword "
        f"\"{pk}\""
        + ("" if ak_groups else f" (supporting keywords: {', '.join(supporting[:5]) or 'none'})")
        + ". "
        f"{keyword_instructions}"
        f"Match the exact visual styling, head tags, consent script, OpenGraph/Twitter summary_large_image tags, and layout of existing articles in `{profile.get('repo_path') or 'the project'}`. "
        f"Use title \"{seo_title}\" and meta description \"{meta_desc}\". "
        f"Include the validated {', '.join(schema_validation['detected_types'])} JSON-LD schema, upward internal links to [{pillar_list_str}], "
        f"and an interactive CTA linking to [{widget_list_str}]. "
        f"Do NOT modify existing pillar articles; only register the new article card in {', '.join(hub_pages)}."
    )

    md_lines.extend(
        [
            "",
            "---",
            "",
            "## 6. Copy-Paste Antigravity Build Prompt",
            "```text",
            agy_prompt,
            "```",
        ]
    )

    brief_markdown = "\n".join(md_lines)
    return {
        "primary_keyword": pk,
        "suggested_slug": slug,
        "seo_title": seo_title,
        "meta_description": meta_desc,
        "h2_outline": h2_outline,
        "article_keywords": article_keywords,
        "llm_strategy": llm_strategy,
        "json_ld": json_ld_doc,
        "schema_validation": schema_validation,
        "antigravity_prompt": agy_prompt,
        "brief_markdown": brief_markdown,
    }


def _md_cell(text: str) -> str:
    return str(text).replace("|", "\\|")


def _render_article_keyword_tables(
    ak: dict[str, Any],
    h2_rows: list[dict[str, Any]],
    sem_rows: list[dict[str, Any]],
    faq_rows: list[dict[str, Any]],
) -> list[str]:
    lines: list[str] = [
        "",
        (
            f"> **In-Topic Research Telemetry:** Analyzed {ak.get('serp_docs_analyzed', 0)} ranking SERP articles "
            f"({ak.get('serp_concepts_mined', 0)} competitor sub-concepts mined) + {ak.get('domain_concepts_seeded', 0)} domain entities, "
            f"validated across {ak.get('suggest_prompts_run', 0)} Google Chrome Suggest prompts (`{ak.get('autocomplete_status', 'n/a')}`)."
        ),
    ]

    sections = [
        ("A. Subtopic `<h2>` Keywords (Dedicate a Section)", h2_rows),
        ("B. Must-Include In-Topic Concepts & Entities (Body Copy)", sem_rows),
        ("C. Reader Questions for `FAQPage` Schema", faq_rows),
    ]
    for title, rows in sections:
        if not rows:
            continue
        lines.extend(
            [
                "",
                f"### {title}",
                "| Recommended In-Article Keyword | Topic Score | Data Proof (SERP Coverage & Search Demand) | Placement Guidance |",
                "| :--- | :---: | :--- | :--- |",
            ]
        )
        for k in rows:
            score = k.get("topic_score", k.get("recommendation_score", 80))
            ev = str(k.get("evidence") or "")
            lines.append(
                f"| `{_md_cell(str(k['keyword']))}` | **{score}** | {_md_cell(ev)} | {_md_cell(str(k.get('usage') or ''))} |"
            )

    return lines


def _craft_seo_title(pk: str, brand: str) -> str:
    base = pk.title()
    candidate = f"{base}: Meaning, Insights & Guide | {brand}"
    if len(candidate) <= 62:
        return candidate
    short = f"{base} | {brand}"
    if len(short) <= 62:
        return short
    return base[:59] + "..."


def _craft_meta_description(pk: str, cluster: dict[str, Any], brand: str) -> str:
    widgets = cluster.get("matched_widgets") or []
    cta_tail = f" Try our free interactive tool at {brand}." if widgets else f" Read the complete cosmic guide on {brand}."
    core = f"Discover everything about {pk}, including key meanings, practical takeaways, and expert insights."
    combined = core + cta_tail
    if len(combined) <= 158:
        return combined
    return combined[:155].rstrip() + "..."


def _build_h2_outline(
    pk: str,
    angle: str,
    supporting: list[str],
    questions: list[str],
    competitor_h2s: list[str],
    widgets: list[dict[str, str]],
    keyword_h2s: list[str] | None = None,
) -> list[str]:
    title_pk = pk.title()
    keyword_h2s = keyword_h2s or []
    if angle == "lunar_event":
        outline = [
            f"When Is the {title_pk} & Key Astrological Degrees",
            f"Core Spiritual & Astrological Meaning of the {title_pk}",
            "Major Planetary Aspects Shaping This Lunation",
            f"How {title_pk} Affects Each Zodiac Sign (All 12 Signs)",
            "Rituals, Intentions & What to Manifest vs. Release",
        ]
    elif angle == "tarot":
        outline = [
            f"Which Tarot Card Represents {title_pk}? (Core Correspondence)",
            "Symbolism, Alchemy & Esoteric Astrological Meaning",
            "Upright vs. Reversed Interpretation in Readings",
            "Minor Arcana Decans & Ruling Planetary Connections",
            "3-Card Tarot Spread You Can Try Right Now",
        ]
    elif angle == "compatibility":
        outline = [
            f"How {title_pk} Works in Love & Relationships",
            "Best Zodiac Matches (Fire & Air Synergy)",
            "Most Challenging Matches & Polar Opposite Dynamics",
            "Beyond Sun Signs: Moon, Venus & Mars Natal Synastry",
        ]
    elif angle == "horoscope_reading_method":
        outline = [
            f"{title_pk}: The Short Answer",
            "Sun Sign vs. Rising Sign (Ascendant): What Each Reveals",
            "Why Professional Astrologers Write Horoscopes Using Whole-Sign Houses",
            "Step-by-Step: How to Read Both Signs Together for Daily Accuracy",
        ]
    else:
        outline = [
            f"What Does {title_pk} Mean? Core Overview",
            f"Key Traits, Themes & Real-Life Expressions of {title_pk}",
        ]
        if not keyword_h2s:
            for s in supporting[:2]:
                outline.append(s.title())

    if keyword_h2s:
        outline = outline[:3] + [kw.title() for kw in keyword_h2s[:4]]

    if widgets:
        outline.append(f"Interactive Practice: {widgets[0]['name']}")

    if questions:
        outline.append(f"Frequently Asked Questions ({questions[0].rstrip('?')}?)")
    else:
        outline.append(f"Frequently Asked Questions About {title_pk}")

    return outline
