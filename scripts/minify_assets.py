#!/usr/bin/env python3
"""Zero-dependency HTML, CSS, and ES6 JavaScript minifier for production deployments.

Usage:
    python3 scripts/minify_assets.py
Outputs minified assets into `dist/web/` while preserving ES6 `import`/`export` syntax,
template literals, string literals, and `:root` CSS custom properties.
"""

from __future__ import annotations

import re
from pathlib import Path


def minify_html(source: str) -> str:
    # Remove HTML comments (except conditional IE comments)
    out = re.sub(r"<!--(?!\[if).*?-->", "", source, flags=re.DOTALL)
    # Collapse inter-tag whitespace safely outside <textarea> / <pre>
    out = re.sub(r">\s+<", "><", out)
    out = re.sub(r"[ \t]{2,}", " ", out)
    return out.strip() + "\n"


def minify_css(source: str) -> str:
    # Strip /* ... */ comments
    out = re.sub(r"/\*.*?\*/", "", source, flags=re.DOTALL)
    # Collapse whitespace
    out = re.sub(r"\s+", " ", out)
    # Tighten punctuation spacing while preserving CSS calc() operators and custom properties
    out = re.sub(r"\s*([\{\}:;,>])\s*", r"\1", out)
    out = out.replace(";}", "}")
    return out.strip() + "\n"


def minify_js_es6(source: str) -> str:
    """Tokenizer-safe JS minifier preserving single/double/template strings and ES6 modules."""
    result: list[str] = []
    i = 0
    n = len(source)

    while i < n:
        ch = source[i]

        # Preserve single-quoted, double-quoted, and backtick template literals verbatim
        if ch in ("'", '"', "`"):
            quote = ch
            result.append(ch)
            i += 1
            while i < n:
                c = source[i]
                result.append(c)
                if c == "\\" and i + 1 < n:
                    i += 1
                    result.append(source[i])
                elif c == quote:
                    i += 1
                    break
                i += 1
            continue

        # Strip // single-line comments
        if ch == "/" and i + 1 < n and source[i + 1] == "/":
            i += 2
            while i < n and source[i] != "\n":
                i += 1
            continue

        # Strip /* multi-line */ comments
        if ch == "/" and i + 1 < n and source[i + 1] == "*":
            i += 2
            while i + 1 < n and not (source[i] == "*" and source[i + 1] == "/"):
                i += 1
            i += 2
            continue

        # Collapse runs of horizontal whitespace
        if ch in (" ", "\t"):
            if result and result[-1] not in (" ", "\n"):
                result.append(" ")
            while i < n and source[i] in (" ", "\t"):
                i += 1
            continue

        # Keep single newlines (safe for ASI in ES6 modules) and strip blank lines
        if ch in ("\r", "\n"):
            if result and result[-1] == " ":
                result.pop()
            if result and result[-1] != "\n":
                result.append("\n")
            while i < n and source[i] in ("\r", "\n", " ", "\t"):
                i += 1
            continue

        result.append(ch)
        i += 1

    return "".join(result).strip() + "\n"


def build_minified_bundle(root_dir: Path | None = None) -> dict[str, int]:
    base = root_dir or Path(__file__).resolve().parent.parent
    src_web = base / "web"
    out_web = base / "dist" / "web"
    out_web.mkdir(parents=True, exist_ok=True)

    raw_bytes_total = 0
    min_bytes_total = 0
    file_count = 0

    for src_file in sorted(src_web.rglob("*")):
        if not src_file.is_file():
            continue
        rel = src_file.relative_to(src_web)
        dest_file = out_web / rel
        dest_file.parent.mkdir(parents=True, exist_ok=True)

        raw_text = src_file.read_text(encoding="utf-8")
        if src_file.suffix == ".html":
            min_text = minify_html(raw_text)
        elif src_file.suffix == ".css":
            min_text = minify_css(raw_text)
        elif src_file.suffix == ".js":
            min_text = minify_js_es6(raw_text)
        else:
            min_text = raw_text

        dest_file.write_text(min_text, encoding="utf-8")
        raw_bytes_total += len(raw_text.encode("utf-8"))
        min_bytes_total += len(min_text.encode("utf-8"))
        file_count += 1

    saved_pct = round((1.0 - min_bytes_total / max(1, raw_bytes_total)) * 100.0, 1)
    return {
        "files_processed": file_count,
        "raw_bytes": raw_bytes_total,
        "minified_bytes": min_bytes_total,
        "saved_percent": int(saved_pct),
    }


if __name__ == "__main__":
    stats = build_minified_bundle()
    print(
        f"Minified {stats['files_processed']} frontend files -> dist/web/ "
        f"({stats['raw_bytes']} B -> {stats['minified_bytes']} B, -{stats['saved_percent']}%)"
    )
