@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  echo Creating Python virtual environment...
  py -3.13 -m venv .venv
  if errorlevel 1 (
    echo Python 3.13 was not found. Install Python 3.13 from https://www.python.org/downloads/ and try again.
    pause
    exit /b 1
  )
)

call ".venv\Scripts\activate.bat"
python -c "import fastapi, uvicorn, pptx, fitz, PIL, requests" >nul 2>nul
if errorlevel 1 (
  echo Installing ClueFolio dependencies...
  python -m pip install --upgrade pip
  python -m pip install -r requirements.txt
  if errorlevel 1 (
    echo Dependency installation failed.
    pause
    exit /b 1
  )
)

echo Starting ClueFolio at http://127.0.0.1:8000
start "" http://127.0.0.1:8000
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
pause
