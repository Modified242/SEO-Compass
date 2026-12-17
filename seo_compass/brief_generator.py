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
    brief_mode: str | None = None,
) -> dict[str, Any]:
    """Build a structured SEO Content Brief + LLM Strategy + Validated JSON-LD + Antigravity Prompt."""
    pk = str(cluster.get("primary_keyword") or "").strip()
    brand = str(profile.get("name") or "Project")
    domain = str(profile.get("domain") or "https://example.com").rstrip("/")
    title_fix = cluster.get("title_fix") if isinstance(cluster.get("title_fix"), dict) else None
    action_type = str(
        brief_mode
        or cluster.get("action_type")
        or ("title_fix" if title_fix else "new_page")
    )
    slug = (
        str(title_fix.get("rel_path"))
        if action_type == "title_fix" and title_fix and title_fix.get("rel_path")
        else str(cluster.get("suggested_slug") or f"articles/{pk.replace(' ', '-')}.html")
    )
    canonical_url = f"{domain}/{slug.lstrip('/')}"
    angle = str(cluster.get("angle") or "general")
    serp_xray = (
        serp_data.get("serp_xray")
        if isinstance(serp_data, dict) and isinstance(serp_data.get("serp_xray"), dict)
        else None
    )

    seo_title = (
        str(title_fix.get("suggested_title") or "")
        if action_type == "title_fix" and title_fix and title_fix.get("suggested_title")
        else _craft_seo_title(pk, brand)
    )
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
    if title_fix:
        missing_joined = ", ".join(f"`{w}`" for w in (title_fix.get("missing_title_words") or []))
        extra_meta_lines.append(
            f"- **Title-Fix Quick Win (`{title_fix.get('rel_path', '')}`):** "
            f"Existing page is missing {missing_joined} in `<title>` (Current: `{title_fix.get('existing_title', '')}`)"
        )
    if serp_xray and int(serp_xray.get("analyzed_count") or 0) > 0:
        extra_meta_lines.append(
            f"- **SERP Weakness X-Ray:** **{serp_xray.get('beatable_score', 0)}/100 ({serp_xray.get('beatable_label', '')})** — "
            f"{serp_xray.get('ugc_count', 0)} UGC/Forums · {serp_xray.get('weak_title_count', 0)} Weak Titles · "
            f"{serp_xray.get('stale_year_count', 0)} Stale Years · {serp_xray.get('mega_authority_count', 0)} Giants"
        )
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

    if serp_xray and serp_xray.get("signals"):
        md_lines.extend(
            [
                "",
                f"### SERP Weakness X-Ray (`Beatable Score: {serp_xray.get('beatable_score', 0)}/100 — {serp_xray.get('beatable_label', '')}`)",
            ]
        )
        for sig in serp_xray["signals"]:
            md_lines.append(f"- {sig}")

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

    pillar_list_str = ", ".join(p["rel_path"] for p in pillars) if pillars else ""
    if not pillar_list_str and related_live_articles:
        pillar_list_str = ", ".join(
            str(la.get("url") or la.get("slug") or "")
            for la in related_live_articles[:4]
            if la.get("url") or la.get("slug")
        )
    if not pillar_list_str:
        pillar_list_str = "index.html"
    widget_list_str = ", ".join(f"{w['name']} ({w['url']})" for w in widgets) if widgets else "homepage CTA"

    agy_prompt = _build_antigravity_prompt(
        pk=pk,
        brand=brand,
        repo_path=str(profile.get("repo_path") or "the project"),
        slug=slug,
        seo_title=seo_title,
        meta_desc=meta_desc,
        h2_outline=h2_outline,
        ak_h2=ak_h2,
        ak_sem=ak_sem,
        ak_faq=ak_faq,
        supporting=supporting,
        has_ak_groups=bool(ak_groups),
        schema_types=list(schema_validation.get("detected_types") or ["Article"]),
        pillar_list_str=pillar_list_str,
        widget_list_str=widget_list_str,
        hub_pages=hub_pages,
        serp_xray=serp_xray,
        title_fix=title_fix,
        action_type=action_type,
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
        "action_type": action_type,
        "seo_title": seo_title,
        "meta_description": meta_desc,
        "h2_outline": h2_outline,
        "article_keywords": article_keywords,
        "llm_strategy": llm_strategy,
        "json_ld": json_ld_doc,
        "schema_validation": schema_validation,
        "serp_xray": serp_xray,
        "title_fix": title_fix,
        "antigravity_prompt": agy_prompt,
        "brief_markdown": brief_markdown,
    }


def _build_antigravity_prompt(
    *,
    pk: str,
    brand: str,
    repo_path: str,
    slug: str,
    seo_title: str,
    meta_desc: str,
    h2_outline: list[str],
    ak_h2: list[str],
    ak_sem: list[str],
    ak_faq: list[str],
    supporting: list[str],
    has_ak_groups: bool,
    schema_types: list[str],
    pillar_list_str: str,
    widget_list_str: str,
    hub_pages: list[str],
    serp_xray: dict[str, Any] | None,
    title_fix: dict[str, Any] | None,
    action_type: str,
) -> str:
    """Build a structured, 1-click copy-paste Antigravity execution prompt (New Page or Title Fix)."""
    if action_type == "title_fix" and title_fix:
        missing = list(title_fix.get("missing_title_words") or [])
        missing_str = ", ".join(f'"{w}"' for w in missing)
        existing_path = str(title_fix.get("rel_path") or slug)
        existing_title = str(title_fix.get("existing_title") or "")
        proposed_title = str(title_fix.get("suggested_title") or seo_title)
        lines = [
            f"TASK: Surgical SEO Title Fix on Existing {brand} Page (Do NOT rewrite the page or alter URL/canonical)",
            f"REPO: `{repo_path}`",
            f"TARGET FILE: `{existing_path}`",
            f'TARGET QUERY: "{pk}"',
            f"MISSING TITLE WORD(S): {missing_str}",
            "",
            "EXACT METADATA UPDATE:",
            f'- Current <title>: "{existing_title}"',
            f'- Updated <title> ({len(proposed_title)} chars): "{proposed_title}"',
            f'- Updated <meta name="description"> ({len(meta_desc)} chars): "{meta_desc}"',
        ]
        if serp_xray and int(serp_xray.get("analyzed_count") or 0) > 0:
            lines.append(
                f"- SERP Opportunity: Beatable {serp_xray.get('beatable_score', 0)}/100 ({serp_xray.get('beatable_label', '')}) — "
                + "; ".join(serp_xray.get("signals") or [])
            )
        lines.extend(
            [
                "",
                "EXECUTION STEPS:",
                f"1. Edit `{existing_path}` to update `<title>`, `og:title`, `twitter:title`, and JSON-LD `headline` with the proposed title above (<= 65 chars).",
                f"2. Weave {missing_str} naturally into `<meta name=\"description\">`, `<h1>` (if natural), and the opening intro paragraph without keyword stuffing.",
                "3. Keep canonical URL, filename, existing internal links, consent script, and visual design 100% intact.",
                "4. Verify valid HTML and JSON-LD syntax after editing.",
            ]
        )
        return "\n".join(lines)

    lines = [
        f"TASK: Create a new SEO-optimized article for {brand}",
        f"REPO: `{repo_path}`",
        f"TARGET FILE: `{slug}`",
        f'PRIMARY KEYWORD: "{pk}"',
        "",
        "EXACT HEAD METADATA:",
        f'- <title> ({len(seo_title)} chars): "{seo_title}"',
        f'- <meta name="description"> ({len(meta_desc)} chars): "{meta_desc}"',
        f'- <h1>: "{pk.title()}: Complete Guide & Insights"',
        f"- JSON-LD Schema: Include validated `{', '.join(schema_types)}` structured data.",
    ]

    if serp_xray and int(serp_xray.get("analyzed_count") or 0) > 0:
        lines.extend(
            [
                "",
                f"SERP WEAKNESS X-RAY (Beatable {serp_xray.get('beatable_score', 0)}/100 — {serp_xray.get('beatable_label', '')}):",
                *[f"- {sig}" for sig in (serp_xray.get("signals") or [])],
            ]
        )

    lines.extend(["", "RECOMMENDED <h2> OUTLINE:"])
    for idx, heading in enumerate(h2_outline, 1):
        lines.append(f"{idx}. {heading}")

    kw_lines: list[str] = []
    if ak_h2:
        kw_lines.append(f"- Dedicated <h2> subtopics: {'; '.join(ak_h2)}")
    if ak_sem:
        kw_lines.append(f"- Body semantic entities (1–2x naturally, zero stuffing): {', '.join(ak_sem)}")
    elif not has_ak_groups and supporting:
        kw_lines.append(f"- Supporting keywords: {', '.join(supporting[:6])}")
    if ak_faq:
        kw_lines.append(f"- FAQPage questions (40–60 word answers): {'; '.join(ak_faq)}")
    if kw_lines:
        lines.extend(["", "IN-ARTICLE KEYWORDS:", *kw_lines])

    lines.extend(
        [
            "",
            "INTERNAL LINKING & EDITORIAL GUARDRAILS:",
            f"- Upward internal links (inside the new article): [{pillar_list_str}]",
            f"- Interactive CTA block: [{widget_list_str}]",
            f"- Register the new article ONLY in central index files: {', '.join(hub_pages)}.",
            "- Pillar-Safe Rule: Do NOT modify existing finished pillar articles.",
            f"- Match the exact visual styling, head tags, consent script, OpenGraph/Twitter summary_large_image tags, and editorial voice of existing {brand} articles (no generic AI filler).",
        ]
    )
    return "\n".join(lines)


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
