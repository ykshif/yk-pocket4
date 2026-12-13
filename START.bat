@echo off
setlocal
cd /d "%~dp0"
set "PYTHONHOME="
set "PYTHONPATH="
set "OSMO_VIDEO_DUMP="
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" -I -u start.py %*
  goto done
)
for %%V in (3.13 3.12 3.14 3.11 3.10) do (
  py -%%V -I -V >nul 2>&1 && (
    py -%%V -I -u start.py %*
    goto done
  )
)
python -I -u start.py %*
:done
set "code=%errorlevel%"
if not "%code%"=="0" if "%~1"=="" pause
exit /b %code%
