@echo off
setlocal
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 goto fallback
py -3 -IB start.py --open
goto done
:fallback
python -IB start.py --open
:done
if errorlevel 1 (
  echo Check Python 3.11 or later, then try again.
  pause
)
endlocal
