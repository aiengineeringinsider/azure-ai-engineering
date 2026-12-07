#!/usr/bin/env bash
# Package the function with the shared code (common/ and ch08_ingestion/) into dist/.
set -euo pipefail
cd "$(dirname "$0")"
rm -rf dist && mkdir -p dist
cp function_app.py host.json requirements.txt dist/
cp -r ../../common dist/common
mkdir -p dist/ch08_ingestion && cp ../__init__.py ../chunking.py ../pipeline.py ../azure_adapters.py dist/ch08_ingestion/
find dist -name __pycache__ -prune -exec rm -rf {} +
echo "dist/ ready: cd dist && func azure functionapp publish <app-name> --python"
