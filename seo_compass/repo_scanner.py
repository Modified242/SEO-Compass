"""Async Local HTML Repository Scanner, Angle-Fingerprint Duplicate Shield,
and Visual Platform Social Metadata & Image Aspect-Ratio Auditor."""

from __future__ import annotations

import asyncio
import re
import struct
import urllib.parse
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from .async_http import run_async

try:
    from PIL import Image as _PILImage  # type: ignore[import-not-found]
except ImportError:
    _PILImage = None

STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "can", "do", "does", "for",
    "from", "guide", "how", "i", "in", "into", "is", "it", "its", "meaning", "my",
    "of", "on", "or", "our", "should", "the", "their", "this", "to", "what",
    "when", "where", "which", "who", "why", "with", "you", "your", "astro",
    "insight", "astrology", "zodiac", "sign", "signs", "free", "online", "complete",
    "deep", "dive", "explore",
}

ZODIAC_SIGNS = {
    "aries", "taurus", "gemini", "cancer", "leo", "virgo",
    "libra", "scorpio", "sagittarius", "capricorn", "aquarius", "pisces",
}

PLANETS = {
    "sun", "moon", "mercury", "venus", "mars",
    "jupiter", "saturn", "uranus", "neptune", "pluto", "chiron",
}

ELEMENTS = {"fire", "earth", "air", "water"}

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

SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", ".venv-tools", "venv", "dist", "build", "css", "js", "icon", "image", "images", "SEO-Compass", "video-studio", "templates"}
UTILITY_FILENAMES = {"privacy.html", "terms.html", "support.html", "helpcenter.html", "404.html"}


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
    """Extracts SEO tags, OpenGraph/Twitter social tags, JSON-LD blocks, headings, and internal links."""

    def __init__(self) -> None:
        super().__init__()
        self.title_parts: list[str] = []
        self.h1_parts: list[str] = []
        self.h2_parts: list[str] = []
        self.meta_description: str = ""
        self.canonical: str = ""
        self.og_tags: dict[str, str] = {}
        self.twitter_tags: dict[str, str] = {}
        self.json_ld_blocks: list[str] = []
        self.links: list[dict[str, str]] = []

        self._in_title = False
        self._in_h1 = False
        self._in_h2 = False
        self._in_json_ld = False
        self._current_h2: list[str] = []
        self._current_ld: list[str] = []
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
            prop = attr_map.get("property", "").lower()
            content = attr_map.get("content", "").strip()
            if name == "description" and not self.meta_description:
                self.meta_description = content
            if prop.startswith("og:") and content:
                self.og_tags[prop] = content
            if (name.startswith("twitter:") or prop.startswith("twitter:")) and content:
                key = name if name.startswith("twitter:") else prop
                self.twitter_tags[key] = content
        elif t == "link":
            rel = attr_map.get("rel", "").lower()
            if "canonical" in rel and not self.canonical:
                self.canonical = attr_map.get("href", "").strip()
        elif t == "script":
            if attr_map.get("type", "").lower() == "application/ld+json":
                self._in_json_ld = True
                self._current_ld = []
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
        elif t == "script" and self._in_json_ld:
            self._in_json_ld = False
            raw_ld = "".join(self._current_ld).strip()
            if raw_ld:
                self.json_ld_blocks.append(raw_ld)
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
        if self._in_json_ld:
            self._current_ld.append(data)
        if self._in_a:
            self._current_a_text.append(data)


# ---------------- Visual Platform Image & Social Auditor ----------------

def read_image_dimensions(img_path: Path) -> tuple[int, int] | None:
    """Read pixel `(width, height)` via Pillow or fast pure-Python PNG/JPEG/GIF/WebP header parsing."""
    if not img_path.is_file():
        return None
    if _PILImage is not None:
        try:
            with _PILImage.open(img_path) as im:
                return int(im.width), int(im.height)
        except Exception:
            pass

    try:
        head = img_path.read_bytes()[:64]
    except OSError:
        return None

    # PNG
    if len(head) >= 24 and head[:8] == b"\x89PNG\r\n\x1a\n" and head[12:16] == b"IHDR":
        w, h = struct.unpack(">II", head[16:24])
        return int(w), int(h)
    # GIF
    if len(head) >= 10 and head[:6] in (b"GIF87a", b"GIF89a"):
        w, h = struct.unpack("<HH", head[6:10])
        return int(w), int(h)
    # WebP (VP8X / VP8 / VP8L)
    if len(head) >= 30 and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        chunk = head[12:16]
        if chunk == b"VP8X" and len(head) >= 30:
            w = 1 + int.from_bytes(head[24:27], "little")
            h = 1 + int.from_bytes(head[27:30], "little")
            return w, h
        if chunk == b"VP8L" and len(head) >= 25:
            bits = struct.unpack("<I", head[21:25])[0]
            w = (bits & 0x3FFF) + 1
            h = ((bits >> 14) & 0x3FFF) + 1
            return w, h
    return None


def audit_social_metadata(
    og_tags: dict[str, str],
    twitter_tags: dict[str, str],
    repo_root: Path | None = None,
) -> dict[str, Any]:
    """Validate OpenGraph, Twitter/X Cards, and image aspect ratios for X, Instagram, and Pinterest."""
    issues: list[str] = []
    score = 100

    for req_og in ("og:title", "og:description", "og:image", "og:url"):
        if not og_tags.get(req_og):
            issues.append(f"Missing {req_og}")
            score -= 15

    t_card = twitter_tags.get("twitter:card", "")
    if not t_card:
        issues.append("Missing twitter:card (use 'summary_large_image' for Tarot/Chart visuals)")
        score -= 12
    elif t_card != "summary_large_image":
        issues.append(f"twitter:card is '{t_card}' ('summary_large_image' drives higher visual CTR)")
        score -= 6

    if not twitter_tags.get("twitter:image") and not og_tags.get("og:image"):
        issues.append("Missing twitter:image")
        score -= 12

    img_url = og_tags.get("og:image") or twitter_tags.get("twitter:image") or ""
    dimensions: tuple[int, int] | None = None
    if img_url and repo_root is not None:
        parsed = urllib.parse.urlparse(img_url)
        rel_img = parsed.path.lstrip("/")
        if rel_img:
            candidate_file = repo_root / rel_img
            dimensions = read_image_dimensions(candidate_file)

    aspect_label = "Unverified (remote/missing file)"
    platform_fit = {
        "x_opengraph_191_1": "unknown",
        "instagram_4_5_or_1_1": "unknown",
        "pinterest_2_3_vertical": "unknown",
    }

    if dimensions:
        w, h = dimensions
        ratio = w / max(1, h)
        aspect_label = f"{w}x{h} ({ratio:.2f}:1)"
        if w < 600 or h < 315:
            issues.append(f"Social image resolution too small ({w}x{h}; aim for >=1200px wide)")
            score -= 10

        # 1. X / OpenGraph standard landscape ~ 1.91:1 (1.70 - 2.05)
        platform_fit["x_opengraph_191_1"] = "optimal" if 1.70 <= ratio <= 2.05 else "cropped"
        # 2. Instagram feed square (1:1) or portrait (4:5 = 0.80)
        platform_fit["instagram_4_5_or_1_1"] = "optimal" if 0.78 <= ratio <= 1.05 else "needs_resize"
        # 3. Pinterest vertical pin for Tarot/Natal Charts (2:3 = 0.66)
        platform_fit["pinterest_2_3_vertical"] = "optimal" if 0.60 <= ratio <= 0.72 else "suboptimal_for_pins"

    return {
        "social_score": max(0, score),
        "og_present": bool(og_tags.get("og:title") and og_tags.get("og:image")),
        "twitter_card": t_card or "missing",
        "image_url": img_url,
        "image_dimensions": list(dimensions) if dimensions else None,
        "aspect_ratio_label": aspect_label,
        "platform_fit": platform_fit,
        "issues": issues,
    }


# ---------------- Async Repository Scanner ----------------

def _resolve_repo_path(repo_path_str: str) -> Path | None:
    raw = repo_path_str.strip()
    if not raw:
        return None
    project_root = Path(__file__).resolve().parent.parent
    explicit = Path(raw).expanduser()
    if explicit.is_absolute():
        if explicit.exists() and explicit.is_dir():
            return explicit.resolve()
        candidates = [explicit]
    else:
        candidates = [(project_root / raw).resolve(), explicit]
    if "astro-insight" in raw.lower():
        if project_root.parent.name.lower() in {"astro-insight", "astro-insight-test-rendszer"}:
            candidates.append(project_root.parent.resolve())
        candidates.append((project_root.parent / "Astro-Insight").resolve())
        candidates.append((project_root.parent / "Astro-insight-test-rendszer").resolve())
    for c in candidates:
        try:
            if c.exists() and c.is_dir():
                return c
        except OSError:
            return c
    return candidates[0]


def _parse_single_html_file(html_file: Path, rel_path: str, repo_root: Path | None = None) -> dict[str, Any] | None:
    try:
        raw = html_file.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    # Skip lightweight HTML meta-refresh redirect stubs (not real content pages)
    if re.search(r'<meta[^>]+http-equiv=["\']refresh["\']', raw, flags=re.IGNORECASE):
        return None
    parser = _HTMLPageParser()
    parser.feed(raw)

    title = " ".join("".join(parser.title_parts).split())
    clean_title = re.split(r"\s*[|–—-]\s*Astro Insight", title, flags=re.IGNORECASE)[0].strip()
    h1 = " ".join("".join(parser.h1_parts).split())
    stem_words = Path(rel_path).stem.replace("-", " ")

    basis = f"{stem_words} {clean_title or h1}"
    fp = compute_angle_fingerprint(basis)
    social = audit_social_metadata(parser.og_tags, parser.twitter_tags, repo_root=repo_root)

    return {
        "rel_path": rel_path,
        "url_path": "/" if rel_path == "index.html" else "/" + rel_path,
        "title": title or stem_words.title(),
        "meta_description": parser.meta_description,
        "canonical": parser.canonical,
        "h1": h1,
        "h2s": parser.h2_parts[:12],
        "json_ld_count": len(parser.json_ld_blocks),
        "social_audit": social,
        "is_pillar": rel_path.startswith("articles/") or rel_path.startswith("blog/"),
        "entities": fp["entities"],
        "angle": fp["angle"],
        "timeframe": fp["timeframe"],
        "fingerprint": fp["fingerprint"],
        "internal_links": parser.links,
    }


async def scan_repository_async(repo_path_str: str) -> dict[str, Any]:
    """Non-blocking async scan of all local HTML files + Visual Platform Social Audit."""
    if not repo_path_str.strip():
        return {
            "accessible": False,
            "mode": "unconfigured",
            "repo_path": "",
            "page_count": 0,
            "avg_social_score": 0,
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
            "avg_social_score": 0,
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
                if p.name.lower() in UTILITY_FILENAMES:
                    continue
                html_files.append(p)
        else:
            return {
                "accessible": False,
                "mode": "missing_path",
                "repo_path": resolved_str,
                "page_count": 0,
                "avg_social_score": 0,
                "pages": [],
                "fingerprints": {},
            }

        sorted_files = sorted(html_files)
        parsed_list = await asyncio.gather(
            *(
                asyncio.to_thread(
                    _parse_single_html_file,
                    f,
                    f.relative_to(repo_path).as_posix(),
                    repo_path,
                )
                for f in sorted_files
            )
        )
        pages = [p for p in parsed_list if p is not None]

    except PermissionError:
        mode = "index_inferred"
        index_file = repo_path / "index.html"
        try:
            if index_file.exists():
                root_info = await asyncio.to_thread(_parse_single_html_file, index_file, "index.html", repo_path)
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
                                    "canonical": "",
                                    "h1": anchor_txt or stem_txt.title(),
                                    "h2s": [],
                                    "json_ld_count": 0,
                                    "social_audit": audit_social_metadata({}, {}),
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
                "avg_social_score": 0,
                "pages": [],
                "fingerprints": {},
            }

    fp_map: dict[str, dict[str, Any]] = {}
    social_scores: list[int] = []
    for p in pages:
        if p["rel_path"] not in {"index.html", "pages/articles.html", "pages/games.html", "pages/about.html"}:
            fp_map[p["fingerprint"]] = p
        social_scores.append(int(p.get("social_audit", {}).get("social_score", 0)))

    avg_social = int(round(sum(social_scores) / len(social_scores))) if social_scores else 0

    return {
        "accessible": len(pages) > 0,
        "mode": mode,
        "repo_path": resolved_str,
        "page_count": len(pages),
        "avg_social_score": avg_social,
        "pages": pages,
        "fingerprints": fp_map,
    }


def scan_repository(repo_path_str: str) -> dict[str, Any]:
    return run_async(scan_repository_async(repo_path_str))


def evaluate_repo_fit(
    candidate_keyword: str,
    repo_scan: dict[str, Any],
    kanban_items: list[dict[str, Any]],
    profile: dict[str, Any],
) -> dict[str, Any]:
    """Check candidate against existing HTML pages & Kanban board using profile thresholds."""
    cand_fp = compute_angle_fingerprint(candidate_keyword)
    cand_entities = set(cand_fp["entities"])
    cand_angle = cand_fp["angle"]
    cand_time = cand_fp["timeframe"]
    cand_tokens = {
        t for t in re.sub(r"[^a-z0-9\s]+", " ", candidate_keyword.lower()).split()
        if len(t) > 2 and t not in STOPWORDS
    }

    jaccard_threshold = float(
        profile.get("thresholds", {}).get("duplicate_jaccard_threshold", 0.72)
    )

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

        if page["fingerprint"] == cand_fp["fingerprint"] and cand_entities != {"general"}:
            matched_duplicate_page = page
            break
        if cand_tokens and page_tokens:
            jaccard = len(cand_tokens & page_tokens) / len(cand_tokens | page_tokens)
            if jaccard >= jaccard_threshold and page_angle == cand_angle and page_time == cand_time:
                matched_duplicate_page = page
                break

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

    matched_kanban: dict[str, Any] | None = None
    for item in kanban_items:
        if item.get("fingerprint") == cand_fp["fingerprint"] and cand_entities != {"general"}:
            matched_kanban = item
            break
        if item.get("primary_keyword", "").strip().lower() == candidate_keyword.strip().lower():
            matched_kanban = item
            break

    low_kw = candidate_keyword.lower()
    matched_widgets: list[dict[str, str]] = []
    for w in profile.get("interactive_widgets", []):
        triggers = w.get("trigger_terms", [])
        if any(trig in low_kw for trig in triggers):
            matched_widgets.append(
                {
                    "id": str(w.get("id", "")),
                    "name": str(w.get("name", "")),
                    "url": str(w.get("url", "")),
                    "cta_copy": str(w.get("cta_copy", "")),
                }
            )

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
            "fit_score": 8.0,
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
            "badge": f"In Kanban ({str(matched_kanban['status']).title()})",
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


def generate_smart_discovery_seeds(
    repo_scan: dict[str, Any],
    astro_events: list[dict[str, Any]],
    profile: dict[str, Any],
) -> list[dict[str, str]]:
    existing_fps = set(repo_scan.get("fingerprints", {}).keys())
    suggestions: list[dict[str, str]] = []

    for ev in astro_events[:4]:
        seed = str(ev.get("recommended_seed", ""))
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

    found_signs: list[str] = []
    for page in repo_scan.get("pages", []):
        for ent in page.get("entities", []):
            if ent in ZODIAC_SIGNS and ent not in found_signs:
                found_signs.append(ent)

    if found_signs:
        priority_signs = ["sagittarius", "capricorn", "aquarius"] + [
            s for s in found_signs if s not in {"sagittarius", "capricorn", "aquarius"}
        ]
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

    for s in profile.get("seed_suggestions", []):
        if compute_angle_fingerprint(s)["fingerprint"] not in existing_fps:
            if not any(item["seed"] == s for item in suggestions):
                suggestions.append({"seed": str(s), "reason": "Profile focus area", "category": "Core Topic"})

    return suggestions[:10]


# --- PHASE 2: AUTOMATED INTERNAL LINK GRAPHING & CANNIBALIZATION ---
import glob
import os

def check_local_cannibalization(repo_path: str, target_keyword: str) -> dict:
    """
    Scans local markdown/html files to count how many times a keyword is already targeted.
    Prevents writing new articles that cannibalize existing content.
    """
    if not os.path.exists(repo_path):
        return {"error": "Invalid repo path"}
        
    target_keyword_lower = target_keyword.lower()
    occurrences = []
    
    # Check common text files
    all_files = []
    for ext in ["*.md", "*.html", "*.txt"]:
        all_files.extend(glob.glob(os.path.join(repo_path, f"**/{ext}"), recursive=True))
        
    for file_path in all_files:
        try:
            with open(file_path, 'r', encoding='utf-8') as f:
                content = f.read().lower()
                count = content.count(target_keyword_lower)
                if count > 0:
                    occurrences.append({
                        "file": os.path.basename(file_path), 
                        "count": count
                    })
        except Exception:
            pass # Skip binary or unreadable files
            
    occurrences.sort(key=lambda x: x["count"], reverse=True)
    
    return {
        "keyword": target_keyword,
        "total_files_mentioning": len(occurrences),
        "cannibalization_risk": len(occurrences) > 3,
        "top_occurrences": occurrences[:5]
    }

def build_internal_link_graph(repo_path: str, domain_url: str = "https://astroinsight.space") -> dict:
    """
    Builds a local knowledge graph of all articles. 
    Can be used to automatically inject HTML <a href="..."> tags into new drafts.
    """
    link_graph = {}
    if not os.path.exists(repo_path):
        return link_graph
        
    all_files = []
    for ext in ["*.md", "*.html"]:
        all_files.extend(glob.glob(os.path.join(repo_path, f"**/{ext}"), recursive=True))
        
    for file_path in all_files:
        try:
            with open(file_path, 'r', encoding='utf-8') as f:
                content = f.read().lower()
                
            filename = os.path.basename(file_path)
            if filename == "index.html":
                continue
                
            # Extract basic slug as default topic
            slug = filename.replace('.md', '').replace('.html', '')
            topic_hint = slug.replace('-', ' ')
            
            # Form relative URL
            rel_path = os.path.relpath(file_path, repo_path).replace(os.sep, '/')
            full_url = f"{domain_url}/{rel_path}"
            
            link_graph[topic_hint] = {
                "file": filename,
                "url": full_url,
                "content_length": len(content)
            }
        except Exception:
            continue
            
    return link_graph
