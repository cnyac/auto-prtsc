[CmdletBinding()]
param(
    [switch]$Apply,
    [switch]$IncludeBuilds,
    [switch]$IncludeLogs
)

$ErrorActionPreference = "Stop"
$repoRoot = [IO.Path]::GetFullPath((Split-Path -Parent (Split-Path -Parent $PSScriptRoot))).TrimEnd('\')
$targets = New-Object System.Collections.Generic.List[string]
# Use codepoints so PowerShell 5.1 can read this UTF-8 file without a BOM.
$reportName = [string][char]0x62A5 + [char]0x544A
$protectedPaths = @(
    'quant_data', 'tdx_db', '.update_state', 'semi_daily_data', 'etf_weight_reports',
    'data', 'reports', 'runtime\.update_state', 'runtime\semi_daily_data', 'runtime\etf_weight_reports',
    "a\$reportName", "us\$reportName", '.claude\worktrees'
) | ForEach-Object { Join-Path $repoRoot $_ }

function Test-ProtectedPath([string]$Path) {
    foreach ($protected in $protectedPaths) {
        if ($Path.Equals($protected, [StringComparison]::OrdinalIgnoreCase) -or
            $Path.StartsWith($protected + '\', [StringComparison]::OrdinalIgnoreCase)) {
            return $true
        }
    }
    return $false
}

function Find-GeneratedFiles([string]$Directory) {
    foreach ($item in Get-ChildItem -LiteralPath $Directory -Force -ErrorAction SilentlyContinue) {
        # Prune protected trees before enumeration and never follow junctions or symlinks.
        if ((Test-ProtectedPath $item.FullName) -or
            ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            continue
        }
        if ($item.PSIsContainer) {
            if ($item.Name -in @('.git', '.venv', 'node_modules')) { continue }
            if ($item.Name -in @('__pycache__', '.pytest_cache', '.ruff_cache')) {
                $targets.Add($item.FullName)
            }
            else {
                Find-GeneratedFiles $item.FullName
            }
        }
        elseif ($IncludeLogs -and $item.Extension -eq '.log') {
            $targets.Add($item.FullName)
        }
    }
}

Find-GeneratedFiles $repoRoot
if ($IncludeBuilds) { $targets.Add((Join-Path $repoRoot 'dist')) }

$uniqueTargets = $targets | Sort-Object -Unique
$cleanupFailures = New-Object System.Collections.Generic.List[string]
if (-not $uniqueTargets) {
    Write-Host '[clean] no matching generated files'
    exit 0
}

foreach ($target in $uniqueTargets) {
    if (-not (Test-Path -LiteralPath $target)) { continue }
    $resolved = [IO.Path]::GetFullPath($target)
    if (-not $resolved.StartsWith($repoRoot + '\', [StringComparison]::OrdinalIgnoreCase)) {
        throw "Refusing target outside repository: $resolved"
    }
    if (Test-ProtectedPath $resolved) {
        throw "Refusing protected runtime data: $resolved"
    }
    if ((Get-Item -LiteralPath $resolved -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw "Refusing linked target: $resolved"
    }
    if ($Apply) {
        try {
            Remove-Item -LiteralPath $resolved -Recurse -Force
            Write-Host "[removed] $resolved"
        }
        catch {
            $cleanupFailures.Add($resolved)
            Write-Warning "Could not remove cache/artifact: $resolved ($($_.Exception.Message))"
        }
    }
    else {
        Write-Host "[preview] $resolved"
    }
}

if (-not $Apply) {
    Write-Host '[clean] preview only; pass -Apply to remove the listed targets'
}
if ($cleanupFailures.Count -gt 0) {
    Write-Warning "Cleanup incomplete: $($cleanupFailures.Count) target(s) require attention."
    exit 1
}
