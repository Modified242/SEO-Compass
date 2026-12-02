"""True In-Topic Keyword Discovery & Recommendation Engine (For Content Briefs).

Solves the 'Echo-Chamber' problem of naive autocomplete tools:
Instead of recommending repetitive prefix variations of the search query
(e.g., 'sagittarius tarot card' -> 'sagittarius tarot card meaning', 'sagittarius tarot card tattoo'),
this engine discovers the ACTUAL IN-TOPIC CONCEPTS, ENTITIES, SUBTOPICS, and READER QUESTIONS
that belong *inside* the chosen article:

1. Competitor Article Corpus Mining (Universal):
   Extracts <h2>/<h3> subheadings, <strong>/<b> highlighted terms, SERP snippets, and recurring
   2–4 word topical concepts across top-ranking articles (`serp_doc_count` out of N articles).
2. Domain & Repo Topic Knowledge Graph:
   Injects genuine subject-matter concepts (e.g. 'temperance tarot card', '8 of wands decan',
   'wheel of fortune jupiter', 'mutable fire sign', 'whole sign houses', 'venus mars synastry')
   plus related subheadings from your local repository's pillar pages.
3. Live Demand Validation (Google Chrome Suggest + Optional Anchor Trends):
   Validates discovered in-topic concepts directly against Google Chrome Suggest (`client=chrome`)
   so every recommended keyword carries BOTH Topical Coverage Proof AND Search Demand Metrics!
4. Strict Anti-Echo Filter:
   Rejects trivial string repetitions and off-intent merchandise/platform noise.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any

from .autocomplete import _finalize_suggest_scores, _run_prompt_batch
from .db import CompassDB
from .repo_scanner import STOPWORDS, compute_angle_fingerprint
from .scorer import classify_intent
from .serp_peek import inspect_serp_top10
from .trends import AnchorTrendsEngine

# Noise & off-intent terms that never belong inside an editorial article brief
NOISE_WORDS = {
    "tattoo", "tattoos", "necklace", "jewelry", "shirt", "merch", "poster", "wallpaper",
    "pinterest", "reddit", "tumblr", "tiktok", "instagram", "youtube", "facebook", "quora",
    "meme", "memes", "gif", "png", "svg", "clipart", "emoji", "pdf", "login", "signup",
    "cookie", "cookies", "privacy", "policy", "terms", "copyright", "reserved", "subscribe",
    "newsletter", "advertisement", "sponsored", "click", "menu", "navigation", "comments",
    "share", "tweet", "author", "published", "updated", "read", "more", "related", "posts",
}

ECHO_TRIVIAL_MODIFIERS = {
    "free", "online", "best", "good", "accurate", "real", "true", "today", "now",
    "meaning", "meanings", "definition", "explained", "guide", "info", "information", "article",
}

# Built-in Astrology & Esoteric Knowledge Graph mapping signs & angles to genuine IN-TOPIC concepts
ZODIAC_TOPIC_GRAPH: dict[str, dict[str, list[str]]] = {
    "aries": {
        "core": ["cardinal fire sign", "mars rulership", "first house of self", "spring equinox"],
        "tarot": ["the emperor tarot card", "2 of wands", "3 of wands", "4 of wands", "tower card mars"],
        "compatibility": ["libra polar opposite", "aries and leo compatibility", "mars passion synastry"],
    },
    "taurus": {
        "core": ["fixed earth sign", "venus rulership", "second house of values", "sensory grounding"],
        "tarot": ["the hierophant tarot card", "5 of pentacles", "6 of pentacles", "7 of pentacles", "the empress venus"],
        "compatibility": ["scorpio polar opposite", "earth sign stability", "venus sensual synastry"],
    },
    "gemini": {
        "core": ["mutable air sign", "mercury rulership", "third house communication", "duality twins"],
        "tarot": ["the lovers tarot card", "8 of swords", "9 of swords", "10 of swords", "the magician mercury"],
        "compatibility": ["sagittarius polar opposite", "air sign intellectual compatibility", "mercury synastry"],
    },
    "cancer": {
        "core": ["cardinal water sign", "moon rulership", "fourth house home", "summer solstice"],
        "tarot": ["the chariot tarot card", "2 of cups", "3 of cups", "4 of cups", "high priestess moon"],
        "compatibility": ["capricorn polar opposite", "water sign emotional depth", "moon synastry safety"],
    },
    "leo": {
        "core": ["fixed fire sign", "sun rulership", "fifth house creativity", "creative self expression"],
        "tarot": ["strength tarot card", "5 of wands", "6 of wands", "7 of wands", "the sun tarot card"],
        "compatibility": ["aquarius polar opposite", "fire sign romance", "sun moon synastry"],
    },
    "virgo": {
        "core": ["mutable earth sign", "mercury rulership", "sixth house daily rituals", "sacred service"],
        "tarot": ["the hermit tarot card", "8 of pentacles", "9 of pentacles", "10 of pentacles", "magician mercury"],
        "compatibility": ["pisces polar opposite", "earth and water compatibility", "mercury venus synastry"],
    },
    "libra": {
        "core": ["cardinal air sign", "venus rulership", "seventh house partnerships", "autumn equinox"],
        "tarot": ["justice tarot card", "2 of swords", "3 of swords", "4 of swords", "the empress venus"],
        "compatibility": ["aries polar opposite", "seventh house marriage synastry", "venus harmony"],
    },
    "scorpio": {
        "core": ["fixed water sign", "pluto and mars rulership", "eighth house transformation", "shadow work"],
        "tarot": ["death tarot card", "5 of cups", "6 of cups", "7 of cups", "judgement pluto"],
        "compatibility": ["taurus polar opposite", "pluto venus karmic synastry", "emotional intimacy"],
    },
    "sagittarius": {
        "core": ["mutable fire sign", "jupiter rulership", "ninth house philosophy", "the archer centaur"],
        "tarot": [
            "temperance tarot card",
            "wheel of fortune jupiter",
            "8 of wands",
            "9 of wands",
            "10 of wands",
            "temperance upright and reversed",
            "major arcana xiv",
            "alchemical moderation",
        ],
        "compatibility": [
            "gemini polar opposite",
            "fire and air sign compatibility",
            "aries and leo matches",
            "venus and mars synastry",
            "moon sign emotional compatibility",
            "freedom in relationships",
        ],
    },
    "capricorn": {
        "core": ["cardinal earth sign", "saturn rulership", "tenth house career", "winter solstice"],
        "tarot": ["the devil tarot card", "2 of pentacles", "3 of pentacles", "4 of pentacles", "the world saturn"],
        "compatibility": ["cancer polar opposite", "saturn longevity synastry", "earth sign commitment"],
    },
    "aquarius": {
        "core": ["fixed air sign", "uranus and saturn rulership", "eleventh house community", "humanitarian vision"],
        "tarot": ["the star tarot card", "5 of swords", "6 of swords", "7 of swords", "the fool uranus"],
        "compatibility": ["leo polar opposite", "intellectual friendship synastry", "air sign independence"],
    },
    "pisces": {
        "core": ["mutable water sign", "neptune and jupiter rulership", "twelfth house spirituality", "intuitive empathy"],
        "tarot": ["the moon tarot card", "8 of cups", "9 of cups", "10 of cups", "hanged man neptune"],
        "compatibility": ["virgo polar opposite", "neptune soulmate synastry", "water sign romance"],
    },
}

ANGLE_CONCEPT_SEEDS: dict[str, list[str]] = {
    "lunar_event": [
        "new moon intentions ritual",
        "lunar manifestation",
        "planetary aspects transit",
        "rising sign house horoscope",
        "mutable signs impact",
        "releasing vs manifesting",
    ],
    "tarot": [
        "upright and reversed meaning",
        "rider waite symbolism",
        "golden dawn zodiac decans",
        "major arcana astrology",
        "three card tarot spread",
        "ruling planet tarot card",
    ],
    "compatibility": [
        "natal chart synastry",
        "moon sign compatibility",
        "venus and mars chemistry",
        "best and worst zodiac matches",
        "polar opposite zodiac sign",
        "seventh house partnership",
    ],
    "horoscope_reading_method": [
        "whole sign houses",
        "ascendant first house cusp",
        "exact birth time chart",
        "planetary transits by house",
        "sun moon rising big three",
        "natal moon emotional forecast",
    ],
    "season_guide": [
        "solar ingress dates",
        "collective astrological energy",
        "horoscope for all 12 zodiac signs",
        "ruling planet transit",
        "seasonal rituals and journal prompts",
    ],
    "placements_big_three": [
        "sun sign core identity",
        "moon sign emotional world",
        "rising sign ascendant appearance",
        "chart ruler planet",
        "natal stellium meaning",
    ],
}


def _stem(word: str) -> str:
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 4 and word.endswith("es") and not word.endswith(("ses", "xes", "zes")):
        return word[:-1]
    if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


def _tokenize_meaningful(text: str) -> list[str]:
    words = re.sub(r"[^a-z0-9\s]+", " ", text.lower()).split()
    return [w for w in words if len(w) >= 2 and w not in STOPWORDS]


def _is_echo_or_noise(candidate: str, pk_clean: str, pk_stems: set[str]) -> bool:
    """Return True if candidate is noise OR merely echoes the primary keyword string without a real sub-concept."""
    low = candidate.strip().lower()
    if not low or low == pk_clean:
        return True
    raw_words = low.split()
    if len(raw_words) < 2 or len(raw_words) > 10:
        return True
    if any(w in NOISE_WORDS for w in raw_words):
        return True

    meaningful = _tokenize_meaningful(low)
    if not meaningful:
        return True
    cand_stems = {_stem(w) for w in meaningful}

    # Exact stem-set match (e.g. 'sagittarius tarot card' vs 'tarot cards for sagittarius') -> pure echo!
    if cand_stems == pk_stems:
        return True

    # Check what NEW stems candidate brings beyond primary keyword
    extra_stems = cand_stems - pk_stems
    if not extra_stems:
        return True

    # If the ONLY extra words are trivial modifiers ('meaning', 'free', 'best', 'today'), reject as echo!
    non_trivial_extras = {
        s for s in extra_stems if s not in {_stem(m) for m in ECHO_TRIVIAL_MODIFIERS}
    }
    if not non_trivial_extras and not low.startswith(("how ", "why ", "what ", "when ", "which ", "should ", "can ")):
        return True

    return False


def extract_serp_in_topic_concepts(serp_data: dict[str, Any] | None, pk_clean: str) -> dict[str, dict[str, Any]]:
    """Mine real in-topic phrases, H2 subtopics, and bold concepts from top-ranking competitor articles."""
    if not serp_data or not serp_data.get("results"):
        return {}

    pk_stems = {_stem(w) for w in _tokenize_meaningful(pk_clean)}
    results = serp_data["results"][:8]
    doc_phrase_sets: list[set[str]] = []
    heading_phrases: Counter[str] = Counter()
    bold_phrases: Counter[str] = Counter()
    question_headings: list[str] = []

    for r in results:
        per_doc: set[str] = set()

        # 1. Competitor H2/H3 headings
        for h in r.get("headings") or []:
            clean_h = re.sub(r"^\s*\d+[\.\)]\s*", "", h.strip())
            low_h = " ".join(re.sub(r"[^a-z0-9\s\?]+", " ", clean_h.lower()).split())
            if "?" in clean_h or low_h.startswith(("how ", "what ", "why ", "when ", "which ", "should ", "can ", "is ")):
                q_norm = low_h.rstrip("?") + "?"
                if 3 <= len(q_norm.split()) <= 11 and not any(nw in q_norm.split() for nw in NOISE_WORDS):
                    if q_norm not in question_headings:
                        question_headings.append(q_norm)
            # Extract clean 2-5 word subtopic phrase from heading
            h_words = [w for w in re.sub(r"[^a-z0-9\s]+", " ", low_h).split() if w]
            if 2 <= len(h_words) <= 6 and not _is_echo_or_noise(" ".join(h_words), pk_clean, pk_stems):
                phr = " ".join(h_words)
                heading_phrases[phr] += 1
                per_doc.add(phr)

            for ng in _extract_clean_ngrams(low_h, pk_clean, pk_stems):
                heading_phrases[ng] += 1
                per_doc.add(ng)

        # 2. Competitor bold/highlighted concepts (<strong> / <b>)
        for b in r.get("bold_terms") or []:
            low_b = " ".join(re.sub(r"[^a-z0-9\s]+", " ", b.lower()).split())
            b_words = low_b.split()
            if 2 <= len(b_words) <= 5 and not _is_echo_or_noise(low_b, pk_clean, pk_stems):
                bold_phrases[low_b] += 1
                per_doc.add(low_b)

        # 3. Title + Snippet + Body n-grams
        combined_txt = f"{r.get('title', '')}. {r.get('snippet', '')}. {r.get('body_text', '')[:3500]}"
        for ng in _extract_clean_ngrams(combined_txt.lower(), pk_clean, pk_stems):
            per_doc.add(ng)

        doc_phrase_sets.append(per_doc)

    # Aggregate document frequency across top ranking articles
    doc_freq: Counter[str] = Counter()
    for pset in doc_phrase_sets:
        for phr in pset:
            doc_freq[phr] += 1

    total_docs = max(1, len(doc_phrase_sets))
    discovered: dict[str, dict[str, Any]] = {}

    for phr, df in doc_freq.items():
        in_h2 = heading_phrases[phr] > 0
        in_bold = bold_phrases[phr] > 0
        # Keep phrases appearing in >=2 ranking docs, OR directly used in a competitor H2 / bold callout
        if df >= 2 or in_h2 or in_bold:
            discovered[phr] = {
                "phrase": phr,
                "serp_doc_count": df,
                "serp_total_docs": total_docs,
                "in_competitor_h2": in_h2,
                "in_competitor_bold": in_bold,
                "origin": "serp_h2" if in_h2 else ("serp_bold" if in_bold else "serp_corpus"),
            }

    for qh in question_headings[:8]:
        clean_q = qh.rstrip("?")
        if not _is_echo_or_noise(clean_q, pk_clean, pk_stems):
            discovered[clean_q] = {
                "phrase": clean_q,
                "serp_doc_count": max(1, doc_freq.get(clean_q, 1)),
                "serp_total_docs": total_docs,
                "in_competitor_h2": True,
                "in_competitor_bold": False,
                "origin": "serp_question",
            }

    return discovered


def _extract_clean_ngrams(text: str, pk_clean: str, pk_stems: set[str]) -> list[str]:
    """Extract clean 2-3 word content n-grams from natural sentences without crossing punctuation."""
    clauses = re.split(r"[\.!?;:\|\(\)\[\]\n\r—–-]+", text)
    found: set[str] = set()
    for clause in clauses:
        words = [w for w in re.sub(r"[^a-z0-9\s]+", " ", clause).split() if len(w) >= 2]
        for n in (2, 3):
            for i in range(len(words) - n + 1):
                gram_words = words[i : i + n]
                if gram_words[0] in STOPWORDS or gram_words[-1] in STOPWORDS:
                    continue
                if any(w in NOISE_WORDS for w in gram_words):
                    continue
                # Require at least one word >= 4 chars
                if not any(len(w) >= 4 for w in gram_words):
                    continue
                phr = " ".join(gram_words)
                if not _is_echo_or_noise(phr, pk_clean, pk_stems):
                    found.add(phr)
    return list(found)


def get_domain_and_repo_concepts(
    pk_clean: str,
    angle: str,
    entities: list[str],
    repo_scan: dict[str, Any],
) -> dict[str, dict[str, Any]]:
    """Collect curated subject-matter sub-concepts from Domain Knowledge Graph + local repo pillar H2s."""
    pk_stems = {_stem(w) for w in _tokenize_meaningful(pk_clean)}
    concepts: dict[str, dict[str, Any]] = {}

    # 1. Domain Graph concepts for detected zodiac signs & editorial angle
    for ent in entities:
        if ent in ZODIAC_TOPIC_GRAPH:
            sign_map = ZODIAC_TOPIC_GRAPH[ent]
            pool = list(sign_map.get("core", []))
            if angle in sign_map:
                pool = list(sign_map[angle]) + pool
            for item in pool:
                if not _is_echo_or_noise(item, pk_clean, pk_stems):
                    concepts[item] = {
                        "phrase": item,
                        "serp_doc_count": 0,
                        "serp_total_docs": 0,
                        "in_competitor_h2": False,
                        "in_competitor_bold": False,
                        "origin": "domain_graph",
                    }

    for item in ANGLE_CONCEPT_SEEDS.get(angle, []):
        if not _is_echo_or_noise(item, pk_clean, pk_stems):
            concepts.setdefault(
                item,
                {
                    "phrase": item,
                    "serp_doc_count": 0,
                    "serp_total_docs": 0,
                    "in_competitor_h2": False,
                    "in_competitor_bold": False,
                    "origin": "angle_graph",
                },
            )

    # 2. Local Repo Pillar H2 concepts (universal across any website!)
    ent_set = {e for e in entities if e != "general"}
    for page in repo_scan.get("pages", []):
        if ent_set and (ent_set & set(page.get("entities", []))):
            for h2 in page.get("h2s", [])[:6]:
                clean_h2 = " ".join(re.sub(r"[^a-z0-9\s]+", " ", h2.lower()).split())
                if 2 <= len(clean_h2.split()) <= 6 and not _is_echo_or_noise(clean_h2, pk_clean, pk_stems):
                    concepts.setdefault(
                        clean_h2,
                        {
                            "phrase": clean_h2,
                            "serp_doc_count": 0,
                            "serp_total_docs": 0,
                            "in_competitor_h2": False,
                            "in_competitor_bold": False,
                            "origin": "repo_pillar_h2",
                        },
                    )

    return concepts


def build_in_article_recommendations(
    primary_keyword: str,
    concept_seeds: dict[str, dict[str, Any]],
    suggest_rows: list[dict[str, Any]],
    imported_map: dict[str, dict[str, str]] | None = None,
    trends_metrics: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Combine SERP/Domain topic concepts with live Chrome Suggest demand data into ranked in-article recommendations."""
    pk = " ".join(primary_keyword.strip().lower().split())
    pk_fp = compute_angle_fingerprint(pk)
    pk_stems = {_stem(w) for w in _tokenize_meaningful(pk)}
    imported_map = imported_map or {}
    trends_metrics = trends_metrics or {}

    # Index suggest rows by exact phrase AND stem overlap so concepts inherit real Google Suggest metrics
    suggest_by_kw: dict[str, dict[str, Any]] = {}
    for row in suggest_rows:
        kw = " ".join(str(row.get("keyword", "")).strip().lower().split())
        if kw and not _is_echo_or_noise(kw, pk, pk_stems):
            suggest_by_kw[kw] = row

    merged_pool: dict[str, dict[str, Any]] = {}

    # 1. Start with all discovered SERP + Domain/Repo concepts (these are guaranteed in-topic!)
    for phr, cmeta in concept_seeds.items():
        s_match = suggest_by_kw.get(phr)
        # Also check if a suggest query closely wraps this concept (e.g. 'temperance tarot card' -> 'temperance tarot card meaning')
        if not s_match:
            phr_stems = {_stem(w) for w in _tokenize_meaningful(phr)}
            best_wrap = None
            for skw, srow in suggest_by_kw.items():
                skw_stems = {_stem(w) for w in _tokenize_meaningful(skw)}
                if phr_stems and phr_stems <= skw_stems and len(skw.split()) <= 7:
                    if not best_wrap or srow.get("chrome_relevance", 0) > best_wrap.get("chrome_relevance", 0):
                        best_wrap = srow
            if best_wrap:
                s_match = best_wrap

        merged_pool[phr] = {
            "keyword": phr,
            "serp_doc_count": cmeta["serp_doc_count"],
            "serp_total_docs": cmeta["serp_total_docs"],
            "in_competitor_h2": cmeta["in_competitor_h2"],
            "in_competitor_bold": cmeta["in_competitor_bold"],
            "origin": cmeta["origin"],
            "chrome_relevance": int(s_match["chrome_relevance"]) if s_match else 0,
            "suggest_score": float(s_match["suggest_score"]) if s_match else 0.0,
            "best_rank": int(s_match["best_rank"]) if s_match else 0,
            "hit_count": int(s_match["hit_count"]) if s_match else 0,
            "suggest_validated": s_match is not None,
        }

    # 2. Add high-value suggest queries that introduce NEW topical concepts or reader questions (not echoes!)
    for skw, srow in suggest_by_kw.items():
        if skw in merged_pool:
            continue
        skw_stems = {_stem(w) for w in _tokenize_meaningful(skw)}
        new_stems = skw_stems - pk_stems
        if not new_stems:
            continue
        # Check if it's a genuine question OR shares stems with any SERP/Domain concept OR brings 1-3 rich subtopic words
        is_q = classify_intent(skw)["intent"] == "Question / PAA"
        matches_concept = any(
            bool(new_stems & {_stem(w) for w in _tokenize_meaningful(cphr)})
            for cphr in concept_seeds
        )
        # Keep questions, concept-confirmed queries, or multi-hit subtopics that stay in the same editorial angle
        cand_fp = compute_angle_fingerprint(skw)
        same_or_compatible_angle = cand_fp["angle"] in {pk_fp["angle"], "core_pillar_traits", "comparison", "checklist_howto"}
        if not (is_q or matches_concept or (same_or_compatible_angle and int(srow.get("chrome_relevance", 0)) >= 620)):
            continue
        # Exclude completely unrelated zodiac signs if primary keyword is sign-specific
        pk_signs = {e for e in pk_fp["entities"] if e in ZODIAC_TOPIC_GRAPH}
        cand_signs = {e for e in cand_fp["entities"] if e in ZODIAC_TOPIC_GRAPH}
        if pk_signs and cand_signs and not (pk_signs & cand_signs) and pk_fp["angle"] != "compatibility":
            continue

        merged_pool[skw] = {
            "keyword": skw,
            "serp_doc_count": 0,
            "serp_total_docs": max((c["serp_total_docs"] for c in concept_seeds.values()), default=0),
            "in_competitor_h2": False,
            "in_competitor_bold": False,
            "origin": "suggest_subtopic",
            "chrome_relevance": int(srow.get("chrome_relevance") or 600),
            "suggest_score": float(srow.get("suggest_score") or 50.0),
            "best_rank": int(srow.get("best_rank") or 5),
            "hit_count": int(srow.get("hit_count") or 1),
            "suggest_validated": True,
        }

    # 3. Score, classify role (h2 vs semantic vs faq), and deduplicate by concept stem-signature!
    scored_items: list[dict[str, Any]] = []
    for kw, item in merged_pool.items():
        wc = len(kw.split())
        intent = classify_intent(kw)["intent"]
        kw_stems = {_stem(w) for w in _tokenize_meaningful(kw)}
        is_distinct_from_title = not (pk_stems and pk_stems <= kw_stems)

        # Assign In-Article Placement Role
        if intent == "Question / PAA" or item["origin"] == "serp_question":
            role_code = "faq"
            role_label = "FAQ Question (Schema)"
        elif item["in_competitor_h2"] or (wc >= 3 and (item["suggest_validated"] or item["origin"] in {"domain_graph", "angle_graph", "repo_pillar_h2"})):
            role_code = "h2"
            role_label = "Subtopic <h2> Heading"
        else:
            role_code = "semantic"
            role_label = "In-Topic Semantic Entity"

        # Compute data-backed 0–100 In-Article Topic Score:
        # - SERP Coverage / Domain Authority Signal (0–45 pts)
        if item["serp_doc_count"] >= 3:
            coverage_pts = 45.0
        elif item["serp_doc_count"] == 2:
            coverage_pts = 38.0
        elif item["in_competitor_h2"] or item["in_competitor_bold"]:
            coverage_pts = 34.0
        elif item["origin"] in {"domain_graph", "repo_pillar_h2"}:
            coverage_pts = 36.0
        elif item["origin"] == "angle_graph":
            coverage_pts = 30.0
        else:
            coverage_pts = 20.0

        # - Live Search Demand Signal (0–40 pts)
        if item["suggest_validated"]:
            demand_pts = min(40.0, max(14.0, (item["chrome_relevance"] - 400) / 21.0))
        else:
            demand_pts = 15.0

        # - Distinct Concept Bonus (0–15 pts): rewards terms that bring genuine topical vocabulary instead of repeating the title!
        distinct_pts = 15.0 if is_distinct_from_title else 6.0

        t_info = trends_metrics.get(kw)
        trends_share = None
        if t_info:
            trends_share = round(float(t_info.get("anchor_ratio") or 0.0) * 100.0, 1)
            if trends_share >= 10.0:
                demand_pts = min(44.0, demand_pts + 4.0)

        imp = imported_map.get(kw, {})
        if imp.get("volume"):
            demand_pts = min(45.0, demand_pts + 5.0)

        topic_score = round(min(100.0, coverage_pts + demand_pts + distinct_pts), 1)

        # Build transparent, human-readable Data Evidence badges
        proof_parts: list[str] = []
        if item["serp_doc_count"] > 0 and item["serp_total_docs"] > 0:
            h2_tag = " (in H2)" if item["in_competitor_h2"] else ""
            proof_parts.append(f"SERP: {item['serp_doc_count']}/{item['serp_total_docs']} top articles{h2_tag}")
        elif item["origin"] == "domain_graph":
            proof_parts.append("Core Topic Entity")
        elif item["origin"] == "repo_pillar_h2":
            proof_parts.append("Repo Pillar Subtopic")

        if item["suggest_validated"]:
            proof_parts.append(f"Chrome Rel {item['chrome_relevance']} (Slot #{item['best_rank']})")
        if trends_share is not None and trends_share > 0:
            proof_parts.append(f"Trends {trends_share:g}% vs title")
        if imp.get("volume"):
            proof_parts.append(f"CSV Vol {imp['volume']}")
        if is_distinct_from_title:
            proof_parts.append("Distinct In-Topic Term")

        usage_hint = _build_usage_hint(role_code, kw)

        scored_items.append(
            {
                "keyword": kw,
                "role_code": role_code,
                "role_label": role_label,
                "topic_score": topic_score,
                "is_distinct_concept": is_distinct_from_title,
                "serp_doc_count": item["serp_doc_count"],
                "serp_total_docs": item["serp_total_docs"],
                "in_competitor_h2": item["in_competitor_h2"],
                "suggest_validated": item["suggest_validated"],
                "chrome_relevance": item["chrome_relevance"],
                "best_rank": item["best_rank"],
                "hit_count": item["hit_count"],
                "trends_share_pct": trends_share,
                "imported_volume": imp.get("volume", ""),
                "origin": item["origin"],
                "evidence": " · ".join(proof_parts),
                "usage": usage_hint,
                "selected": True,
                "_stem_sig": frozenset(kw_stems),
            }
        )

    scored_items.sort(
        key=lambda x: (
            x["topic_score"],
            1 if x["is_distinct_concept"] else 0,
            x["serp_doc_count"],
            x["chrome_relevance"],
        ),
        reverse=True,
    )

    # Deduplicate near-identical stem sets and cap per bucket so the writer gets a crisp, high-signal set
    limits = {"h2": 6, "semantic": 10, "faq": 6}
    groups: dict[str, list[dict[str, Any]]] = {"h2": [], "semantic": [], "faq": []}
    seen_sigs: set[frozenset[str]] = set()

    for item in scored_items:
        sig = item.pop("_stem_sig")
        rc = item["role_code"]
        if sig in seen_sigs or len(groups[rc]) >= limits[rc]:
            continue
        seen_sigs.add(sig)
        # Default-select top 4 H2s, top 7 semantic concepts, and top 4 FAQs (user can toggle any in UI!)
        default_cap = {"h2": 4, "semantic": 7, "faq": 4}[rc]
        item["selected"] = len(groups[rc]) < default_cap
        groups[rc].append(item)

    total_recommended = sum(len(v) for v in groups.values())
    return {
        "primary_keyword": pk,
        "primary_angle": pk_fp["angle"],
        "recommended_count": total_recommended,
        "groups": groups,
    }


def _build_usage_hint(role_code: str, kw: str) -> str:
    if role_code == "h2":
        return f"Dedicate an <h2> section to '{kw}' (120–220 words exploring this sub-concept)."
    if role_code == "faq":
        q_str = kw.rstrip("?") + "?"
        return f"Answer '{q_str}' concisely in 40–60 words inside the FAQPage section."
    return f"Weave '{kw}' naturally 1–2x into body paragraphs to signal deep topical coverage."


def research_article_keywords(
    primary_keyword: str,
    profile: dict[str, Any],
    db: CompassDB,
    repo_scan: dict[str, Any],
    serp_data: dict[str, Any] | None = None,
    trends_engine: AnchorTrendsEngine | None = None,
    run_serp: bool = True,
    run_trends: bool = False,
) -> dict[str, Any]:
    """Full live In-Topic Keyword Research pipeline triggered when opening an Article Brief:
    1. Fetch / reuse Top-10 SERP Competitor Articles & mine recurring in-topic concepts/H2s.
    2. Merge Domain & Repo Pillar sub-concepts.
    3. Validate sub-concepts + topical questions via live Google Chrome Suggest (`client=chrome`).
    4. Optionally check Google Trends interest share vs the primary keyword.
    """
    pk = " ".join(primary_keyword.strip().lower().split())
    fp = compute_angle_fingerprint(pk)
    lang = profile.get("language", "en")
    country = profile.get("country", "us")

    # 1. Obtain live SERP competitor corpus if enabled and not yet provided
    active_serp = serp_data
    if active_serp is None and run_serp:
        active_serp = inspect_serp_top10(pk, db, fetch_headings=True)

    serp_concepts = extract_serp_in_topic_concepts(active_serp, pk)
    domain_concepts = get_domain_and_repo_concepts(pk, fp["angle"], fp["entities"], repo_scan)

    # Merge SERP + Domain concepts (SERP evidence takes precedence when both find the same concept!)
    combined_concepts: dict[str, dict[str, Any]] = dict(domain_concepts)
    for phr, smeta in serp_concepts.items():
        combined_concepts[phr] = smeta

    # 2. Build targeted Google Chrome Suggest validation queries ON THE SUB-CONCEPTS + reader questions!
    cache_key = f"in_article_suggest:v2:{lang}:{country}:{pk}"
    cached_suggest = db.get_cache(cache_key)
    if cached_suggest is not None:
        suggest_rows = cached_suggest.get("keywords", [])
        ac_status = "cached"
        prompt_count = cached_suggest.get("prompt_count", 0)
    else:
        top_concepts_to_probe = sorted(
            combined_concepts.values(),
            key=lambda c: (1 if c["in_competitor_h2"] else 0, c["serp_doc_count"]),
            reverse=True,
        )[:10]

        prompts: list[tuple[str, str]] = [
            # Reader question discovery around the topic
            (f"why does {pk}", "question"),
            (f"how does {pk}", "question"),
            (f"what does {pk}", "question"),
            (f"which {pk}", "question"),
            # Sub-concept connectors
            (f"{pk} and ", "subtopic"),
            (f"{pk} vs ", "subtopic"),
        ]
        # Probe Google Chrome Suggest directly for the discovered IN-TOPIC sub-concepts!
        for citem in top_concepts_to_probe:
            prompts.append((citem["phrase"], "core_direct"))

        agg, succeeded, _ = _run_prompt_batch(prompts, lang, country)
        suggest_rows = _finalize_suggest_scores(agg)
        ac_status = "live" if succeeded > 0 else "offline"
        prompt_count = len(prompts)
        if succeeded > 0:
            db.set_cache(
                cache_key,
                "autocomplete",
                {"prompt_count": prompt_count, "keywords": suggest_rows[:160]},
                ttl_seconds=86400,
            )

    all_candidate_strings = list(combined_concepts.keys()) + [r["keyword"] for r in suggest_rows]
    imported_map = db.get_imported_metrics_map(all_candidate_strings)

    result = build_in_article_recommendations(
        primary_keyword=pk,
        concept_seeds=combined_concepts,
        suggest_rows=suggest_rows,
        imported_map=imported_map,
    )

    trends_status = "disabled"
    if run_trends and trends_engine is not None:
        g = result["groups"]
        top_cands = [x["keyword"] for x in (g["h2"][:4] + g["semantic"][:4])]
        if top_cands:
            t_res = trends_engine.score_candidates_with_anchor(
                candidates=top_cands,
                anchor_keyword=pk,
                geo=profile.get("trends_geo") or "",
                max_candidates=8,
            )
            trends_status = t_res.get("status", "offline")
            if t_res.get("metrics"):
                result = build_in_article_recommendations(
                    primary_keyword=pk,
                    concept_seeds=combined_concepts,
                    suggest_rows=suggest_rows,
                    imported_map=imported_map,
                    trends_metrics=t_res["metrics"],
                )

    serp_docs_analyzed = len((active_serp or {}).get("results") or [])
    result.update(
        {
            "serp_status": (active_serp or {}).get("source_status", "skipped"),
            "serp_docs_analyzed": serp_docs_analyzed,
            "serp_concepts_mined": len(serp_concepts),
            "domain_concepts_seeded": len(domain_concepts),
            "suggest_prompts_run": prompt_count,
            "autocomplete_status": ac_status,
            "trends_status": trends_status,
        }
    )
    return result


# --- PHASE 2: PURE PYTHON NLP ---
def extract_tfidf_ngrams(text_corpus: str, top_n: int = 20) -> list:
    """Extracts highly relevant 2 and 3-word phrases using TF-IDF mathematical scoring, bypassing LLMs."""
    try:
        from sklearn.feature_extraction.text import TfidfVectorizer
    except ImportError:
        return [{"error": "scikit-learn not installed"}]
    
    if not text_corpus or len(text_corpus.strip()) < 50:
        return []
        
    try:
        # We focus on 2 and 3 word N-grams (e.g. "mercury retrograde", "3 card tarot")
        vectorizer = TfidfVectorizer(ngram_range=(2, 3), stop_words='english', max_features=500)
        X = vectorizer.fit_transform([text_corpus])
        indices = X[0].indices
        data = X[0].data
        
        feature_names = vectorizer.get_feature_names_out()
        scores = [(feature_names[i], data[idx]) for idx, i in enumerate(indices)]
        scores.sort(key=lambda x: x[1], reverse=True)
        return [{"keyword": str(k), "score": round(float(s), 4)} for k, s in scores[:top_n]]
    except Exception as e:
        return [{"error": str(e)}]


def find_competitive_edge_keywords(top_article: str, competitor_articles: list, top_n: int = 15) -> list:
    """
    Compares the #1 ranking article against the baseline (competitors #2-10).
    Returns the exact 2-word and 3-word phrases that gave the winner its edge.
    """
    try:
        from sklearn.feature_extraction.text import TfidfVectorizer
    except ImportError:
        return [{"error": "scikit-learn not installed"}]

    if not top_article or not competitor_articles:
        return []

    # Merge all lower-ranking competitors into one giant baseline corpus
    baseline_corpus = " ".join(competitor_articles)

    # Initialize TF-IDF for 2 and 3 word phrases (ignoring common fluff words)
    vectorizer = TfidfVectorizer(ngram_range=(2, 3), stop_words="english", max_features=2000)

    try:
        # Document 0 is our Winner. Document 1 is the Losers' Average.
        tfidf_matrix = vectorizer.fit_transform([top_article, baseline_corpus])
        feature_names = vectorizer.get_feature_names_out()

        winner_scores = tfidf_matrix[0].toarray()[0]
        baseline_scores = tfidf_matrix[1].toarray()[0]

        edge_keywords = []
        for i, phrase in enumerate(feature_names):
            # Calculate the "Gap": Winner's score minus the Baseline's score
            edge_score = winner_scores[i] - baseline_scores[i]

            # If the score is highly positive, it means the winner heavily optimized
            # for this phrase, but the competitors completely missed it.
            if edge_score > 0.03:
                edge_keywords.append({
                    "keyword": str(phrase),
                    "edge_score": round(float(edge_score), 4),
                })

        # Sort by the biggest mathematical edge
        edge_keywords.sort(key=lambda x: x["edge_score"], reverse=True)
        return edge_keywords[:top_n]

    except Exception as e:
        return [{"error": str(e)}]
