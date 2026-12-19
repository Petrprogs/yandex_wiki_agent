#!/bin/bash
# Build store-ready zips (manifest.json at zip root) into dist/.
set -euo pipefail
cd "$(dirname "$0")/.."

mkdir -p dist
rm -f dist/yandex-wiki-agent-chrome.zip dist/yandex-wiki-agent-firefox.zip

(cd extension && zip -qr ../dist/yandex-wiki-agent-chrome.zip . -x '*.DS_Store')
(cd extension-firefox && zip -qr ../dist/yandex-wiki-agent-firefox.zip . -x '*.DS_Store')

echo "built:"
ls -lh dist/
unzip -l dist/yandex-wiki-agent-chrome.zip | head -5 || true
unzip -l dist/yandex-wiki-agent-firefox.zip | head -5 || true
