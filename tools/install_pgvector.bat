@echo off
rem Install VS C++ Build Tools (if missing) and build pgvector into PostgreSQL 18.
setlocal
set "PGROOT=C:\Program Files\PostgreSQL\18"
set "PGV_TAG=v0.8.6"
set "VSWHERE=%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe"

rem --- relaunch as administrator ---
net session >nul 2>&1
if not errorlevel 1 goto :admin
echo Requesting administrator rights...
powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
exit /b

:admin
call :find_vs
if defined VSDIR goto :build

echo [1/3] Installing C++ Build Tools. This takes a while...
set "BT=%TEMP%\vs_BuildTools.exe"
curl.exe -fL -o "%BT%" https://aka.ms/vs/17/release/vs_BuildTools.exe
if errorlevel 1 goto :fail
start /wait "" "%BT%" --passive --wait --norestart --add Microsoft.VisualStudio.Workload.VCTools --includeRecommended
echo Installer exit code: %ERRORLEVEL%  (3010 = reboot required)
call :find_vs
if not defined VSDIR goto :fail

:build
echo [2/3] Downloading pgvector %PGV_TAG%...
call "%VSDIR%\VC\Auxiliary\Build\vcvars64.bat"
if errorlevel 1 goto :fail
set "WORK=%TEMP%\pgvector_build_%RANDOM%"
git clone --depth 1 --branch %PGV_TAG% https://github.com/pgvector/pgvector.git "%WORK%"
if errorlevel 1 goto :fail
cd /d "%WORK%"

echo [3/3] Building and installing...
nmake /F Makefile.win
if errorlevel 1 goto :fail
nmake /F Makefile.win install
if errorlevel 1 goto :fail
if not exist "%PGROOT%\share\extension\vector.control" goto :fail

echo.
echo SUCCESS: pgvector is installed.
pause
exit /b 0

:fail
echo.
echo FAILED: copy the messages above and share them.
pause
exit /b 1

:find_vs
set "VSDIR="
if not exist "%VSWHERE%" exit /b
for /f "usebackq delims=" %%i in (`"%VSWHERE%" -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath`) do set "VSDIR=%%i"
exit /b
