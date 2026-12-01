#!/usr/bin/env python3
"""Launch the SEO Compass local Web UI & REST API server (Zero external dependencies)."""

from __future__ import annotations

import argparse
import threading
import webbrowser
from pathlib import Path

from seo_compass.server import run_server


def main() -> None:
    parser = argparse.ArgumentParser(
        description="SEO Compass — Zero-cost Keyword Research, Trends Scaling & Repo Angle Engine"
    )
    parser.add_argument("--host", default="127.0.0.1", help="Bind address (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8765, help="Port number (default: 8765)")
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="Do not automatically open the Web UI in your default browser",
    )
    args = parser.parse_args()

    root_dir = Path(__file__).resolve().parent
    server = run_server(root_dir, host=args.host, port=args.port)
    url = f"http://{args.host}:{args.port}"

    print("=" * 62)
    print("  SEO Compass is running!")
    print(f"  Dashboard URL : {url}")
    print("  Press Ctrl+C to stop.")
    print("=" * 62)

    if not args.no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down SEO Compass...")
        server.server_close()


if __name__ == "__main__":
    main()
