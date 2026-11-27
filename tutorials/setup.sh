#!/usr/bin/env bash
# macOS / Linux setup: run from the tutorials/ folder:  ./setup.sh
set -euo pipefail
MODEL="${OLLAMA_MODEL:-qwen3:8b}"
EMBED="${OLLAMA_EMBED_MODEL:-nomic-embed-text}"

if ! command -v ollama >/dev/null 2>&1; then
  echo "Ollama not found. Install it from https://ollama.com/download and re-run."
  exit 1
fi

echo "Pulling $MODEL and $EMBED ..."
ollama pull "$MODEL"
ollama pull "$EMBED"

echo "Creating virtual environment in .venv ..."
python3 -m venv .venv
./.venv/bin/python -m pip install --upgrade pip
./.venv/bin/python -m pip install -r requirements-all.txt pytest

echo
echo "Done! Activate with:  source .venv/bin/activate"
echo "Then try:  python foundations/01_hello_ollama/main.py"
