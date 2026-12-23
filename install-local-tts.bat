@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  echo Creating StudioVoice Python environment...
  py -3.11 -m venv .venv 2>nul
  if errorlevel 1 py -3.12 -m venv .venv
  if errorlevel 1 (
    echo Could not create a Python 3.11/3.12 environment. Install Python 3.11 or 3.12 first.
    pause
    exit /b 1
  )
)

set "PY=%CD%\.venv\Scripts\python.exe"
echo.
echo Installing CPU-only PyTorch. This does not use your MX250 GPU.
"%PY%" -m pip install --upgrade pip
if errorlevel 1 goto :failed
"%PY%" -m pip install "torch>=2.4" --index-url https://download.pytorch.org/whl/cpu
if errorlevel 1 goto :failed
"%PY%" -m pip install -r backend\requirements.txt -r requirements-local-tts.txt
if errorlevel 1 goto :failed

echo.
echo Installing the English text normalisation model used by Mithi...
"%PY%" -m spacy download en_core_web_sm
if errorlevel 1 goto :failed

echo.
echo Downloading the compact Mithi v1 Edge model files...
"%PY%" tools\download_mithi_model.py
if errorlevel 1 goto :failed

echo.
echo Local CPU speech engine installation completed.
echo Next: double-click start-local-tts.bat, then start.bat in another window.
pause
exit /b 0

:failed
echo.
echo Installation failed. Copy the complete error output and share it for diagnosis.
pause
exit /b 1
