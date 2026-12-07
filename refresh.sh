#!/usr/bin/env bash
# Mac / Linux 一次抓齊今日資料（Windows 請用 refresh.bat；可放進 cron）
set -e
cd "$(dirname "$0")"
[ -x .venv/bin/python ] || { echo "請先執行一次 ./run.sh 建立環境"; exit 1; }
exec .venv/bin/python refresh.py
