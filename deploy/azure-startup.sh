#!/usr/bin/env bash
set -euo pipefail

DATA_DIR="${PATHWAY_DATA_DIR:-/home/pathway-data}"
mkdir -p "$DATA_DIR"

# App Service's built-in Oryx build can be disabled for this small demo. Keep
# the Linux wheels in persistent storage and install them only once.
PACKAGE_DIR="$DATA_DIR/python-packages-v2"
if [ ! -f "$PACKAGE_DIR/.installed" ]; then
  TMP_PACKAGE_DIR="${PACKAGE_DIR}.tmp"
  rm -rf "$TMP_PACKAGE_DIR"
  mkdir -p "$TMP_PACKAGE_DIR"
  python -m pip install --disable-pip-version-check --no-cache-dir \
    --target "$TMP_PACKAGE_DIR" -r /home/site/wwwroot/requirements.txt
  PYTHONPATH="$TMP_PACKAGE_DIR" python -c "import fastapi, httpx, openai, pydantic, uvicorn"
  rm -rf "$PACKAGE_DIR"
  mv "$TMP_PACKAGE_DIR" "$PACKAGE_DIR"
  touch "$PACKAGE_DIR/.installed"
fi
export PYTHONPATH="$PACKAGE_DIR${PYTHONPATH:+:$PYTHONPATH}"

# Keep the demo state in App Service's persistent /home storage. The seed is
# copied only on first deployment so restarts do not reset the demonstration.
if [ ! -f "$DATA_DIR/demo.sqlite3" ] && [ -f "/home/site/wwwroot/deploy/demo.sqlite3" ]; then
  cp "/home/site/wwwroot/deploy/demo.sqlite3" "$DATA_DIR/demo.sqlite3"
fi

export PATHWAY_DATABASE="${PATHWAY_DATABASE:-$DATA_DIR/demo.sqlite3}"
export PATHWAY_KNOWLEDGE_ADMIN_DATABASE="${PATHWAY_KNOWLEDGE_ADMIN_DATABASE:-$DATA_DIR/knowledge-admin.sqlite3}"

exec python -m uvicorn pathway_generator.app:app --host 0.0.0.0 --port "${PORT:-8000}"
