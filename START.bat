@echo off
rem PBP Studio launcher.
rem Sets up a local Python environment on first run (Pillow + numpy + scipy),
rem then starts the local web app and opens the browser. Nothing is installed system-wide.
rem Arguments go to app\server.py: --help and --version print and exit (no setup, no browser),
rem --check [--json] reports health without starting the server, --no-browser starts the server
rem without opening a tab.
setlocal
cd /d "%~dp0"

set "PBP_META="
for %%A in (%*) do (
    if /i "%%~A"=="-h" set "PBP_META=1"
    if /i "%%~A"=="--help" set "PBP_META=1"
    if /i "%%~A"=="-V" set "PBP_META=1"
    if /i "%%~A"=="--version" set "PBP_META=1"
)

if exist ".venv\Scripts\python.exe" goto run
if defined PBP_META goto meta

echo First run - creating a local Python environment...
where py >nul 2>nul
if %errorlevel%==0 (
    py -3 -m venv .venv
) else (
    where python >nul 2>nul
    if %errorlevel%==0 (
        python -m venv .venv
    ) else (
        goto nopython
    )
)
if not exist ".venv\Scripts\python.exe" goto nopython

echo Installing requirements (one time)...
".venv\Scripts\python.exe" -m pip install --quiet --disable-pip-version-check -r requirements.txt
if not %errorlevel%==0 goto pipfail

:run
rem server.py prints the real address (PBP_PORT) once it listens; a bad flag prints only the usage error
".venv\Scripts\python.exe" "app\server.py" %*
exit /b %errorlevel%

:meta
rem --help / --version need no packages: answer with any Python 3, skip the first-run setup
where py >nul 2>nul
if not %errorlevel%==0 goto meta_python
py -3 "app\server.py" %*
exit /b %errorlevel%
:meta_python
where python >nul 2>nul
if not %errorlevel%==0 goto nopython
python "app\server.py" %*
exit /b %errorlevel%

:nopython
echo.
echo Python 3.11+ was not found.
echo Install it from https://www.python.org/downloads/ (tick "Add python.exe to PATH") and run this file again.
rem keep a double-clicked window open; a call with arguments (terminal, agent) never waits for a key
if "%~1"=="" pause
exit /b 1

:pipfail
echo.
echo Could not install the Python requirements. Check your internet connection and try again.
if "%~1"=="" pause
exit /b 1
