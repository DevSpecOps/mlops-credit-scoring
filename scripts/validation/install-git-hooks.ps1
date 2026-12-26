[CmdletBinding()]
param(
    [string]$ProjectRoot = (Get-Location).Path
)

$ErrorActionPreference = 'Stop'

if (-not (Test-Path -LiteralPath $ProjectRoot -PathType Container)) {
    throw "Project directory not found: $ProjectRoot"
}
$resolved = (Resolve-Path -LiteralPath $ProjectRoot).Path
$repoOutput = (& git -C $resolved rev-parse --show-toplevel 2>$null | Out-String).Trim()
if ($LASTEXITCODE -ne 0 -or -not $repoOutput) {
    throw "Not a Git repository: $resolved"
}
$repo = [IO.Path]::GetFullPath($repoOutput)
$origin = (& git -C $repo remote get-url origin | Out-String).Trim()
if ($LASTEXITCODE -ne 0 -or $origin -ne 'https://github.com/DevSpecOps/mlops-credit-scoring.git') {
    throw "Unexpected Git origin: $origin"
}

$hook = Join-Path $repo '.githooks\pre-commit'
$runner = Join-Path $repo 'scripts\validation\run-precommit-flake8.ps1'
foreach ($file in @($hook, $runner)) {
    if (-not (Test-Path -LiteralPath $file -PathType Leaf)) {
        throw "Required hook file is missing: $file"
    }
}

$current = (& git -C $repo config --local --get core.hooksPath 2>$null | Out-String).Trim()
if ($LASTEXITCODE -eq 0 -and $current -and $current -ne '.githooks') {
    throw "A different local core.hooksPath is already configured ('$current'). It was not overwritten."
}

& git -C $repo config --local core.hooksPath .githooks
if ($LASTEXITCODE -ne 0) { throw 'Failed to configure core.hooksPath.' }

$actual = (& git -C $repo config --local --get core.hooksPath | Out-String).Trim()
if ($actual -ne '.githooks') { throw "Hook path verification failed: '$actual'." }

Write-Host '[PASS] Local Git hooks enabled: .githooks' -ForegroundColor Green
Write-Host '[PASS] Every commit now runs Docker-based Flake8 / PEP 8 on the staged snapshot.' -ForegroundColor Green
Write-Host "Repository: $repo"
Write-Host 'To disable deliberately: git config --local --unset core.hooksPath'
