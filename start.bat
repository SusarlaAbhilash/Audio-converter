@echo off
setlocal
cd /d "%~dp0"
if not exist .venv (
  py -3.11 -m venv .venv 2>nul || py -3.12 -m venv .venv || python -m venv .venv
)
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip
pip install -r backend\requirements.txt
set PYTHONPATH=%CD%
echo Starting StudioVoice at http://127.0.0.1:8000
echo Start the Maya 2 Native GPU inference server separately to enable audio rendering.
python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
