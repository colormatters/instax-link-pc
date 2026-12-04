@echo off
REM Builds dist\InstaxLinkPC-Setup-x.y.z.exe (installer) and a portable zip.
REM Requires Python 3.10+ (python.org). Inno Setup 6 is optional, for the Setup.exe:
REM     winget install JRSoftware.InnoSetup
setlocal
cd /d "%~dp0"

where py >nul 2>nul && (set PY=py -3) || (set PY=python)
if not exist .build-venv (
    %PY% -m venv .build-venv || goto :fail
)
call .build-venv\Scripts\activate.bat
python -m pip install --upgrade pip >nul
python -m pip install -r requirements.txt pyinstaller || goto :fail

pyinstaller --noconfirm --clean instax.spec || goto :fail

powershell -NoProfile -Command "Compress-Archive -Force -Path 'dist\Instax Link PC' -DestinationPath 'dist\InstaxLinkPC-Windows-portable.zip'"

set ISCC=
if exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" set ISCC="%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if exist "%ProgramFiles%\Inno Setup 6\ISCC.exe" set ISCC="%ProgramFiles%\Inno Setup 6\ISCC.exe"
if exist "%LocalAppData%\Programs\Inno Setup 6\ISCC.exe" set ISCC="%LocalAppData%\Programs\Inno Setup 6\ISCC.exe"
if defined ISCC (
    %ISCC% installer.iss || goto :fail
    echo.
    echo Done. Installer: dist\InstaxLinkPC-Setup-1.0.0.exe
) else (
    echo.
    echo Inno Setup not found, so no Setup.exe was made.
    echo Portable build: dist\InstaxLinkPC-Windows-portable.zip
    echo For the installer: winget install JRSoftware.InnoSetup  then run this again.
)
pause
exit /b 0

:fail
echo Build failed.
pause
exit /b 1
