@echo off
setlocal EnableExtensions DisableDelayedExpansion
cd /d "%~dp0" || goto failure
if not defined CADENCE_HOME set "CADENCE_HOME=%USERPROFILE%\.cadence"
set "UV_BIN=%CADENCE_HOME%\runtime\tools\uv.exe"
set "UV_PYTHON_INSTALL_DIR=%CADENCE_HOME%\runtime\python"
set "UV_CACHE_DIR=%CADENCE_HOME%\runtime\cache"
if "%~1"=="--ensure-uv" goto bootstrap

echo Opening Cadence. Keep this window open while you work.
py -3 -Es -c "import sys; sys.exit(sys.version_info < (3, 9))" >nul 2>&1
if not errorlevel 1 (
    py -3 -Es server.py --open
    goto finished
)
rem Ignore Store aliases that open the Microsoft Store instead of running Python.
for /f "delims=" %%P in ('where.exe python.exe 2^>nul ^| findstr.exe /i /v /l /c:WindowsApps') do (
    "%%P" -Es -c "import sys; sys.exit(sys.version_info < (3, 9))" >nul 2>&1
    if not errorlevel 1 (
        "%%P" -Es server.py --open
        goto finished
    )
)

:bootstrap
if exist "%UV_BIN%" goto ready
echo Downloading the Cadence setup tool (uv)...
powershell.exe -NoLogo -NoProfile -NonInteractive -Command ^
  "$ErrorActionPreference='Stop'; $ProgressPreference='SilentlyContinue';" ^
  "[Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12;" ^
  "$url='https://github.com/astral-sh/uv/releases/download/0.13.15/uv-x86_64-pc-windows-msvc.zip';" ^
  "$sha='acd56d3aa1f34368c52f7f5d3230abdf3e17f43247c396c0096821f5219b5c6c';" ^
  "$dir=[IO.Path]::GetDirectoryName($env:UV_BIN); [void][IO.Directory]::CreateDirectory($dir);" ^
  "$temp=Join-Path $dir ([IO.Path]::GetRandomFileName());" ^
  "try {" ^
  "  Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile $temp -TimeoutSec 300;" ^
  "  $hasher=[Security.Cryptography.SHA256]::Create(); $stream=[IO.File]::OpenRead($temp);" ^
  "  try { $actual=[BitConverter]::ToString($hasher.ComputeHash($stream)).Replace('-','') } finally { $stream.Dispose(); $hasher.Dispose() };" ^
  "  if ($actual -ne $sha) { throw 'Setup download could not be verified.' };" ^
  "  Add-Type -AssemblyName System.IO.Compression.FileSystem;" ^
  "  $zip=[IO.Compression.ZipFile]::OpenRead($temp);" ^
  "  try { [IO.Compression.ZipFileExtensions]::ExtractToFile($zip.GetEntry('uv.exe'),$temp+'.exe') } finally { $zip.Dispose() };" ^
  "  [IO.File]::Move($temp+'.exe',$env:UV_BIN)" ^
  "} finally { [IO.File]::Delete($temp); [IO.File]::Delete($temp+'.exe') }"
if errorlevel 1 goto failure

:ready
if "%~1"=="--ensure-uv" exit /b 0
echo Preparing Cadence's copy of Python...
"%UV_BIN%" run --quiet --no-project --no-config --managed-python --python 3.12 python -Es server.py --open

:finished
if not errorlevel 1 exit /b 0
:failure
if "%~1"=="--ensure-uv" exit /b 1
echo Cadence could not start. Check your connection and the message above.
pause
exit /b 1
