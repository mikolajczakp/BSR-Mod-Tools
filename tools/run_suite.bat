@echo off
setlocal
set "SCRIPT=%~dp0bsr_suite.py"

if exist "%LOCALAPPDATA%\Programs\Python\Python312\pythonw.exe" (
    start "" "%LOCALAPPDATA%\Programs\Python\Python312\pythonw.exe" "%SCRIPT%"
    exit /b 0
)
if exist "%LOCALAPPDATA%\Programs\Python\Launcher\pyw.exe" (
    start "" "%LOCALAPPDATA%\Programs\Python\Launcher\pyw.exe" "%SCRIPT%"
    exit /b 0
)

python "%SCRIPT%"
if errorlevel 1 (
    echo.
    echo Nie udalo sie uruchomic BSR Mod Suite. Sprawdz czy Python 3 jest zainstalowany.
    pause
)
