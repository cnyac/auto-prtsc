[CmdletBinding()]
param(
    [switch]$Apply,
    [switch]$IncludeBuilds,
    [switch]$IncludeLogs
)

$ErrorActionPreference = "Stop"
$repoRoot = [IO.Path]::GetFullPath((Split-Path -Parent (Split-Path -Parent $PSScriptRoot))).TrimEnd('\')
$targets = New-Object System.Collections.Generic.List[string]

Get-ChildItem -LiteralPath $repoRoot -Directory -Recurse -Force -ErrorAction SilentlyContinue |
    Where-Object {
        $_.FullName -notmatch '[\\/](\.git|\.venv|node_modules)([\\/]|$)' -and
        $_.FullName -notmatch '[\\/]\.claude[\\/]worktrees([\\/]|$)'
    } |
    Where-Object { $_.Name -in @('__pycache__', '.pytest_cache', '.ruff_cache') } |
    ForEach-Object { $targets.Add($_.FullName) }

if ($IncludeBuilds) {
    $targets.Add((Join-Path $repoRoot 'dist'))
}

if ($IncludeLogs) {
    Get-ChildItem -LiteralPath $repoRoot -File -Recurse -Filter '*.log' -Force -ErrorAction SilentlyContinue |
        Where-Object {
            $_.FullName -notmatch '[\\/](\.git|\.venv|node_modules)([\\/]|$)' -and
            $_.FullName -notmatch '[\\/]\.claude[\\/]worktrees([\\/]|$)'
        } |
        ForEach-Object { $targets.Add($_.FullName) }
}

$uniqueTargets = $targets | Sort-Object -Unique
if (-not $uniqueTargets) {
    Write-Host '[clean] no matching generated files'
    exit 0
}

foreach ($target in $uniqueTargets) {
    if (-not (Test-Path -LiteralPath $target)) {
        continue
    }
    $resolved = [IO.Path]::GetFullPath($target)
    if (-not $resolved.StartsWith($repoRoot + '\', [StringComparison]::OrdinalIgnoreCase)) {
        throw "Refusing target outside repository: $resolved"
    }
    if ($resolved -in @(
        (Join-Path $repoRoot 'quant_data'),
        (Join-Path $repoRoot 'tdx_db'),
        (Join-Path $repoRoot '.update_state')
    )) {
        throw "Refusing protected runtime data: $resolved"
    }

    if ($Apply) {
        Remove-Item -LiteralPath $resolved -Recurse -Force
        Write-Host "[removed] $resolved"
    }
    else {
        Write-Host "[preview] $resolved"
    }
}

if (-not $Apply) {
    Write-Host '[clean] preview only; pass -Apply to remove the listed targets'
}
