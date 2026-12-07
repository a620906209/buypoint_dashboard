#!/usr/bin/env bash
# Mac / Linux 跑測試（Windows 請用 run_tests.bat）。./run_tests.sh quick 可跳過頁面測試
set -e
cd "$(dirname "$0")"
[ -x .venv/bin/python ] || { echo "請先執行一次 ./run.sh 建立環境"; exit 1; }
.venv/bin/python -c "import pytest" 2>/dev/null || .venv/bin/python -m pip install -r requirements-dev.txt
if [ "$1" = "quick" ]; then
  echo "快速模式：跳過頁面測試"
  exec .venv/bin/python -m pytest -m "not pages"
fi
exec .venv/bin/python -m pytest "$@"
