#!/usr/bin/env bash
# Instala o ambiente Python do SmartScanner no servidor Linux.
set -euo pipefail
cd "$(dirname "$0")"

PYTHON_BIN="${PYTHON_BIN:-python3}"
if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
  echo "python3 não encontrado. Instale Python 3 no servidor."
  exit 1
fi

"$PYTHON_BIN" -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r requirements.txt
.venv/bin/python -c "import cv2, numpy, pymupdf, PIL; print('ok', cv2.__version__)"
echo "Ambiente pronto em .venv"
