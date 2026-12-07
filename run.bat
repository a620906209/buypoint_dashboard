@echo off
chcp 65001 >nul
cd /d "%~dp0"

if not exist ".venv\installed.ok" (
  echo 第一次執行：建立虛擬環境並安裝 Streamlit，約需 1-3 分鐘...
  if not exist ".venv\Scripts\python.exe" (
    where python >nul 2>nul && (python -m venv .venv) || (py -3 -m venv .venv)
  )
  ".venv\Scripts\python.exe" -m pip install --upgrade pip
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt || (echo 安裝失敗，請檢查網路後重試 & pause & exit /b 1)
  echo ok> ".venv\installed.ok"
)

start "" cmd /c "timeout /t 4 >nul & start http://localhost:8501"
echo 儀表板啟動中：http://localhost:8501 （關閉這個視窗即停止）
".venv\Scripts\python.exe" -m streamlit run app.py
pause
