"""Integration tests for HTTP REST endpoints, LLM Cascade fallback, and ES6 Asset Minifier."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from pathlib import Path

from scripts.minify_assets import build_minified_bundle, minify_js_es6
from seo_compass.llm_cascade import LLMCascadeClient
from seo_compass.profiles import ProfileManager
from seo_compass.server import CompassAppContext, create_handler


class TestServerLLMAndMinifier(unittest.TestCase):
    def test_llm_cascade_graceful_deterministic_fallback(self) -> None:
        client = LLMCascadeClient(db=None)
        res = client.synthesize_brief_strategy(
            primary_keyword="sagittarius tarot card",
            brand_name="Astro Insight",
            angle="tarot",
            in_topic_keywords=["temperance tarot card", "8 of wands"],
            competitor_h2s=["Why Temperance Rules Sagittarius"],
        )
        self.assertTrue(len(res["editorial_hook"]) > 15)
        self.assertTrue(len(res["section_talking_points"]) >= 2)

    def test_asset_minifier_preserves_es6_modules_and_reduces_size(self) -> None:
        sample_es6 = """
        // Comment to strip
        import { state } from "./state.js";
        export function greet(name) {
          const tpl = `Hello   ${name} // keep url https://astroinsight.space`;
          return tpl;
        }
        """
        minified = minify_js_es6(sample_es6)
        self.assertIn('import { state } from "./state.js";', minified)
        self.assertIn("https://astroinsight.space", minified)
        self.assertNotIn("Comment to strip", minified)

        root = Path(__file__).resolve().parent.parent
        stats = build_minified_bundle(root)
        self.assertGreaterEqual(stats["files_processed"], 7)
        self.assertLess(stats["minified_bytes"], stats["raw_bytes"])

    def test_http_api_v2_endpoints(self) -> None:
        class _DummySocket:
            def __init__(self, raw_request: bytes) -> None:
                self._in = io.BytesIO(raw_request)
                self.out = io.BytesIO()

            def makefile(self, mode: str, *args: object, **kwargs: object) -> io.BytesIO:
                return self._in if "r" in mode else self.out

            def sendall(self, data: bytes) -> None:
                self.out.write(data)

            def close(self) -> None:
                pass

        class _DummyServer:
            server_name = "localhost"
            server_port = 8765

        def dispatch_http(handler_cls: type, raw_req: str) -> tuple[int, str]:
            sock = _DummySocket(raw_req.encode("utf-8"))
            handler_cls(sock, ("127.0.0.1", 55555), _DummyServer())
            resp_text = sock.out.getvalue().decode("utf-8", errors="replace")
            head, _, body = resp_text.partition("\r\n\r\n")
            status_code = int(head.splitlines()[0].split()[1])
            return status_code, body

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(__file__).resolve().parent.parent
            ctx = CompassAppContext(root_dir=root, data_dir=Path(tmp))
            ctx.profiles = ProfileManager(Path(tmp) / "profiles")
            handler_cls = create_handler(ctx)

            code, body = dispatch_http(handler_cls, "GET /api/health HTTP/1.1\r\nHost: localhost\r\n\r\n")
            self.assertEqual(code, 200)
            self.assertEqual(json.loads(body)["version"], "2.0.0")

            code, body = dispatch_http(handler_cls, "GET /api/db/export?target=d1 HTTP/1.1\r\nHost: localhost\r\n\r\n")
            self.assertEqual(code, 200)
            self.assertIn("CREATE TABLE IF NOT EXISTS http_cache", body)

            code, body = dispatch_http(handler_cls, "GET /js/app.js HTTP/1.1\r\nHost: localhost\r\n\r\n")
            self.assertEqual(code, 200)
            self.assertIn('from "./state.js"', body)

            # Verify /api/research routes extraction_mode and returns keywords + mode_used
            ctx.db.set_cache(
                "autocomplete:v2:en:us:0:sagittarius tarot",
                "autocomplete",
                {
                    "seed": "sagittarius tarot",
                    "prompt_count": 1,
                    "keywords": [
                        {
                            "keyword": "sagittarius tarot card",
                            "chrome_relevance": 900,
                            "suggest_score": 82.0,
                            "best_rank": 1,
                            "hit_count": 2,
                        }
                    ],
                },
                ttl_seconds=3600,
            )
            payload = json.dumps(
                {
                    "profile_id": "astro-insight",
                    "seeds": ["sagittarius tarot"],
                    "extraction_mode": "edge",
                    "trends_enabled": False,
                    "serp_enabled": False,
                    "articles_corpus": [
                        "Sagittarius tarot card mastery covers temperance alchemy, celestial fire wisdom, and rider waite symbolism.",
                        "General tarot spreads explain major arcana archetypes, upright meanings, and beginner journaling routines.",
                    ],
                }
            )
            req = (
                "POST /api/research HTTP/1.1\r\n"
                "Host: localhost\r\n"
                "Content-Type: application/json\r\n"
                f"Content-Length: {len(payload.encode('utf-8'))}\r\n\r\n"
                f"{payload}"
            )
            code, body = dispatch_http(handler_cls, req)
            self.assertEqual(code, 200)
            parsed = json.loads(body)
            self.assertEqual(parsed["mode_used"], "edge")
            self.assertIn("keywords", parsed)
            self.assertIsInstance(parsed["keywords"], list)
            self.assertEqual(parsed["serp_corpus_count"], 2)
