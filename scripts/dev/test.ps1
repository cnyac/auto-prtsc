[CmdletBinding()]
param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$PytestArgs
)

$repoRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$venvPython = Join-Path $repoRoot ".venv\Scripts\python.exe"

if (-not (Test-Path -LiteralPath $venvPython)) {
    if ($env:CI -eq "true") {
        # GitHub Actions 由 setup-python + pip install 装好依赖，不建 .venv
        $venvPython = (Get-Command python -ErrorAction Stop).Source
    }
    else {
        Write-Error "Development environment is missing. Run scripts\dev\bootstrap.ps1 first."
        exit 2
    }
}

$env:PYTHONDONTWRITEBYTECODE = "1"
Push-Location $repoRoot
try {
    & $venvPython -m ruff check . --exclude .venv
    if ($LASTEXITCODE -ne 0) {
        exit $LASTEXITCODE
    }
    & $venvPython scripts\dev\check_repo_hygiene.py
    if ($LASTEXITCODE -ne 0) {
        exit $LASTEXITCODE
    }
    & $venvPython -m pytest @PytestArgs
    exit $LASTEXITCODE
}
finally {
    Pop-Location
}
