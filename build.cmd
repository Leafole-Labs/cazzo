@echo off
setlocal EnableExtensions

set "ROOT=%~dp0"
if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"

where python >nul 2>nul
if %errorlevel%==0 (
  set "PY=python"
) else (
  where py >nul 2>nul
  if %errorlevel%==0 (
    set "PY=py -3"
  ) else (
    echo ERROR: Python nao encontrado no PATH.
    exit /b 1
  )
)

%PY% "%ROOT%\scripts\build_windows.py" %*
exit /b %errorlevel%
