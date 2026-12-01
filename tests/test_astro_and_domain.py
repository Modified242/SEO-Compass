"""Unit tests for Astrology Domain Features: Ephemeris & Transit Auto-Briefs,
JSON-LD Schema Validator, Oracle Q&A Miner, and Visual Platform Social Auditing."""

from __future__ import annotations

import struct
import tempfile
import unittest
import zlib
from datetime import datetime, timezone
from pathlib import Path

from seo_compass.astro_radar import auto_draft_upcoming_transit_briefs, get_upcoming_celestial_events
from seo_compass.autocomplete import classify_oracle_category, format_oracle_system_prompt_pack
from seo_compass.db import CompassDB
from seo_compass.profiles import DEFAULT_ASTRO_PROFILE
from seo_compass.repo_scanner import evaluate_repo_fit, scan_repository
from seo_compass.schema_validator import generate_astrology_json_ld, validate_json_ld_payload


def _make_minimal_png(width: int, height: int) -> bytes:
    def _chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    raw_scanline = b"\x00" + b"\x00\x00\x00" * min(width, 4)
    idat = zlib.compress(raw_scanline)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")


class TestAstroAndDomainFeatures(unittest.TestCase):
    def test_meeus_ephemeris_and_transit_auto_briefs(self) -> None:
        start = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
        events = get_upcoming_celestial_events(start_dt=start, days_ahead=30)
        new_moons = [e for e in events if e["event_type"] == "New Moon"]
        self.assertTrue(any(nm["sign"] == "Sagittarius" and nm["date"] in {"2026-12-08", "2026-12-09"} for nm in new_moons))

        with tempfile.TemporaryDirectory() as tmp:
            db = CompassDB(Path(tmp) / "transit.db")
            prof = dict(DEFAULT_ASTRO_PROFILE)
            prof["repo_path"] = ""
            res = auto_draft_upcoming_transit_briefs(prof, db, start_dt=start, window_days=14)
            self.assertGreaterEqual(res["drafted_count"], 1)
            kanban_cards = db.list_kanban("astro-insight")
            self.assertTrue(any("new moon in sagittarius" in c["primary_keyword"] for c in kanban_cards))

    def test_astrology_json_ld_generator_and_validator(self) -> None:
        doc = generate_astrology_json_ld(
            schema_kind="astrological_event",
            profile=DEFAULT_ASTRO_PROFILE,
            data={
                "slug": "articles/transits/new-moon-sagittarius.html",
                "headline": "New Moon in Sagittarius December 2026",
                "start_date": "2026-12-09T00:54:00Z",
                "faqs": [{"question": "When is the New Moon in Sagittarius?", "answer": "December 8/9, 2026 at 16 degrees Sagittarius."}],
            },
        )
        val = validate_json_ld_payload(doc)
        self.assertTrue(val["schema_org_valid"])
        self.assertIn("Event", val["detected_types"])
        self.assertIn("FAQPage", val["detected_types"])
        self.assertTrue(any("FAQPage" in c for c in val["eligibility_caveats"]))

        invalid = validate_json_ld_payload({"@context": "https://schema.org", "@type": "Event", "name": "Missing StartDate"})
        self.assertFalse(invalid["schema_org_valid"])

    def test_oracle_qa_prompt_pack(self) -> None:
        self.assertEqual(classify_oracle_category("what does temperance tarot card mean in love"), "Tarot Divination")
        self.assertEqual(classify_oracle_category("why do i keep seeing 444 angel number"), "Numerology & Synchronicity")
        pack = format_oracle_system_prompt_pack(
            "temperance tarot",
            [{"question": "what does temperance mean?", "category": "Tarot Divination"}],
        )
        self.assertIn("The Seer's Sphere", pack)

    def test_repo_duplicate_shield_and_visual_social_auditor(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "articles" / "zodiac").mkdir(parents=True)
            (repo / "image").mkdir(parents=True)
            # Create a 1000x1500 (2:3 vertical Pinterest-optimal) PNG asset!
            (repo / "image" / "pin.png").write_bytes(_make_minimal_png(1000, 1500))

            (repo / "articles" / "zodiac" / "sagittarius.html").write_text(
                '<html><head>'
                '<title>Sagittarius – Freedom & Truth | Astro Insight</title>'
                '<meta property="og:title" content="Sagittarius Guide">'
                '<meta property="og:description" content="Deep zodiac guide.">'
                '<meta property="og:url" content="https://astroinsight.space/articles/zodiac/sagittarius.html">'
                '<meta property="og:image" content="https://astroinsight.space/image/pin.png">'
                '<meta name="twitter:card" content="summary_large_image">'
                '<meta name="twitter:image" content="https://astroinsight.space/image/pin.png">'
                '</head><body><h1>Sagittarius</h1></body></html>',
                encoding="utf-8",
            )

            scan = scan_repository(str(repo))
            self.assertEqual(scan["page_count"], 1)
            soc = scan["pages"][0]["social_audit"]
            self.assertEqual(soc["social_score"], 100)
            self.assertEqual(soc["platform_fit"]["pinterest_2_3_vertical"], "optimal")

            dup_fit = evaluate_repo_fit("sagittarius zodiac sign traits", scan, [], DEFAULT_ASTRO_PROFILE)
            self.assertEqual(dup_fit["status"], "already_covered")

            spinoff = evaluate_repo_fit("sagittarius tarot card", scan, [], DEFAULT_ASTRO_PROFILE)
            self.assertEqual(spinoff["status"], "fresh_spinoff")
