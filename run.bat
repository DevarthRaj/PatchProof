@echo off
setlocal
cd /d "%~dp0"

set "PATCHPROOF_BASH=%ProgramFiles%\Git\bin\bash.exe"
if not exist "%PATCHPROOF_BASH%" set "PATCHPROOF_BASH=%LocalAppData%\Programs\Git\bin\bash.exe"
if not exist "%PATCHPROOF_BASH%" (
    echo Git for Windows is required to run PatchProof.
    pause
    exit /b 1
)

set "REPLAY=1"
if /i "%~1"=="live" set "REPLAY=0"
if not "%~1"=="" if /i not "%~1"=="live" (
    echo Usage: run.bat [live]
    exit /b 2
)

"%PATCHPROOF_BASH%" ./run_local.sh
set "PATCHPROOF_EXIT=%ERRORLEVEL%"
if not "%PATCHPROOF_EXIT%"=="0" pause
exit /b %PATCHPROOF_EXIT%
