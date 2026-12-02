"""Verification tests for the standalone serverless root `index.html` web application."""

from __future__ import annotations

import re
import subprocess
import tempfile
import unittest
from pathlib import Path


class TestStandaloneServerlessHtml(unittest.TestCase):
    def test_standalone_index_html_structure_and_js_syntax(self) -> None:
        root = Path(__file__).resolve().parent.parent
        html_path = root / "index.html"
        self.assertTrue(html_path.is_file(), "Root standalone index.html must exist")

        html = html_path.read_text(encoding="utf-8")
        # Must NOT use type="module" so file:// double-click works in Chrome/Safari without CORS blocks
        self.assertNotIn('type="module"', html)
        self.assertIn("suggestqueries.google.com/complete/search", html)
        self.assertIn("wikimedia.org/api/rest_v1/metrics/pageviews", html)
        self.assertIn("webkitdirectory", html)

        script_matches = re.findall(r"<script>([\s\S]*?)</script>", html)
        self.assertEqual(len(script_matches), 1)

        with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=False) as tmp_js:
            tmp_js.write(script_matches[0])
            tmp_js_path = Path(tmp_js.name)

        try:
            proc = subprocess.run(
                ["/usr/local/bin/node", "--check", str(tmp_js_path)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, f"JS syntax error: {proc.stderr}")
        finally:
            tmp_js_path.unlink(missing_ok=True)
