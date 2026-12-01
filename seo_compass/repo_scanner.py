"""Local HTML Repository Scanner & Angle-Fingerprint Duplicate Shield.

Follows the Pillar-Safe Editorial Rule:
- Existing finished articles are treated as untouchable pillar pages (never rewritten).
- Candidate clusters with the SAME [Entity + Angle + Timeframe] fingerprint as an existing
  page (or Kanban item) are flagged as 'already_covered' so duplicate articles are never written.
- Candidate clusters sharing an Entity with an existing pillar page but bringing a NEW Angle
  are rewarded as 'fresh_spinoff' and automatically receive upward internal-link targets.
"""

from __future__ import annotations

import re
from html.parser import HTMLParser
from pathlib import Path
from typing import Any


STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "can", "do", "does", "for",
    "from", "guide", "how", "i", "in", "into", "is", "it", "its", "meaning", "my",
    "of", "on", "or", "our", "should", "the", "their", "this", "to", "what",
    "when", "where", "which", "who", "why", "with", "you", "your", "astro",
    "insight", "astrology", "zodiac", "sign", "signs", "free", "online", "complete",
    "deep", "dive", "explore",
}

# Known astrology & general content entities for high-precision angle fingerprinting
ZODIAC_SIGNS = {
    "aries", "taurus", "gemini", "cancer", "leo", "virgo",
    "libra", "scorpio", "sagittarius", "capricorn", "aquarius", "pisces",
}

PLANETS = {
    "sun", "moon", "mercury", "venus", "mars",
    "jupiter", "saturn", "uranus", "neptune", "pluto", "chiron",
}

ELEMENTS = {"fire", "earth", "air", "water"}

# Distinct editorial angles so e.g. 'sagittarius traits' != 'sagittarius tarot card' != 'new moon in sagittarius'
ANGLE_TAXONOMY: list[tuple[str, set[str]]] = [
    ("lunar_event", {"new moon", "full moon", "eclipse", "blood moon", "supermoon", "lunation"}),
    ("tarot", {"tarot", "arcana", "temperance", "spread", "spreads", "wands", "cups", "swords", "pentacles", "card", "cards"}),
    ("compatibility", {"compatibility", "synastry", "match", "matches", "marry", "soulmate", "dating", "love", "relationship", "relationships", "chemistry", "best and worst"}),
    ("horoscope_reading_method", {"how to read", "sun or rising", "sun vs rising", "accurate", "accurately", "read daily", "read your horoscope"}),
    ("daily_forecast", {"daily horoscope", "horoscope today", "horoscope tomorrow", "weekly horoscope", "monthly horoscope"}),
    ("season_guide", {"season", "solstice", "equinox", "ingress"}),
    ("placements_big_three", {"sun moon rising", "sun moon and rising", "big three", "moon sign", "rising sign", "ascendant", "stellium", "venus in", "mars in", "mercury in", "moon in"}),
    ("retrograde_transit", {"retrograde", "stations direct", "transit", "transits", "return", "saturn return"}),
    ("houses_nodes", {"house", "houses", "12 houses", "north node", "south node", "lunar nodes"}),
    ("numerology", {"numerology", "angel number", "angel numbers", "life path", "name numerology"}),
    ("comparison", {"vs", "versus", "difference between", "compared"}),
    ("checklist_howto", {"checklist", "tutorial", "step by step", "for beginners", "beginner", "beginners"}),
]


def extract_timeframe(text: str) -> str:
    low = text.lower()
    months = (
        "january", "february", "march", "april", "may", "june",
        "july", "august", "september", "october", "november", "december",
    )
    year_match = re.search(r"\b(202[5-9]|203[0-2])\b", low)
    found_month = next((m for m in months if re.search(rf"\b{m}\b", low)), "")
    if found_month and year_match:
        return f"{found_month}-{year_match.group(1)}"
    if year_match:
        return year_match.group(1)
    if found_month:
        return found_month
    return "evergreen"


def classify_angle(text: str) -> str:
    low = re.sub(r"[^a-z0-9\s]+", " ", text.lower())
    norm = " ".join(low.split())
    tokens = set(norm.split())
    for angle_name, phrases in ANGLE_TAXONOMY:
        for phrase in phrases:
            if " " in phrase:
                if phrase in norm:
                    return angle_name
            elif phrase in tokens:
                return angle_name
    return "core_pillar_traits"


def extract_entities(text: str) -> list[str]:
    low = re.sub(r"[^a-z0-9\s]+", " ", text.lower())
    tokens = [t for t in low.split() if len(t) > 2]
    token_set = set(tokens)

    entities: list[str] = []
    for sign in sorted(ZODIAC_SIGNS):
        if sign in token_set:
            entities.append(sign)
    for planet in sorted(PLANETS):
        # Avoid treating 'sun' / 'moon' as standalone planet pillar when query is 'sun vs rising' or 'new moon'
        if planet in token_set:
            if planet in {"sun", "moon"} and any(
                p in low for p in ("new moon", "full moon", "sun or rising", "sun vs rising", "sun moon")
            ):
                continue
            entities.append(planet)
    for elem in sorted(ELEMENTS):
        if elem in token_set and "element" in token_set:
            entities.append(f"{elem}_element")

    if entities:
        return entities

    # Generic fallback for non-astrology projects: top meaningful content words
    generic = [
        t for t in tokens
        if t not in STOPWORDS
        and not re.match(r"^202\d$", t)
        and t not in {"daily", "weekly", "monthly", "today", "horoscope", "season", "tarot", "card", "compatibility", "synastry"}
    ]
    seen: list[str] = []
    for t in generic:
        if t not in seen:
            seen.append(t)
    return seen[:2] if seen else ["general"]


def compute_angle_fingerprint(text: str) -> dict[str, Any]:
    """Compute 3-part fingerprint: [Entities] + [Angle] + [Timeframe]."""
    entities = extract_entities(text)
    angle = classify_angle(text)
    timeframe = extract_timeframe(text)
    entity_key = "+".join(entities)
    fingerprint = f"{entity_key}::{angle}::{timeframe}"
    return {
        "entities": entities,
        "angle": angle,
        "timeframe": timeframe,
        "fingerprint": fingerprint,
    }


class _HTMLPageParser(HTMLParser):
    """Lightweight stdlib HTML parser extracting SEO metadata, headings, and internal links."""

    def __init__(self) -> None:
        super().__init__()
        self.title_parts: list[str] = []
        self.h1_parts: list[str] = []
        self.h2_parts: list[str] = []
        self.meta_description: str = ""
        self.canonical: str = ""
        self.links: list[dict[str, str]] = []

        self._in_title = False
        self._in_h1 = False
        self._in_h2 = False
        self._current_h2: list[str] = []
        self._in_a = False
        self._current_href = ""
        self._current_a_text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        if t == "title":
            self._in_title = True
        elif t == "h1":
            self._in_h1 = True
        elif t == "h2":
            self._in_h2 = True
            self._current_h2 = []
        elif t == "meta":
            name = attr_map.get("name", "").lower()
            if name == "description" and not self.meta_description:
                self.meta_description = attr_map.get("content", "").strip()
        elif t == "link":
            rel = attr_map.get("rel", "").lower()
            if "canonical" in rel and not self.canonical:
                self.canonical = attr_map.get("href", "").strip()
        elif t == "a":
            href = attr_map.get("href", "").strip()
            if href and not href.startswith(("http://", "https://", "mailto:", "tel:", "javascript:", "#")):
                self._in_a = True
                self._current_href = href
                self._current_a_text = []

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t == "title":
            self._in_title = False
        elif t == "h1":
            self._in_h1 = False
        elif t == "h2" and self._in_h2:
            self._in_h2 = False
            h2_txt = " ".join("".join(self._current_h2).split())
            if h2_txt:
                self.h2_parts.append(h2_txt)
        elif t == "a" and self._in_a:
            self._in_a = False
            anchor = " ".join("".join(self._current_a_text).split())
            self.links.append({"href": self._current_href, "anchor": anchor})

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title_parts.append(data)
        if self._in_h1:
            self.h1_parts.append(data)
        if self._in_h2:
            self._current_h2.append(data)
        if self._in_a:
            self._current_a_text.append(data)


SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build", "css", "js", "icon", "image", "images"}
UTILITY_FILENAMES = {"privacy.html", "terms.html", "support.html", "helpcenter.html", "404.html"}


def _resolve_repo_path(repo_path_str: str) -> Path | None:
    """Resolve absolute or project-relative repo paths (with colleague-friendly sibling fallbacks)."""
    raw = repo_path_str.strip()
    if not raw:
        return None
    project_root = Path(__file__).resolve().parent.parent
    candidates = [Path(raw).expanduser()]
    if not Path(raw).is_absolute():
        candidates.insert(0, (project_root / raw).resolve())
    # Colleague-friendly fallback if Astro-Insight was cloned under its GitHub repo name
    if "astro-insight" in raw.lower():
        candidates.append((project_root.parent / "Astro-Insight").resolve())
        candidates.append((project_root.parent / "Astro-insight-test-rendszer").resolve())
    for c in candidates:
        try:
            if c.exists() and c.is_dir():
                return c
        except OSError:
            # Even if directory stat is restricted, keep candidate for index_inferred fallback
            return c
    return candidates[0]


def scan_repository(repo_path_str: str) -> dict[str, Any]:
    """Scan local HTML files (or infer directory links from index.html if sandbox-restricted)."""
    if not repo_path_str.strip():
        return {
            "accessible": False,
            "mode": "unconfigured",
            "repo_path": "",
            "page_count": 0,
            "pages": [],
            "fingerprints": {},
        }

    repo_path = _resolve_repo_path(repo_path_str)
    if repo_path is None:
        return {
            "accessible": False,
            "mode": "unconfigured",
            "repo_path": repo_path_str,
            "page_count": 0,
            "pages": [],
            "fingerprints": {},
        }
    resolved_str = str(repo_path)
    pages: list[dict[str, Any]] = []
    mode = "full_scan"

    try:
        html_files: list[Path] = []
        if repo_path.exists() and repo_path.is_dir():
            for p in repo_path.rglob("*.html"):
                if any(part in SKIP_DIRS for part in p.parts):
                    continue
                html_files.append(p)
        else:
            return {
                "accessible": False,
                "mode": "missing_path",
                "repo_path": resolved_str,
                "page_count": 0,
                "pages": [],
                "fingerprints": {},
            }

        for html_file in sorted(html_files):
            rel_path = html_file.relative_to(repo_path).as_posix()
            if html_file.name.lower() in UTILITY_FILENAMES:
                continue
            page_info = _parse_single_html_file(html_file, rel_path)
            if page_info:
                pages.append(page_info)

    except PermissionError:
        # Graceful fallback if OS sandbox restricts directory listing: try reading index.html directly
        mode = "index_inferred"
        index_file = repo_path / "index.html"
        try:
            if index_file.exists():
                root_info = _parse_single_html_file(index_file, "index.html")
                if root_info:
                    pages.append(root_info)
                    seen_hrefs = {"index.html"}
                    for link in root_info.get("internal_links", []):
                        href = link["href"].split("#")[0].split("?")[0].lstrip("/")
                        if href.endswith(".html") and href not in seen_hrefs:
                            if Path(href).name.lower() in UTILITY_FILENAMES:
                                continue
                            seen_hrefs.add(href)
                            anchor_txt = re.sub(r"[^\w\s&-]+", "", link.get("anchor", "")).strip()
                            stem_txt = Path(href).stem.replace("-", " ")
                            basis = f"{anchor_txt} {stem_txt}".strip()
                            fp = compute_angle_fingerprint(basis)
                            pages.append(
                                {
                                    "rel_path": href,
                                    "url_path": "/" + href,
                                    "title": anchor_txt or stem_txt.title(),
                                    "meta_description": "",
                                    "h1": anchor_txt or stem_txt.title(),
                                    "h2s": [],
                                    "is_pillar": href.startswith("articles/"),
                                    "entities": fp["entities"],
                                    "angle": fp["angle"],
                                    "timeframe": fp["timeframe"],
                                    "fingerprint": fp["fingerprint"],
                                    "internal_links": [],
                                }
                            )
        except OSError:
            return {
                "accessible": False,
                "mode": "permission_denied",
                "repo_path": resolved_str,
                "page_count": 0,
                "pages": [],
                "fingerprints": {},
            }

    fp_map: dict[str, dict[str, Any]] = {}
    for p in pages:
        if p["rel_path"] not in {"index.html", "pages/articles.html", "pages/games.html", "pages/about.html"}:
            fp_map[p["fingerprint"]] = p

    return {
        "accessible": len(pages) > 0,
        "mode": mode,
        "repo_path": resolved_str,
        "page_count": len(pages),
        "pages": pages,
        "fingerprints": fp_map,
    }


def _parse_single_html_file(html_file: Path, rel_path: str) -> dict[str, Any] | None:
    try:
        raw = html_file.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    parser = _HTMLPageParser()
    parser.feed(raw)

    title = " ".join("".join(parser.title_parts).split())
    # Strip trailing site brand after | or -
    clean_title = re.split(r"\s*[|–—-]\s*Astro Insight", title, flags=re.IGNORECASE)[0].strip()
    h1 = " ".join("".join(parser.h1_parts).split())
    stem_words = Path(rel_path).stem.replace("-", " ")

    # Build fingerprint primarily from URL stem + clean title so e.g. articles/zodiac/sagittarius.html -> sagittarius::core_pillar_traits::evergreen
    basis = f"{stem_words} {clean_title or h1}"
    fp = compute_angle_fingerprint(basis)

    return {
        "rel_path": rel_path,
        "url_path": "/" if rel_path == "index.html" else "/" + rel_path,
        "title": title or stem_words.title(),
        "meta_description": parser.meta_description,
        "h1": h1,
        "h2s": parser.h2_parts[:12],
        "is_pillar": rel_path.startswith("articles/") or rel_path.startswith("blog/"),
        "entities": fp["entities"],
        "angle": fp["angle"],
        "timeframe": fp["timeframe"],
        "fingerprint": fp["fingerprint"],
        "internal_links": parser.links,
    }


def evaluate_repo_fit(
    candidate_keyword: str,
    repo_scan: dict[str, Any],
    kanban_items: list[dict[str, Any]],
    profile: dict[str, Any],
) -> dict[str, Any]:
    """Check candidate against existing HTML pages & Kanban board without modifying pillar pages."""
    cand_fp = compute_angle_fingerprint(candidate_keyword)
    cand_entities = set(cand_fp["entities"])
    cand_angle = cand_fp["angle"]
    cand_time = cand_fp["timeframe"]
    cand_tokens = {
        t for t in re.sub(r"[^a-z0-9\s]+", " ", candidate_keyword.lower()).split()
        if len(t) > 2 and t not in STOPWORDS
    }

    # 1. Check existing repo pages for duplicate angle vs pillar synergy
    matched_duplicate_page: dict[str, Any] | None = None
    related_pillars: list[dict[str, str]] = []

    for page in repo_scan.get("pages", []):
        rel_path = page["rel_path"]
        if rel_path in {"index.html", "pages/articles.html", "pages/games.html", "pages/about.html"}:
            continue

        page_entities = set(page.get("entities", []))
        page_angle = page.get("angle", "")
        page_time = page.get("timeframe", "evergreen")
        page_tokens = {
            t for t in re.sub(r"[^a-z0-9\s]+", " ", f"{Path(rel_path).stem} {page.get('title', '')}".lower()).split()
            if len(t) > 2 and t not in STOPWORDS
        }

        # Exact fingerprint match OR very high token overlap on same angle
        if page["fingerprint"] == cand_fp["fingerprint"] and cand_entities != {"general"}:
            matched_duplicate_page = page
            break
        if cand_tokens and page_tokens:
            jaccard = len(cand_tokens & page_tokens) / len(cand_tokens | page_tokens)
            if jaccard >= 0.72 and page_angle == cand_angle and page_time == cand_time:
                matched_duplicate_page = page
                break

        # Check if this existing page is a great upward pillar link target!
        shared_entities = cand_entities & page_entities
        is_relevant_guide = (
            (cand_angle == "tarot" and "tarot" in rel_path)
            or (cand_angle in {"placements_big_three", "horoscope_reading_method"} and "big-three" in rel_path)
            or (cand_angle == "retrograde_transit" and "retrograde" in rel_path)
            or ("sagittarius" in cand_entities and ("jupiter" in rel_path or "fire" in rel_path))
        )
        if (shared_entities and shared_entities != {"general"}) or is_relevant_guide:
            related_pillars.append(
                {
                    "rel_path": rel_path,
                    "url_path": page["url_path"],
                    "title": page["title"],
                }
            )

    # 2. Check Kanban items so planned/drafted/published articles are also shielded from duplication!
    matched_kanban: dict[str, Any] | None = None
    for item in kanban_items:
        if item.get("fingerprint") == cand_fp["fingerprint"] and cand_entities != {"general"}:
            matched_kanban = item
            break
        if item.get("primary_keyword", "").strip().lower() == candidate_keyword.strip().lower():
            matched_kanban = item
            break

    # 3. Match interactive CTA widgets from profile
    low_kw = candidate_keyword.lower()
    matched_widgets: list[dict[str, str]] = []
    for w in profile.get("interactive_widgets", []):
        triggers = w.get("trigger_terms", [])
        if any(trig in low_kw for trig in triggers):
            matched_widgets.append(
                {
                    "id": w.get("id", ""),
                    "name": w.get("name", ""),
                    "url": w.get("url", ""),
                    "cta_copy": w.get("cta_copy", ""),
                }
            )

    # Deduplicate related pillars (keep top 5)
    seen_paths: set[str] = set()
    unique_pillars: list[dict[str, str]] = []
    for p in related_pillars:
        if p["rel_path"] not in seen_paths:
            seen_paths.add(p["rel_path"])
            unique_pillars.append(p)
    unique_pillars = unique_pillars[:5]

    if matched_duplicate_page:
        return {
            "status": "already_covered",
            "badge": f"Covered by {matched_duplicate_page['rel_path']}",
            "duplicate_source": matched_duplicate_page["rel_path"],
            "fit_score": 8.0,  # Low score so user skips duplicate topic
            "fingerprint": cand_fp["fingerprint"],
            "angle": cand_angle,
            "timeframe": cand_time,
            "entities": cand_fp["entities"],
            "pillar_links": unique_pillars,
            "matched_widgets": matched_widgets,
        }

    if matched_kanban:
        return {
            "status": "in_kanban",
            "badge": f"In Kanban ({matched_kanban['status'].title()})",
            "duplicate_source": f"kanban:{matched_kanban['primary_keyword']}",
            "fit_score": 15.0,
            "fingerprint": cand_fp["fingerprint"],
            "angle": cand_angle,
            "timeframe": cand_time,
            "entities": cand_fp["entities"],
            "pillar_links": unique_pillars,
            "matched_widgets": matched_widgets,
        }

    if unique_pillars or matched_widgets:
        # Sweet spot: guaranteed new angle that plugs straight into existing untouchable pillars & interactive widgets!
        pillar_bonus = min(18.0, len(unique_pillars) * 6.0)
        widget_bonus = min(12.0, len(matched_widgets) * 8.0)
        return {
            "status": "fresh_spinoff",
            "badge": "Fresh Spin-Off Angle",
            "duplicate_source": None,
            "fit_score": min(100.0, 70.0 + pillar_bonus + widget_bonus),
            "fingerprint": cand_fp["fingerprint"],
            "angle": cand_angle,
            "timeframe": cand_time,
            "entities": cand_fp["entities"],
            "pillar_links": unique_pillars,
            "matched_widgets": matched_widgets,
        }

    return {
        "status": "new_topic",
        "badge": "New Topic Cluster",
        "duplicate_source": None,
        "fit_score": 65.0,
        "fingerprint": cand_fp["fingerprint"],
        "angle": cand_angle,
        "timeframe": cand_time,
        "entities": cand_fp["entities"],
        "pillar_links": [],
        "matched_widgets": matched_widgets,
    }


def generate_smart_discovery_seeds(repo_scan: dict[str, Any], astro_events: list[dict[str, Any]], profile: dict[str, Any]) -> list[dict[str, str]]:
    """Inspect existing repo coverage + upcoming celestial events to auto-suggest unwritten keyword seeds."""
    existing_fps = set(repo_scan.get("fingerprints", {}).keys())
    suggestions: list[dict[str, str]] = []

    # 1. Upcoming celestial events (if Astro Radar enabled / provided)
    for ev in astro_events[:4]:
        seed = ev.get("recommended_seed", "")
        if seed:
            fp = compute_angle_fingerprint(seed)["fingerprint"]
            if fp not in existing_fps:
                suggestions.append(
                    {
                        "seed": seed,
                        "reason": f"Upcoming {ev['event_type']} on {ev['date']} ({ev['days_away']}d away)",
                        "category": "Seasonal Event",
                    }
                )

    # 2. Detect existing zodiac/pillar entities that lack spin-off angles (tarot, compatibility, sun-moon-rising)
    found_signs: list[str] = []
    for page in repo_scan.get("pages", []):
        for ent in page.get("entities", []):
            if ent in ZODIAC_SIGNS and ent not in found_signs:
                found_signs.append(ent)

    if found_signs:
        # Prioritize current season sign if present, otherwise sample
        priority_signs = ["sagittarius", "capricorn", "aquarius"] + [s for s in found_signs if s not in {"sagittarius", "capricorn", "aquarius"}]
        spinoff_templates = [
            ("{sign} tarot card", "Tarot + Zodiac crossover (links to /#tarot)"),
            ("{sign} compatibility chart", "Synastry funnel (links to /#sync)"),
            ("{sign} sun moon rising", "Deep birth-chart placement spin-off"),
        ]
        for sign in priority_signs[:2]:
            for tpl, why in spinoff_templates:
                candidate = tpl.format(sign=sign)
                if compute_angle_fingerprint(candidate)["fingerprint"] not in existing_fps:
                    suggestions.append({"seed": candidate, "reason": why, "category": "Repo Gap Spin-Off"})

    # 3. Profile seed suggestions fallback
    for s in profile.get("seed_suggestions", []):
        if compute_angle_fingerprint(s)["fingerprint"] not in existing_fps:
            if not any(item["seed"] == s for item in suggestions):
                suggestions.append({"seed": s, "reason": "Profile focus area", "category": "Core Topic"})

    return suggestions[:10]
