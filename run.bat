@echo off
REM MapDSL — convenience wrapper for Windows (cmd.exe / PowerShell).
REM Delegates to run.py, which handles the venv and all commands portably.
REM
REM   run.bat compile mymap.vmdsl
REM   run.bat preview mymap.vmf -o preview.png
REM   run.bat check mymap.vmdsl
REM   run.bat vmf_to_mapdsl input.vmf -o output.vmdsl
REM   run.bat setup
setlocal

set "MAPDSL_ROOT=%~dp0"
set "PYTHON="

REM Prefer an interpreter from PATH: run.py does its own venv detection, so we
REM must not hand it a venv interpreter that may have been built for another OS.
REM The "py" launcher and "python" are probed because "python" on Windows can
REM resolve to the Microsoft Store stub, which exists but refuses to run.
call :try_python py
if not defined PYTHON call :try_python python
if not defined PYTHON call :try_python python3
REM Last resort: an interpreter inside the venv (Windows layout, then POSIX).
if not defined PYTHON call :try_file "%MAPDSL_ROOT%.venv\Scripts\python.exe"
if not defined PYTHON call :try_file "%MAPDSL_ROOT%.venv\bin\python3"
if not defined PYTHON (
    echo ERROR: no Python interpreter found. Install Python 3.10+ first.
    exit /b 1
)

"%PYTHON%" "%MAPDSL_ROOT%run.py" %*
exit /b %ERRORLEVEL%

:try_python
where %~1 >nul 2>nul || exit /b 0
%~1 -c "import sys" >nul 2>nul || exit /b 0
set "PYTHON=%~1"
exit /b 0

:try_file
if not exist "%~1" exit /b 0
"%~1" -c "import sys" >nul 2>nul || exit /b 0
set "PYTHON=%~1"
exit /b 0
