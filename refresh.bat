@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (echo 請先執行一次 run.bat & pause & exit /b 1)
".venv\Scripts\python.exe" refresh.py
pause
