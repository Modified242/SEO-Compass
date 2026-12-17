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
HUB_REL_PATHS = {"index.html", "pages/articles.html", "pages/games.html", "pages/about.html"}

# Pure grammar stopwords only — keeps meaningful SEO modifiers (dates, meaning, guide, free, traits, etc.)
TITLE_FIX_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "can", "do", "does", "for",
    "from", "how", "i", "in", "into", "is", "it", "its", "my", "of", "on", "or",
    "our", "should", "the", "their", "them", "this", "that", "to", "vs", "what",
    "when", "where", "which", "who", "why", "with", "you", "your",
}

# Distinct spin-off angle triggers that usually warrant a dedicated page unless already covered on-page
SPINOFF_ANGLE_TOKENS = {
    "tarot", "arcana", "spread", "spreads", "compatibility", "synastry",
    "retrograde", "eclipse", "supermoon", "lunation", "numerology", "horoscope",
}

# Well-known astrology/tarot competitor brand stems for $0 Brand-Noise Quarantine
KNOWN_ASTRO_COMPETITOR_BRANDS: dict[str, tuple[str, ...]] = {
    "labyrinthos": ("labyrinthos",),
    "forever conscious": ("forever conscious", "foreverconscious"),
    "astrostyle": ("astrostyle", "astro style"),
    "cafe astrology": ("cafe astrology", "cafeastrology"),
    "astro-seek": ("astro seek", "astroseek"),
    "co-star": ("co star", "costar"),
    "chani": ("chani", "chani nicholas"),
    "biddy tarot": ("biddy tarot", "biddytarot"),
    "astrosage": ("astrosage", "astro sage"),
    "the pattern": ("the pattern", "thepattern"),
    "astrology.com": ("astrology com", "astrologycom"),
    "horoscope.com": ("horoscope com", "horoscopecom"),
    "astrotheme": ("astrotheme", "astro theme"),
    "trusted tarot": ("trusted tarot", "trustedtarot"),
    "sanctuary": ("sanctuary world", "sanctuaryworld", "sanctuary astrology"),
    "nebula": ("nebula app", "nebula horoscope", "asknebula"),
    "alabe": ("alabe",),
    "ganeshaspeaks": ("ganeshaspeaks", "ganesha speaks"),
    "tarot.com": ("tarot com", "tarotcom"),
    "astrolink": ("astrolink",),
}

# Generic single-word stems we never quarantine bare (only with TLD like "astrology com")
_GENERIC_DOMAIN_STEMS = {
    "astrology", "horoscope", "horoscopes", "tarot", "zodiac", "astro",
    "blog", "news", "guide", "daily", "moon", "star", "stars", "love",
    "oracle", "cosmic", "insight", "magic", "mystic", "spiritual", "chart",
    "site", "web", "home", "app", "shop", "read", "reading", "readings",
}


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

    title_fix = detect_title_fix(
        candidate_keyword,
        repo_scan.get("pages", []),
        brand_name=str(profile.get("name") or ""),
    )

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
            "title_fix": title_fix,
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
            "title_fix": title_fix,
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
            "title_fix": title_fix,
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
        "title_fix": title_fix,
    }


def _extract_host_stem(raw_url: str) -> tuple[str, str]:
    """Return `(root_stem, host_no_www)` from a domain or full URL."""
    raw = str(raw_url or "").strip().lower()
    if not raw:
        return "", ""
    if not raw.startswith(("http://", "https://")):
        raw = "https://" + raw
    host = urllib.parse.urlparse(raw).netloc.lower().split(":")[0]
    if host.startswith("www."):
        host = host[4:]
    if not host:
        return "", ""
    parts = [p for p in host.split(".") if p]
    if len(parts) >= 3 and parts[-2] in {"co", "com", "org", "net", "gov", "ac"}:
        stem = parts[-3]
    elif len(parts) >= 2:
        stem = parts[-2]
    else:
        stem = parts[0]
    return stem, host


def build_competitor_brand_stems(
    competitor_urls: list[str] | None = None,
    own_domain: str = "",
    own_brand_name: str = "",
    include_astro_defaults: bool = True,
    extra_brands: list[str] | None = None,
) -> dict[str, tuple[str, ...]]:
    """Build a map of `{brand_label: (normalized_match_phrases...)}` for Brand-Noise Quarantine."""
    own_phrases: set[str] = set()
    own_stem, own_host = _extract_host_stem(own_domain)
    if own_stem:
        own_phrases.add(" ".join(re.findall(r"[a-z0-9]+", own_stem)))
        own_phrases.add(re.sub(r"[^a-z0-9]+", "", own_stem))
    if own_host:
        own_phrases.add(" ".join(re.findall(r"[a-z0-9]+", own_host)))
    if own_brand_name:
        norm_own = " ".join(re.findall(r"[a-z0-9]+", own_brand_name.lower()))
        if norm_own:
            own_phrases.add(norm_own)
            own_phrases.add(norm_own.replace(" ", ""))

    patterns: dict[str, set[str]] = {}
    if include_astro_defaults:
        for label, phrases in KNOWN_ASTRO_COMPETITOR_BRANDS.items():
            clean_phrases = {p for p in phrases if p not in own_phrases}
            if clean_phrases:
                patterns[label] = clean_phrases

    for raw_url in competitor_urls or []:
        stem, host = _extract_host_stem(raw_url)
        if not stem or len(stem) < 4:
            continue
        spaced = " ".join(re.findall(r"[a-z0-9]+", stem))
        compact = re.sub(r"[^a-z0-9]+", "", stem)
        host_spaced = " ".join(re.findall(r"[a-z0-9]+", host))
        if spaced in own_phrases or compact in own_phrases:
            continue
        bucket = patterns.setdefault(host or stem, set())
        if host_spaced and host_spaced not in own_phrases:
            bucket.add(host_spaced)
        if spaced not in _GENERIC_DOMAIN_STEMS and compact not in _GENERIC_DOMAIN_STEMS:
            if spaced:
                bucket.add(spaced)
            if compact and compact != spaced:
                bucket.add(compact)

    for b in extra_brands or []:
        norm_b = " ".join(re.findall(r"[a-z0-9]+", str(b).lower()))
        if len(norm_b) >= 4 and norm_b not in own_phrases and norm_b not in _GENERIC_DOMAIN_STEMS:
            bucket = patterns.setdefault(norm_b, set())
            bucket.add(norm_b)
            compact_b = norm_b.replace(" ", "")
            if compact_b != norm_b and compact_b not in _GENERIC_DOMAIN_STEMS:
                bucket.add(compact_b)

    return {label: tuple(sorted(phrases)) for label, phrases in patterns.items() if phrases}


def detect_competitor_brand_noise(
    keyword: str,
    brand_patterns: dict[str, tuple[str, ...]] | set[str] | list[str],
    own_brand_phrases: set[str] | None = None,
) -> dict[str, Any]:
    """Detect whether a query targets a competitor's brand name rather than an organic topic."""
    norm_kw = " ".join(re.findall(r"[a-z0-9]+", str(keyword or "").lower()))
    if not norm_kw:
        return {"is_brand_noise": False, "matched_brand": ""}

    own_set = {
        " ".join(re.findall(r"[a-z0-9]+", p.lower()))
        for p in (own_brand_phrases or set())
        if p
    }
    own_set.discard("")

    items: list[tuple[str, tuple[str, ...]]]
    if isinstance(brand_patterns, dict):
        items = list(brand_patterns.items())
    else:
        items = []
        for raw in brand_patterns:
            norm_b = " ".join(re.findall(r"[a-z0-9]+", str(raw).lower()))
            if norm_b:
                items.append((str(raw), (norm_b,)))

    for label, phrases in items:
        for phrase in phrases:
            if not phrase or phrase in own_set:
                continue
            if re.search(rf"\b{re.escape(phrase)}\b", norm_kw):
                return {"is_brand_noise": True, "matched_brand": label}
    return {"is_brand_noise": False, "matched_brand": ""}


def is_competitor_brand_query(
    keyword: str,
    brand_patterns: dict[str, tuple[str, ...]] | set[str] | list[str],
    own_brand_phrases: set[str] | None = None,
) -> bool:
    """Boolean convenience wrapper around `detect_competitor_brand_noise()`."""
    return bool(detect_competitor_brand_noise(keyword, brand_patterns, own_brand_phrases)["is_brand_noise"])


def _stem_title_token(word: str) -> str:
    """Light plural stemmer that preserves zodiac signs and planets (e.g. aries, pisces, mars, venus)."""
    w = word.lower().strip()
    if w in ZODIAC_SIGNS or w in PLANETS or len(w) <= 3:
        return w
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 4 and w.endswith(("ches", "shes", "xes", "zes")):
        return w[:-2]
    if len(w) > 4 and w.endswith("s") and not w.endswith(("ss", "us", "is", "es")):
        return w[:-1]
    return w


def _strip_brand_suffix(raw_title: str, brand_name: str = "") -> tuple[str, str]:
    """Split `<title>` into `(core_title, suffix)` preserving any `| Brand` or `— Brand` tail."""
    title = " ".join(str(raw_title or "").split()).strip()
    if not title:
        return "", ""
    brand_pat = re.escape(brand_name.strip()) if brand_name.strip() else r"Astro\s*Insight"
    m = re.search(rf"(\s*[\|\-–—]\s*(?:{brand_pat}|Astro\s*Insight).*)$", title, flags=re.IGNORECASE)
    if m:
        return title[: m.start()].strip(), m.group(1)
    m_pipe = re.search(r"(\s*\|\s*[^|]{2,32})$", title)
    if m_pipe:
        return title[: m_pipe.start()].strip(), m_pipe.group(1)
    return title, ""


def _craft_suggested_title(
    existing_title: str,
    missing_words: list[str],
    brand_name: str = "",
    matched_words: list[str] | None = None,
) -> str:
    """Build a crisp <= 68 char title suggestion incorporating missing words without dropping matched terms."""
    core, suffix = _strip_brand_suffix(existing_title, brand_name)
    if not core:
        core = existing_title.strip()
    brand_tail = suffix or (f" | {brand_name}" if brand_name else "")

    formatted_missing = " ".join(
        w.upper() if w in {"faq", "ai", "seo"} else w.capitalize()
        for w in missing_words
    )
    sep = " — " if (":" in core or "&" in core) else ": "
    required = [w.lower() for w in (matched_words or [])]

    def _preserves_matched(text: str) -> bool:
        if not required:
            return True
        toks = set(re.findall(r"[a-z0-9]+", text.lower()))
        stems = {_stem_title_token(t) for t in toks}
        return all(w in toks or _stem_title_token(w) in stems for w in required)

    # 1. Full core + missing words + brand if concise
    candidate = f"{core}{sep}{formatted_missing}{brand_tail}".strip()
    if len(candidate) <= 65:
        return candidate

    # 2. If "Lead: Subtitle" structure exists, trim only non-essential subtitle clauses while preserving matched words
    if ":" in core:
        lead, rest = [part.strip() for part in core.split(":", 1)]
        short_rest = rest.split("&", 1)[0].strip()
        if short_rest and short_rest.lower() != rest.lower():
            hybrid = f"{lead}: {short_rest} — {formatted_missing}{brand_tail}".strip()
            if len(hybrid) <= 68 and _preserves_matched(hybrid):
                return hybrid
        compact = f"{lead}: {formatted_missing}{brand_tail}".strip()
        if len(lead) >= 14 and len(compact) <= 65 and _preserves_matched(compact):
            return compact

    # 3. Preserve full core + missing words (dropping brand suffix only when needed to stay <= 65 chars)
    no_brand = f"{core}{sep}{formatted_missing}".strip()
    if len(no_brand) <= 65:
        return no_brand

    # 4. Trim gracefully without losing matched words if possible
    if ":" in core:
        lead, rest = [part.strip() for part in core.split(":", 1)]
        rest_with_missing = f"{rest} — {formatted_missing}{brand_tail}".strip()
        if len(rest_with_missing) <= 68 and _preserves_matched(rest_with_missing):
            return rest_with_missing
        rest_no_brand = f"{rest} — {formatted_missing}".strip()
        if len(rest_no_brand) <= 65 and _preserves_matched(rest_no_brand):
            return rest_no_brand

    # 5. Trim core on a word boundary so missing words are never truncated mid-word
    max_core_len = max(12, 65 - len(sep) - len(formatted_missing))
    if len(core) > max_core_len:
        trimmed_core = core[:max_core_len].rsplit(" ", 1)[0].rstrip(" ,;:-–—&")
        if not trimmed_core:
            trimmed_core = core[:max_core_len].rstrip(" ,;:-–—&")
        return f"{trimmed_core}{sep}{formatted_missing}".strip()

    return no_brand


def _build_title_fix_prompt(
    rel_path: str,
    keyword: str,
    existing_title: str,
    suggested_title: str,
    missing_words: list[str],
    existing_h1: str = "",
    brand_name: str = "Astro Insight",
) -> str:
    missing_str = ", ".join(f'"{w}"' for w in missing_words)
    return (
        f"TITLE FIX QUICK WIN (Surgical Edit Only — Do NOT rewrite the page or change its URL/slug):\n"
        f"- Target File: `{rel_path}`\n"
        f"- Target Search Query: \"{keyword}\"\n"
        f"- Missing High-Value Title Word(s): {missing_str}\n"
        f"- Current `<title>`: \"{existing_title}\"\n"
        f"- Proposed `<title>` ({len(suggested_title)} chars): \"{suggested_title}\"\n"
        + (f"- Current `<h1>`: \"{existing_h1}\"\n" if existing_h1 else "")
        + f"\nInstructions:\n"
        f"1. Update `<title>`, `<meta property=\"og:title\">`, and `<meta name=\"twitter:title\">` in `{rel_path}` to naturally include {missing_str} (using or refining the proposed title above while keeping <= 65 chars).\n"
        f"2. Update `<meta name=\"description\">` if needed so it echoes {missing_str} naturally in 135–155 chars.\n"
        f"3. Ensure the `<h1>` and opening paragraph mention {missing_str} naturally without keyword stuffing, and verify JSON-LD `headline` matches the updated title.\n"
        f"4. Keep canonical URL, filename, existing internal links, and {brand_name} visual styling untouched."
    )


def detect_title_fix(
    keyword: str,
    pages: list[dict[str, Any]],
    brand_name: str = "",
) -> dict[str, Any] | None:
    """$0 Title-Fix Detector: find an existing repo page that already covers the topic
    but is missing 1–3 meaningful words from `keyword` in its `<title>` tag."""
    clean_kw = " ".join(str(keyword or "").strip().lower().split())
    if not clean_kw or not pages:
        return None

    brand_tokens = set(re.findall(r"[a-z0-9]+", brand_name.lower()))
    raw_kw_tokens = re.findall(r"[a-z0-9]+", clean_kw)
    kw_tokens: list[str] = []
    for tok in raw_kw_tokens:
        if len(tok) < 2 or tok in TITLE_FIX_STOPWORDS or tok in brand_tokens:
            continue
        if tok not in kw_tokens:
            kw_tokens.append(tok)
    if len(kw_tokens) < 2:
        return None

    cand_fp = compute_angle_fingerprint(clean_kw)
    cand_entities = set(cand_fp["entities"])
    cand_angle = cand_fp["angle"]
    cand_time = cand_fp["timeframe"]
    cand_core_entities = {e for e in cand_entities if e in ZODIAC_SIGNS or e in PLANETS}

    best_candidate: tuple[float, dict[str, Any]] | None = None

    for page in pages:
        rel_path = str(page.get("rel_path") or "")
        if not rel_path or rel_path in HUB_REL_PATHS or Path(rel_path).name.lower() in UTILITY_FILENAMES:
            continue

        existing_title = str(page.get("title") or "").strip()
        if not existing_title:
            continue

        page_time = str(page.get("timeframe") or "evergreen")
        if cand_time != "evergreen" and page_time != "evergreen" and cand_time != page_time:
            continue

        page_entities = set(page.get("entities") or [])
        if cand_core_entities and not cand_core_entities.issubset(page_entities):
            continue

        clean_title, _ = _strip_brand_suffix(existing_title, brand_name)
        title_tokens = set(re.findall(r"[a-z0-9]+", clean_title.lower()))
        title_stems = {_stem_title_token(t) for t in title_tokens}

        slug_text = Path(rel_path).stem.replace("-", " ").replace("_", " ")
        h1_text = str(page.get("h1") or "")
        h2_text = " ".join(str(h) for h in (page.get("h2s") or []))
        scope_tokens = set(re.findall(r"[a-z0-9]+", f"{slug_text} {clean_title} {h1_text} {h2_text}".lower()))
        scope_stems = {_stem_title_token(t) for t in scope_tokens}
        h2_tokens = set(re.findall(r"[a-z0-9]+", f"{slug_text} {h1_text} {h2_text}".lower()))
        h2_stems = {_stem_title_token(t) for t in h2_tokens}

        matched_in_title = [
            t for t in kw_tokens
            if t in title_tokens or _stem_title_token(t) in title_stems
        ]
        missing_words = [t for t in kw_tokens if t not in matched_in_title]

        if not missing_words or len(missing_words) > 3:
            continue
        if not matched_in_title:
            continue

        matched_in_scope = [
            t for t in kw_tokens
            if t in scope_tokens or _stem_title_token(t) in scope_stems
        ]
        scope_ratio = len(matched_in_scope) / len(kw_tokens)
        page_angle = str(page.get("angle") or "")
        same_fp = (
            page.get("fingerprint") == cand_fp["fingerprint"]
            and cand_entities != {"general"}
        )
        same_angle = page_angle == cand_angle

        # Guard: if a missing word triggers a distinct spin-off angle (e.g. tarot/compatibility)
        # on a page with a different angle, only flag Title Fix if the page already covers it in H1/H2/slug.
        if not same_angle and not same_fp:
            uncovered_spinoff = [
                w for w in missing_words
                if w in SPINOFF_ANGLE_TOKENS
                and w not in h2_tokens
                and _stem_title_token(w) not in h2_stems
            ]
            if uncovered_spinoff:
                continue

        qualifies = (
            same_fp
            or (same_angle and (scope_ratio >= 0.5 or len(matched_in_scope) >= 2))
            or (scope_ratio >= 0.65 and len(matched_in_scope) >= 2)
        )
        if not qualifies:
            continue

        missing_in_body = [
            w for w in missing_words
            if w in h2_tokens or _stem_title_token(w) in h2_stems
        ]
        rank_score = (
            scope_ratio * 50.0
            + (len(matched_in_title) / len(kw_tokens)) * 25.0
            + (18.0 if same_fp else 0.0)
            + (12.0 if same_angle else 0.0)
            + len(missing_in_body) * 8.0
            - len(missing_words) * 4.0
        )

        suggested = _craft_suggested_title(
            existing_title,
            missing_words,
            brand_name=brand_name,
            matched_words=matched_in_title,
        )
        prompt = _build_title_fix_prompt(
            rel_path=rel_path,
            keyword=clean_kw,
            existing_title=existing_title,
            suggested_title=suggested,
            missing_words=missing_words,
            existing_h1=h1_text,
            brand_name=brand_name or "Astro Insight",
        )
        candidate_info = {
            "action_type": "title_fix",
            "keyword": clean_kw,
            "rel_path": rel_path,
            "url_path": str(page.get("url_path") or f"/{rel_path.lstrip('/')}"),
            "existing_title": existing_title,
            "existing_h1": h1_text,
            "missing_title_words": missing_words,
            "matched_title_words": matched_in_title,
            "missing_covered_in_headings": missing_in_body,
            "coverage_pct": int(round(scope_ratio * 100)),
            "suggested_title": suggested,
            "title_fix_prompt": prompt,
        }
        if best_candidate is None or rank_score > best_candidate[0]:
            best_candidate = (rank_score, candidate_info)

    return best_candidate[1] if best_candidate else None


def find_title_fix_opportunities(
    keywords: list[str | dict[str, Any]],
    repo_scan: dict[str, Any],
    profile: dict[str, Any] | None = None,
    limit: int = 30,
) -> list[dict[str, Any]]:
    """Batch-scan keywords/clusters against the scanned repo to surface $0 Title-Fix quick wins."""
    pages = list(repo_scan.get("pages") or [])
    if not pages or not keywords:
        return []

    prof = profile or {}
    brand_name = str(prof.get("name") or "")
    domain = str(prof.get("domain") or "").rstrip("/")
    brand_stems = build_competitor_brand_stems(
        competitor_urls=list(prof.get("competitor_sitemaps") or []),
        own_domain=domain,
        own_brand_name=brand_name,
        include_astro_defaults=bool((prof.get("toggles") or {}).get("astro_radar_enabled", True)),
    )

    dedup: dict[tuple[str, tuple[str, ...]], dict[str, Any]] = {}
    for entry in keywords:
        if isinstance(entry, dict):
            kw = str(entry.get("primary_keyword") or entry.get("keyword") or entry.get("topic") or "").strip()
            score = float(entry.get("opportunity_score") or entry.get("score") or entry.get("suggest_score") or 70.0)
            source = str(entry.get("source_label") or entry.get("source") or "Research")
        else:
            kw = str(entry or "").strip()
            score = 70.0
            source = "Manual"

        if not kw or is_competitor_brand_query(kw, brand_stems):
            continue

        fix = detect_title_fix(kw, pages, brand_name=brand_name)
        if not fix:
            continue

        fix["priority_score"] = round(
            min(
                100.0,
                score * 0.55
                + fix["coverage_pct"] * 0.30
                + len(fix["missing_covered_in_headings"]) * 8.0
                + (10.0 if len(fix["missing_title_words"]) == 1 else 5.0),
            ),
            1,
        )
        fix["source"] = source
        fix["existing_page_url"] = f"{domain}{fix['url_path']}" if domain else fix["url_path"]

        key = (fix["rel_path"], tuple(sorted(fix["missing_title_words"])))
        prev = dedup.get(key)
        if prev is None or fix["priority_score"] > prev["priority_score"]:
            dedup[key] = fix

    ranked = sorted(
        dedup.values(),
        key=lambda x: (x["priority_score"], -len(x["missing_title_words"]), x["coverage_pct"]),
        reverse=True,
    )
    return ranked[:limit]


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
