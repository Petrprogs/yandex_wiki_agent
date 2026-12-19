#!/bin/bash
cd "$(dirname "$0")"

# Playwright browsers cache (override with PLAYWRIGHT_BROWSERS_PATH if needed)
export PLAYWRIGHT_BROWSERS_PATH="${PLAYWRIGHT_BROWSERS_PATH:-$HOME/.cache/ms-playwright}"

source venv/bin/activate
exec python server.py
