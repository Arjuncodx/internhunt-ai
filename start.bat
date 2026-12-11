@echo off
rem Opens InternSearch on this PC: http://127.0.0.1:8001
rem The hourly search runs on GitHub (even when this PC is off). This window downloads the latest results and
rem shows them. Open it again (or refresh after reopening) to get newer results. Close the window to stop.
rem (The old fully-local mode is still available: python -m hunter web)
cd /d "%~dp0"
if not exist web\node_modules (
  pushd web
  call npm install --no-audit --no-fund
  popd
)
python -m pip install -q -r requirements.txt
python -m hunter cloud-view
pause
