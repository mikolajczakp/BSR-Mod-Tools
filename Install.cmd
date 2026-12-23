@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "PYTHONUTF8=1"
set "PYTHONPATH="
set "PYTHONHOME="
echo BSR Early Access - przeczytaj INSTALL.md przed instalacja.
py -3.12 -V >nul 2>&1
if errorlevel 1 (
    python -B install_ea.py
) else (
    py -3.12 -B install_ea.py
)
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" echo Instalacja przerwana. Zobacz INSTALL.md.
pause
exit /b %RC%
