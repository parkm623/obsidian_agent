@echo off
setlocal EnableExtensions DisableDelayedExpansion
rem Standalone launcher for the original personal build. Never fetch an installer.
set "OA_CHECK=0"
if /i "%~1"=="--verify" set "OA_CHECK=1"
set "OA_SETUP_SHA=d41d8c32c1642dbf2400955977c7e56724daf32e5dbf1d4d5bdfd7c86b1a6bbc"
set "OA_FILE=%~dp0ObsidianAgent-Setup-17.exe"
if not exist "%OA_FILE%" set "OA_FILE=%USERPROFILE%\Downloads\ObsidianAgent-Setup-17.exe"
if not exist "%OA_FILE%" set "OA_FILE=%LOCALAPPDATA%\ObsidianAgent\Installers\ObsidianAgent-Setup-17.exe"
if not exist "%OA_FILE%" goto source
:binary
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -NonInteractive -Command ^
 "$ErrorActionPreference='Stop'; $f=[IO.File]::OpenRead($env:OA_FILE); $sha=[Security.Cryptography.SHA256]::Create(); try { if ([BitConverter]::ToString($sha.ComputeHash($f)).Replace('-','') -ne $env:OA_SETUP_SHA) { Write-Host 'SHA256 mismatch. Personal setup was not started.'; exit 2 }; Write-Host 'Personal setup SHA256 OK'; if ($env:OA_CHECK -eq '1') { exit 0 }; & $env:OA_FILE; exit $LASTEXITCODE } finally { $sha.Dispose(); $f.Dispose() }"
goto done

:source
rem A full source checkout can also build and run locally with a private desktop registration.
set "OA_SRC=%~dp0scripts\install_personal.py"
if not exist "%OA_SRC%" goto missing
if "%OA_CHECK%"=="1" if not exist "%LOCALAPPDATA%\ObsidianAgent\DriveSync\oauth-personal-client.json" goto missing
pushd "%SystemRoot%\System32" || exit /b 1
call :python
if not errorlevel 1 goto install
if "%OA_CHECK%"=="1" goto noPython
echo Python 3.11 or later is needed to install from source.
if not exist "%LOCALAPPDATA%\Microsoft\WindowsApps\winget.exe" goto noPython
"%LOCALAPPDATA%\Microsoft\WindowsApps\winget.exe" install --id Python.Python.3.13 --exact --source winget --scope user --silent --disable-interactivity
call :python
if errorlevel 1 goto noPython
:install
%OA_PY% -I -B -X utf8 "%OA_SRC%"
set "OA_CODE=%ERRORLEVEL%"
popd
goto result

:python
set "OA_PY=py -3"
%OA_PY% -I -c "import tkinter,sys;sys.exit(sys.version_info < (3,11))" >nul 2>&1
if not errorlevel 1 exit /b 0
set OA_PY="%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
if not exist "%LOCALAPPDATA%\Programs\Python\Python313\python.exe" set "OA_PY=python"
%OA_PY% -I -c "import tkinter,sys;sys.exit(sys.version_info < (3,11))" >nul 2>&1
exit /b %ERRORLEVEL%

:noPython
popd
echo Install Python 3.11 or later with Tk, then retry.
goto missing
:missing
echo Copy your private ObsidianAgent-Setup-17.exe next to this CMD or use the full repository with your personal OAuth JSON.
set "OA_CODE=1"
goto result
:done
set "OA_CODE=%ERRORLEVEL%"
:result
if not "%OA_CODE%"=="0" if "%OA_CHECK%"=="0" pause
exit /b %OA_CODE%
