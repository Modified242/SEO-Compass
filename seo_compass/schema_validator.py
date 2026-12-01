"""JSON-LD Structured Data Generator & Validator for Astrology, Daily Horoscopes & Celestial Events.

Follows Google Search Central & Schema.org rules:
- Explicitly separates `schema_org_valid` (vocabulary/syntax validity) from
  `google_rich_result_eligible` (current Google Search feature eligibility) with clear caveats.
- Never fabricates ratings, prices, or unverified entity claims.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any, TypedDict


class SchemaValidationResult(TypedDict):
    schema_org_valid: bool
    google_rich_result_eligible: bool
    detected_types: list[str]
    errors: list[str]
    warnings: list[str]
    eligibility_caveats: list[str]


ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}(:\d{2})?(Z|[+-]\d{2}:\d{2})?)?$")


def generate_astrology_json_ld(
    schema_kind: str,
    profile: dict[str, Any],
    data: dict[str, Any],
) -> dict[str, Any]:
    """Generate clean `@graph` JSON-LD for `article`, `daily_horoscope`, or `astrological_event`."""
    domain = str(profile.get("domain") or "https://astroinsight.space").rstrip("/")
    brand = str(profile.get("name") or "Astro Insight")
    org_id = f"{domain}/#organization"
    website_id = f"{domain}/#website"

    slug = str(data.get("slug") or "articles/guide.html").lstrip("/")
    canonical_url = str(data.get("url") or f"{domain}/{slug}")
    headline = str(data.get("headline") or data.get("title") or "Cosmic Astrology Guide").strip()
    description = str(data.get("description") or f"In-depth astrological insights on {headline}.").strip()
    image_url = str(data.get("image") or f"{domain}/image/cica.webp").strip()
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    date_published = str(data.get("date_published") or now_iso)
    date_modified = str(data.get("date_modified") or date_published)

    org_node: dict[str, Any] = {
        "@type": "Organization",
        "@id": org_id,
        "name": brand,
        "url": f"{domain}/",
        "logo": {
            "@type": "ImageObject",
            "url": str(data.get("logo_url") or f"{domain}/icon/icon-192.png"),
            "width": 192,
            "height": 192,
        },
    }

    graph: list[dict[str, Any]] = [org_node]

    if schema_kind == "daily_horoscope":
        zodiac_sign = str(data.get("zodiac_sign") or "Sagittarius").title()
        article_node: dict[str, Any] = {
            "@type": "Article",
            "@id": f"{canonical_url}#horoscope",
            "mainEntityOfPage": {"@type": "WebPage", "@id": canonical_url},
            "headline": headline[:110],
            "description": description,
            "image": [image_url],
            "datePublished": date_published,
            "dateModified": date_modified,
            "author": {"@id": org_id},
            "publisher": {"@id": org_id},
            "isPartOf": {"@type": "WebSite", "@id": website_id, "name": brand, "url": f"{domain}/"},
            "about": {
                "@type": "Thing",
                "name": f"{zodiac_sign} Daily Horoscope",
                "description": f"Daily astrological transit reading for {zodiac_sign}.",
            },
        }
        graph.append(article_node)

    elif schema_kind == "astrological_event":
        start_date = str(data.get("start_date") or date_published)
        end_date = str(data.get("end_date") or start_date)
        event_name = str(data.get("event_name") or headline)
        # Include Article as primary editorial node + Event node for live virtual lunar/transit circles
        graph.append(
            {
                "@type": "Article",
                "@id": f"{canonical_url}#article",
                "mainEntityOfPage": {"@type": "WebPage", "@id": canonical_url},
                "headline": headline[:110],
                "description": description,
                "image": [image_url],
                "datePublished": date_published,
                "dateModified": date_modified,
                "author": {"@id": org_id},
                "publisher": {"@id": org_id},
            }
        )
        graph.append(
            {
                "@type": "Event",
                "@id": f"{canonical_url}#celestial-event",
                "name": event_name,
                "description": description,
                "startDate": start_date,
                "endDate": end_date,
                "eventStatus": "https://schema.org/EventScheduled",
                "eventAttendanceMode": "https://schema.org/OnlineEventAttendanceMode",
                "location": {
                    "@type": "VirtualLocation",
                    "url": canonical_url,
                },
                "image": [image_url],
                "organizer": {"@id": org_id},
            }
        )

    else:
        # Standard Editorial Article + optional FAQPage
        graph.append(
            {
                "@type": "Article",
                "@id": f"{canonical_url}#article",
                "mainEntityOfPage": {"@type": "WebPage", "@id": canonical_url},
                "headline": headline[:110],
                "description": description,
                "image": [image_url],
                "datePublished": date_published,
                "dateModified": date_modified,
                "author": {"@id": org_id},
                "publisher": {"@id": org_id},
            }
        )

    faqs = data.get("faqs")
    if isinstance(faqs, list) and faqs:
        faq_entities: list[dict[str, Any]] = []
        for item in faqs[:8]:
            if isinstance(item, dict) and item.get("question") and item.get("answer"):
                faq_entities.append(
                    {
                        "@type": "Question",
                        "name": str(item["question"]).strip(),
                        "acceptedAnswer": {
                            "@type": "Answer",
                            "text": str(item["answer"]).strip(),
                        },
                    }
                )
        if faq_entities:
            graph.append(
                {
                    "@type": "FAQPage",
                    "@id": f"{canonical_url}#faq",
                    "mainEntity": faq_entities,
                }
            )

    return {
        "@context": "https://schema.org",
        "@graph": graph,
    }


def validate_json_ld_payload(payload: str | dict[str, Any]) -> SchemaValidationResult:
    """Validate JSON-LD syntax, Schema.org structure, and Google Rich Result eligibility."""
    errors: list[str] = []
    warnings: list[str] = []
    caveats: list[str] = [
        "Structured data provides machine-readable context; valid markup never guarantees a rich result or ranking boost."
    ]
    detected_types: list[str] = []

    if isinstance(payload, str):
        try:
            doc = json.loads(payload)
        except json.JSONDecodeError as exc:
            return {
                "schema_org_valid": False,
                "google_rich_result_eligible": False,
                "detected_types": [],
                "errors": [f"Invalid JSON syntax: {exc}"],
                "warnings": [],
                "eligibility_caveats": caveats,
            }
    elif isinstance(payload, dict):
        doc = payload
    else:
        return {
            "schema_org_valid": False,
            "google_rich_result_eligible": False,
            "detected_types": [],
            "errors": ["JSON-LD root must be an object."],
            "warnings": [],
            "eligibility_caveats": caveats,
        }

    ctx = str(doc.get("@context") or "")
    if "schema.org" not in ctx:
        errors.append("Missing or invalid '@context' (expected 'https://schema.org').")

    nodes: list[dict[str, Any]] = []
    if isinstance(doc.get("@graph"), list):
        nodes = [n for n in doc["@graph"] if isinstance(n, dict)]
    else:
        nodes = [doc]

    if not nodes:
        errors.append("No Schema.org entity nodes found.")

    rich_eligible_found = False

    for idx, node in enumerate(nodes):
        raw_type = node.get("@type")
        if not raw_type:
            errors.append(f"Node #{idx + 1} is missing '@type'.")
            continue
        t_list = [raw_type] if isinstance(raw_type, str) else [str(x) for x in raw_type]
        for t in t_list:
            if t not in detected_types:
                detected_types.append(t)

        if any(t in {"Article", "BlogPosting", "NewsArticle"} for t in t_list):
            _validate_article_node(node, errors, warnings)
            rich_eligible_found = True

        if "FAQPage" in t_list:
            _validate_faq_node(node, errors, warnings)
            caveats.append(
                "FAQPage is valid Schema.org markup, but Google restricts FAQ rich results primarily to authoritative government and health domains."
            )

        if "Event" in t_list:
            _validate_event_node(node, errors, warnings)
            caveats.append(
                "Google Event rich results require an actual attended online/offline experience (e.g., live guided moon circle); pure astronomical dates without an interactive event should rely primarily on Article schema."
            )
            rich_eligible_found = True

        if "Organization" in t_list:
            if not node.get("name") or not node.get("url"):
                warnings.append("Organization node should include both 'name' and canonical 'url'.")

    schema_valid = len(errors) == 0
    google_eligible = schema_valid and rich_eligible_found

    return {
        "schema_org_valid": schema_valid,
        "google_rich_result_eligible": google_eligible,
        "detected_types": detected_types,
        "errors": errors,
        "warnings": warnings,
        "eligibility_caveats": caveats,
    }


def _validate_article_node(node: dict[str, Any], errors: list[str], warnings: list[str]) -> None:
    headline = str(node.get("headline") or "").strip()
    if not headline:
        errors.append("Article node missing required 'headline'.")
    elif len(headline) > 110:
        warnings.append(f"Article 'headline' is {len(headline)} chars (recommended <= 110 chars).")

    for dt_field in ("datePublished", "dateModified"):
        val = str(node.get(dt_field) or "").strip()
        if not val:
            warnings.append(f"Article node missing recommended '{dt_field}' ISO-8601 timestamp.")
        elif not ISO_DATE_RE.match(val):
            errors.append(f"Article '{dt_field}' ('{val}') is not a valid ISO-8601 date.")

    if not node.get("author"):
        warnings.append("Article node missing recommended 'author' reference.")
    if not node.get("image"):
        warnings.append("Article node missing recommended representative 'image'.")


def _validate_faq_node(node: dict[str, Any], errors: list[str], warnings: list[str]) -> None:
    main_ent = node.get("mainEntity")
    if not isinstance(main_ent, list) or not main_ent:
        errors.append("FAQPage node requires a non-empty 'mainEntity' list of Question objects.")
        return
    for i, q in enumerate(main_ent):
        if not isinstance(q, dict) or q.get("@type") != "Question":
            errors.append(f"FAQPage item #{i + 1} must have '@type': 'Question'.")
            continue
        if not q.get("name"):
            errors.append(f"FAQPage Question #{i + 1} missing 'name' (question text).")
        ans = q.get("acceptedAnswer")
        if not isinstance(ans, dict) or not ans.get("text"):
            errors.append(f"FAQPage Question #{i + 1} missing 'acceptedAnswer.text'.")


def _validate_event_node(node: dict[str, Any], errors: list[str], warnings: list[str]) -> None:
    if not node.get("name"):
        errors.append("Event node missing required 'name'.")
    start_dt = str(node.get("startDate") or "").strip()
    if not start_dt:
        errors.append("Event node missing required 'startDate'.")
    elif not ISO_DATE_RE.match(start_dt):
        errors.append(f"Event 'startDate' ('{start_dt}') is not valid ISO-8601.")
    if not node.get("location"):
        errors.append("Event node missing required 'location' (Place or VirtualLocation).")
