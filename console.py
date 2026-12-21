#!/usr/bin/env python3
"""Serve the React-based console using the existing web.py handlers.

This loads the pre-built single-file React app (console/dist/index.html)
and swaps it in for web.DASHBOARD, then starts the same server. All
the same API routes, database access, and command-line options work
exactly like web.py - this just serves a nicer frontend.

Prerequisites:
    cd console && npm ci && npm run build

Usage:
    python console.py --host 127.0.0.1 --port 8901 [--key secret]
"""
from pathlib import Path

if __name__ == "__main__":
    import web

    page = Path(__file__).resolve().parent / "console" / "dist" / "index.html"
    if not page.exists():
        raise SystemExit(
            "console/dist/index.html not found.\n"
            "Build the frontend first:\n"
            "  cd console\n"
            "  npm ci\n"
            "  npm run build"
        )
    web.DASHBOARD = page.read_text(encoding="utf-8").replace(
        "<head>", '<head><meta name="proxyfarm-server" content="local">', 1
    )
    web.main()
