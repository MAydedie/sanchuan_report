@echo off
setlocal EnableExtensions DisableDelayedExpansion
pushd "%~dp0" || exit /b 1
set "REPORTPREP_PY=.venv\Scripts\python.exe"

if not exist "%REPORTPREP_PY%" goto install
"%REPORTPREP_PY%" -c "import sys, importlib.util as u; sys.exit(0 if (3,11) <= sys.version_info[:2] < (3,15) and all(u.find_spec(p) for p in ('fastapi','uvicorn','httpx','jsonschema','langextract','sqlglot')) else 1)" >nul 2>&1
if not errorlevel 1 goto credentials

:install
where.exe uv >nul 2>&1
if errorlevel 1 (
    echo ReportPrep needs uv to install its Python environment. Install uv and run start.cmd again. 1>&2
    goto failed
)
uv sync --locked --extra extraction --python 3.13
if errorlevel 1 (
    echo Could not prepare the Python environment. See the uv error above. 1>&2
    goto failed
)

:credentials
call :check_key
if not errorlevel 1 goto launch
if not "%errorlevel%"=="2" goto failed
echo First run: enter your own DeepSeek API key at the hidden prompt.
"%REPORTPREP_PY%" -m reportprep.credentials set
if errorlevel 1 goto failed
call :check_key
if errorlevel 1 (
    echo ReportPrep could not load the saved key under the current configuration. 1>&2
    goto failed
)

:launch
echo ReportPrep API: http://127.0.0.1:8791/docs
"%REPORTPREP_PY%" -m reportprep
set "REPORTPREP_EXIT=%errorlevel%"
popd
exit /b %REPORTPREP_EXIT%

:check_key
"%REPORTPREP_PY%" -c "import sys; from reportprep.config import load_settings; s=load_settings(); sys.exit(0 if s.api_key and s.require_api_key() else 2)"
exit /b %errorlevel%

:failed
popd
exit /b 1
