#!/usr/bin/env bash
# Package Project 3's functions with the shared code into dist/ for `func ... publish`.
set -euo pipefail
cd "$(dirname "$0")"
rm -rf dist && mkdir -p dist/ch11_multiagent/claims dist/ch07_foundry
cp ../function_app.py host.json requirements.txt dist/
cp -r ../../../common dist/common
cp ../../__init__.py dist/ch11_multiagent/
cp ../__init__.py ../models.py ../rules.py ../extraction.py ../scoring.py ../workflow.py ../stores.py \
   dist/ch11_multiagent/claims/
cp ../../../ch07_foundry/__init__.py ../../../ch07_foundry/docintel.py dist/ch07_foundry/
find dist -name __pycache__ -prune -exec rm -rf {} +
echo "dist/ ready"
