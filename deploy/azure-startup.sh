#!/usr/bin/env bash
set -euo pipefail

DATA_DIR="${PATHWAY_DATA_DIR:-/home/pathway-data}"
mkdir -p "$DATA_DIR"

# Keep the demo state in App Service's persistent /home storage. The seed is
# copied only on first deployment so restarts do not reset the demonstration.
if [ ! -f "$DATA_DIR/demo.sqlite3" ] && [ -f "/home/site/wwwroot/deploy/demo.sqlite3" ]; then
  cp "/home/site/wwwroot/deploy/demo.sqlite3" "$DATA_DIR/demo.sqlite3"
fi

export PATHWAY_DATABASE="${PATHWAY_DATABASE:-$DATA_DIR/demo.sqlite3}"
export PATHWAY_KNOWLEDGE_ADMIN_DATABASE="${PATHWAY_KNOWLEDGE_ADMIN_DATABASE:-$DATA_DIR/knowledge-admin.sqlite3}"

exec python -m uvicorn pathway_generator.app:app --host 0.0.0.0 --port "${PORT:-8000}"
