$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $PSScriptRoot
$DownloadScript = Join-Path $PSScriptRoot "download_tools.py"

if (-not (Test-Path -LiteralPath $DownloadScript)) {
    Write-Error "Missing script: $DownloadScript"
    exit 1
}

$VenvPython = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
if (Test-Path -LiteralPath $VenvPython) {
    $PythonExe = $VenvPython
} else {
    $PythonCmd = Get-Command python -ErrorAction SilentlyContinue
    if (-not $PythonCmd) {
        Write-Error "Python executable not found. Please install Python 3.12+ or activate .venv."
        exit 1
    }
    $PythonExe = $PythonCmd.Source
}

& $PythonExe -X utf8 $DownloadScript --only adb --only ocr
exit $LASTEXITCODE
