@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (echo 請先執行一次 run.bat 建立環境 & pause & exit /b 1)
".venv\Scripts\python.exe" -c "import pytest" 2>nul || ".venv\Scripts\python.exe" -m pip install -r requirements-dev.txt
if /i "%~1"=="quick" (
  echo 快速模式：跳過頁面測試
  ".venv\Scripts\python.exe" -m pytest -m "not pages"
) else (
  ".venv\Scripts\python.exe" -m pytest %*
)
pause
