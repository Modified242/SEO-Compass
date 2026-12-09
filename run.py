#!/usr/bin/env python3
"""Launch SEO Compass 3.0 — Web UI & REST API Server (default) or Synced Desktop GUI (`--desktop`)."""

from __future__ import annotations

import argparse
import sys
import threading
import webbrowser
from pathlib import Path

from seo_compass import __version__
from seo_compass.desktop_app import launch_desktop_app
from seo_compass.server import run_server


def main() -> None:
    parser = argparse.ArgumentParser(
        description="SEO Compass 3.0 — Unified Multi-Channel Trend Radar, Competitor Spy, LLM Brief Cascade & Site Health Suite"
    )
    parser.add_argument("--host", default="127.0.0.1", help="Bind address (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8765, help="Port number (default: 8765)")
    parser.add_argument(
        "--desktop",
        action="store_true",
        help="Launch the synced CustomTkinter Desktop GUI (shares the same SQLite DB & engines)",
    )
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="Do not automatically open the Web UI in your default browser",
    )
    args = parser.parse_args()

    root_dir = Path(__file__).resolve().parent
    if args.desktop:
        sys.exit(launch_desktop_app(root_dir=root_dir, web_port=args.port))

    server = run_server(root_dir, host=args.host, port=args.port)
    url = f"http://{args.host}:{args.port}"

    print("=" * 66)
    print(f"  SEO Compass {__version__} is running!")
    print(f"  Web Dashboard : {url}")
    print("  Desktop GUI   : python3 run.py --desktop  (or python3 desktop.py)")
    print("  Press Ctrl+C to stop.")
    print("=" * 66)

    if not args.no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down SEO Compass...")
        server.server_close()


if __name__ == "__main__":
    main()
