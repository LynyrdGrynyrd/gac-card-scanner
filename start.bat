@echo off
REM Optional AI double-check: double-click start-ai-checker.bat (models folder), port 8090.
REM GAC Card Scanner - double-click to start (Windows). Leave this window open while you work.
title GAC Card Scanner (internal pilot)
cd /d "%~dp0"
set PORT=8765
echo === Greater Akron Chamber - Card Scanner (internal pilot) ===
set SCHEME=http
set HOST=127.0.0.1
if not "%GAC_HOST%"=="" set HOST=%GAC_HOST%
set SSL=
REM Round 9: this computer only (127.0.0.1) by default, with or without certificates. Phone mode opens its own small
REM LAN listener for the phone page. Set GAC_HOST=0.0.0.0 to open the whole app to the network on purpose.
if exist "certs\cert.pem" if exist "certs\key.pem" (
  set SCHEME=https
  set SSL=--ssl-certfile certs\cert.pem --ssl-keyfile certs\key.pem
)
if "%HOST%"=="127.0.0.1" (echo Listening on this computer only. Phones: use Upload - Scan with a phone.) else (echo !! GAC_HOST=%HOST%: the whole scanner is reachable from the network. If Windows asks about the firewall, allow PRIVATE networks only.)
set URL=%SCHEME%://localhost:%PORT%/ui
where py >nul 2>nul && (set PY=py -3) || (set PY=python)
%PY% --version >nul 2>nul
if errorlevel 1 (
  echo.
  echo Python 3 is not installed. Install it from https://www.python.org/downloads/
  echo ^(tick "Add python.exe to PATH"^), then double-click this file again.
  pause & exit /b 1
)
if not exist ".venv\Scripts\python.exe" (
  echo First-time setup ^(takes a few minutes^)...
  %PY% -m venv .venv || (echo Could not create environment. & pause & exit /b 1)
)
".venv\Scripts\python.exe" -m pip install -q --upgrade pip >nul 2>nul
REM The tested, fully pinned versions, made for Python 3.12 and 3.13. Only another Python may fall back to the ranges in
REM requirements.txt: on 3.12 and 3.13 something else is wrong (often the internet), and untested versions would hide it.
set FAILED=Installing components failed - check the internet connection, then double-click this file again.
REM One step per line, not in one block: an "exit /b 1" inside a block in a block ended with code 0.
set TESTED=1
".venv\Scripts\python.exe" -m pip install -q -r requirements.lock.txt
if errorlevel 1 set TESTED=
if not defined TESTED ".venv\Scripts\python.exe" -c "import sys; sys.exit(sys.version_info[:2] in ((3, 12), (3, 13)))"
if errorlevel 1 (echo %FAILED% & pause & exit /b 1)
if not defined TESTED echo (The tested versions are for Python 3.12 and 3.13: installing compatible versions for this Python instead.)
if not defined TESTED ".venv\Scripts\python.exe" -m pip install -q -r requirements.txt
if errorlevel 1 (echo %FAILED% & pause & exit /b 1)
set "TESS="
where tesseract >nul 2>nul && set TESS=1
if exist "C:\Program Files\Tesseract-OCR\tesseract.exe" (set TESS=1& set "PATH=%PATH%;C:\Program Files\Tesseract-OCR")
if not defined TESS (
  echo.
  echo !! The card-reading engine ^(Tesseract^) is not installed.
  echo    Ask IT to install it from https://github.com/UB-Mannheim/tesseract/wiki
  echo    ^(default folder C:\Program Files\Tesseract-OCR^). The app will open, but scanning
  echo    will fail until it is installed.
  echo.
)
start "" /b cmd /c "timeout /t 5 >nul & start "" %URL%"
echo Starting... your browser will open %URL%
echo First time? The browser asks you to create the admin account.
echo To stop the scanner, close this window.
".venv\Scripts\python.exe" -m uvicorn app.main:app --host %HOST% --port %PORT% %SSL%
pause
