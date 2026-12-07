#!/usr/bin/env bash
# Mac / Linux 啟動儀表板（Windows 請用 run.bat）
set -e
cd "$(dirname "$0")"

if [ ! -f .venv/installed.ok ]; then
  echo "第一次執行：建立虛擬環境並安裝套件，約需 1-3 分鐘..."
  [ -x .venv/bin/python ] || python3 -m venv .venv
  .venv/bin/python -m pip install --upgrade pip
  .venv/bin/python -m pip install -r requirements.txt || { echo "安裝失敗，請檢查網路後重試"; exit 1; }
  echo ok > .venv/installed.ok
fi

echo "儀表板啟動中：http://localhost:8501 （Ctrl+C 停止）"
exec .venv/bin/python -m streamlit run app.py
