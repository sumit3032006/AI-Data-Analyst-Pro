@echo off
setlocal EnableExtensions
cd /d "%~dp0"

if exist ".venv\Scripts\python.exe" goto venv_ready

echo Creating virtual environment...
set "PY="
py -3.12 -c "import sys" >nul 2>&1 && set "PY=py -3.12"
if not defined PY (py -3.13 -c "import sys" >nul 2>&1 && set "PY=py -3.13")
if not defined PY (py -3.11 -c "import sys" >nul 2>&1 && set "PY=py -3.11")
if not defined PY (python -c "import sys; sys.exit(0 if (3,11)<=sys.version_info<(3,14) else 1)" >nul 2>&1 && set "PY=python")
if not defined PY (
  echo Python 3.11, 3.12 or 3.13 is required. Install it from python.org and run this file again.
  pause
  exit /b 1
)
%PY% -m venv .venv
if errorlevel 1 (
  echo Could not create the virtual environment.
  pause
  exit /b 1
)

:venv_ready
".venv\Scripts\python.exe" -c "import sys; sys.exit(0 if (3,11)<=sys.version_info<(3,14) else 1)"
if errorlevel 1 (
  echo This .venv uses an unsupported Python version. Delete the .venv folder and run this file again.
  pause
  exit /b 1
)

".venv\Scripts\python.exe" -c "import streamlit, duckdb, pandas, plotly, pyarrow, openpyxl, xlsxwriter, pdfplumber, docx, PIL, pydantic, httpx, reportlab, cryptography, lxml, matplotlib" >nul 2>&1
if errorlevel 1 (
  echo Installing requirements, this can take a few minutes the first time...
  ".venv\Scripts\python.exe" -m pip install --upgrade pip
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt
  if errorlevel 1 (
    echo Installation failed. See the messages above.
    pause
    exit /b 1
  )
)

".venv\Scripts\python.exe" -m streamlit run ai_data_analyst_pro.py --server.headless false --server.maxUploadSize 1024 --browser.gatherUsageStats false
pause
