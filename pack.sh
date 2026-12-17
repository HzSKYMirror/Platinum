#!/usr/bin/env bash
# Pack Platinum-<version>.mcdr for release. Run from repo root.
set -euo pipefail
cd "$(dirname "$0")"
VERSION="$(python3 -c 'import json;print(json.load(open("mcdreforged.plugin.json"))["version"])')"
OUT="Platinum-${VERSION}.mcdr"
rm -f Platinum.mcdr Platinum-*.mcdr
zip -r "$OUT" platinum mcdreforged.plugin.json requirements.txt README.md README.en.md LICENSE \
	-x '*__pycache__*' -x '*.pyc'
echo "Built $OUT"
