@echo off
rem Opens InternSearch.
rem   start.bat        opens the online website (instant; newest hourly results; Applied is shared with everyone)
rem   start.bat local  builds a copy on this PC at http://127.0.0.1:8001 (works offline, but can't share Applied)
rem The hourly search runs on GitHub, even when this PC is off.
cd /d "%~dp0"
if /i not "%~1"=="local" (
  python -m hunter cloud-open
  if not errorlevel 1 exit /b 0
  echo Could not open the online website, building a local copy instead...
)
if not exist web\node_modules (
  pushd web
  call npm install --no-audit --no-fund
  popd
)
python -m pip install -q -r requirements.txt
python -m hunter cloud-view
pause
