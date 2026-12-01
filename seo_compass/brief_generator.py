"""1-Click SEO Content Brief & Antigravity Prompt Generator.

Enforces the Pillar-Safe Linking Rule:
- Existing finished pillar articles are NEVER edited or rewritten.
- The new article links UPWARD to relevant pillar articles + interactive widgets.
- Only central index/hub files (e.g. pages/articles.html, sitemap.xml) receive the new entry.
"""

from __future__ import annotations

from typing import Any


def generate_content_brief(
    cluster: dict[str, Any],
    profile: dict[str, Any],
    serp_data: dict[str, Any] | None = None,
    article_keywords: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a structured SEO Content Brief + copy-ready Antigravity implementation prompt."""
    pk = cluster.get("primary_keyword", "").strip()
    brand = profile.get("name", "Project")
    domain = profile.get("domain", "https://example.com").rstrip("/")
    slug = cluster.get("suggested_slug") or f"articles/{pk.replace(' ', '-')}.html"
    canonical_url = f"{domain}/{slug.lstrip('/')}"

    seo_title = _craft_seo_title(pk, brand)
    meta_desc = _craft_meta_description(pk, cluster, brand)

    supporting = list(cluster.get("supporting_keywords") or [])
    questions = list(cluster.get("question_keywords") or [])
    pillars = cluster.get("pillar_links") or []
    widgets = cluster.get("matched_widgets") or []
    hub_pages = profile.get("central_hub_pages") or ["pages/articles.html", "sitemap.xml"]

    ak_groups = (article_keywords or {}).get("groups") or {}
    ak_h2_selected = [k for k in ak_groups.get("h2", []) if k.get("selected", True)]
    ak_sem_selected = [k for k in ak_groups.get("semantic", []) if k.get("selected", True)]
    ak_faq_selected = [k for k in ak_groups.get("faq", []) if k.get("selected", True)]

    ak_h2 = [k["keyword"] for k in ak_h2_selected]
    ak_sem = [k["keyword"] for k in ak_sem_selected]
    ak_faq = [k["keyword"] for k in ak_faq_selected]

    if ak_faq:
        questions = ak_faq
    if ak_sem:
        supporting = ak_sem

    # Extract competitor heading inspiration if SERP Peek was run
    competitor_h2s: list[str] = []
    if serp_data and serp_data.get("results"):
        for r in serp_data["results"][:4]:
            for h in r.get("headings", []):
                if h not in competitor_h2s and len(competitor_h2s) < 8:
                    competitor_h2s.append(h)

    h2_outline = _build_h2_outline(
        pk,
        cluster.get("angle", ""),
        supporting,
        questions,
        competitor_h2s,
        widgets,
        keyword_h2s=ak_h2,
    )

    # Assemble Markdown Content Brief
    md_lines: list[str] = [
        f"# SEO Content Brief: {pk.title()}",
        "",
        f"- **Project Profile:** {brand} (`{domain}`)",
        f"- **Target File Path:** `{slug}`",
        f"- **Canonical URL:** `{canonical_url}`",
        f"- **Primary Keyword:** `{pk}`",
        f"- **Search Intent:** {cluster.get('intent', 'Informational')} ({cluster.get('funnel', '')})",
        f"- **Opportunity Score:** {cluster.get('opportunity_score', 0)} / 100 ({cluster.get('repo_badge', '')})",
        f"- **Angle Fingerprint:** `{cluster.get('fingerprint', '')}`",
        "",
        "---",
        "",
        "## 1. Metadata & On-Page Tags",
        f"- **`<title>` ({len(seo_title)} chars):** `{seo_title}`",
        f"- **`<meta name=\"description\">` ({len(meta_desc)} chars):** `{meta_desc}`",
        f"- **`<h1>`:** `{pk.title()}: Complete Guide & Insights`",
        "- **Schema.org JSON-LD:** `Article` + `FAQPage` (for the FAQ section below)",
        "",
        "## 2. Recommended In-Article Keywords (Data-Backed)",
        f"- **Primary Focus Keyword (use in `<title>`, `<h1>`, first 100 words, and 1 `<h2>`):** `{pk}`",
    ]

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

    # Ready-to-paste Antigravity prompt incorporating the selected in-article keywords!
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
        f"Match the exact visual styling, head tags, consent script, and layout of existing articles in `{profile.get('repo_path') or 'the project'}`. "
        f"Use title \"{seo_title}\" and meta description \"{meta_desc}\". "
        f"Include Article + FAQPage JSON-LD schema, upward internal links to [{pillar_list_str}], "
        f"and an interactive CTA linking to [{widget_list_str}]. "
        f"Do NOT modify existing pillar articles; only register the new article card in {', '.join(hub_pages)}."
    )

    md_lines.extend(
        [
            "",
            "---",
            "",
            "## 5. Copy-Paste Antigravity Build Prompt",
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
    """Render selected in-article keyword recommendations with SERP & Suggest data proof."""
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
            ev = k.get("evidence", "")
            lines.append(
                f"| `{_md_cell(k['keyword'])}` | **{score}** | {_md_cell(ev)} | {_md_cell(k.get('usage', ''))} |"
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
