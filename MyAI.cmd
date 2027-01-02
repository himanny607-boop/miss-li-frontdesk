@echo off
setlocal
cd /d "%~dp0" || exit /b 1
where py >nul 2>nul
if errorlevel 1 goto fallback
py -3 -IB start.py --my-ai
goto done
:fallback
python -IB start.py --my-ai
:done
set "result=%errorlevel%"
pause
exit /b %result%
