[CmdletBinding()]
param(
    [string]$Python = "python",
    [switch]$SkipInstall,
    [switch]$FullRuntime
)

$ErrorActionPreference = "Stop"
$repoRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$venvDir = Join-Path $repoRoot ".venv"
$venvPython = Join-Path $venvDir "Scripts\python.exe"
$pipCache = Join-Path $venvDir "pip-cache"
$env:PIP_CACHE_DIR = $pipCache

Write-Host "[probe] shell=$($PSVersionTable.PSVersion)"
Write-Host "[probe] repo=$repoRoot"
Write-Host "[probe] F-drive-online=$(Test-Path -LiteralPath 'F:\')"

$pythonCommand = Get-Command $Python -ErrorAction Stop
Write-Host "[probe] python=$($pythonCommand.Source)"
& $Python --version
if ($LASTEXITCODE -ne 0) {
    throw "Python probe failed."
}

if (-not (Test-Path -LiteralPath $venvPython)) {
    Write-Host "[setup] creating $venvDir"
    & $Python -m venv $venvDir
    if ($LASTEXITCODE -ne 0) {
        throw "Virtual environment creation failed."
    }
}

if (-not $SkipInstall) {
    Write-Host "[setup] installing development dependencies"
    $runtimeRequirements = if ($FullRuntime) {
        Join-Path $repoRoot "scripts\dev\requirements\full.txt"
    }
    else {
        Join-Path $repoRoot "scripts\dev\requirements\client.txt"
    }
    Write-Host "[setup] runtime requirements=$runtimeRequirements"
    New-Item -ItemType Directory -Force -Path $pipCache | Out-Null
    & $venvPython -m pip install --upgrade pip
    if ($LASTEXITCODE -ne 0) {
        throw "pip upgrade failed."
    }
    & $venvPython -m pip install -r $runtimeRequirements -r (Join-Path $repoRoot "scripts\dev\requirements\dev.txt")
    if ($LASTEXITCODE -ne 0) {
        throw "Dependency installation failed."
    }
}

Write-Host "[verify] environment"
& $venvPython -c "import duckdb, exchange_calendars, longbridge, pandas, pytest; print('python-ready'); print('exchange-calendars=' + exchange_calendars.__version__); print('pytest=' + pytest.__version__)"
if ($LASTEXITCODE -ne 0) {
    throw "Environment verification failed."
}

Write-Host "[done] $venvPython"
