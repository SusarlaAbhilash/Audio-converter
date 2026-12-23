@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  echo StudioVoice environment not found. Run install-local-tts.bat first.
  pause
  exit /b 1
)
if not exist "models\mithi-v1-edge\run.py" (
  echo Mithi Edge model files not found. Run install-local-tts.bat first.
  pause
  exit /b 1
)

set "OMP_NUM_THREADS=4"
set "MKL_NUM_THREADS=4"
echo Starting Mithi v1 Edge locally on CPU...
echo This terminal must remain open while StudioVoice generates audio.
".venv\Scripts\python.exe" tools\mithi_server.py --model-dir "models\mithi-v1-edge" --host 127.0.0.1 --port 8080 --threads 4
if errorlevel 1 (
  echo.
  echo Local TTS server stopped with an error. Copy the output above for diagnosis.
  pause
)
