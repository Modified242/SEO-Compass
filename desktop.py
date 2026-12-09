#!/usr/bin/env python3
"""Launch the synced SEO Compass 3.0 CustomTkinter Desktop GUI."""

from __future__ import annotations

import sys
from pathlib import Path

from seo_compass.desktop_app import launch_desktop_app

if __name__ == "__main__":
    sys.exit(launch_desktop_app(root_dir=Path(__file__).resolve().parent))
