[CmdletBinding()]
param(
    [string]$ProjectRoot = (Get-Location).Path,
    [string]$DockerImage = 'credit-scoring-test:local-pr-ci'
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

function Invoke-Git {
    param([string[]]$Arguments, [string]$Label)
    & git -C $script:RepoRoot @Arguments
    $code = $LASTEXITCODE
    if ($code -ne 0) { throw "$Label failed with exit code $code." }
}

function Invoke-Docker {
    param([string[]]$Arguments, [string]$Label)
    Write-Host ">>> $Label" -ForegroundColor Cyan
    & docker @Arguments
    $code = $LASTEXITCODE
    if ($code -ne 0) { throw "$Label failed with exit code $code." }
}

try {
    if (-not (Test-Path -LiteralPath $ProjectRoot -PathType Container)) {
        throw "Project directory not found: $ProjectRoot"
    }
    $resolved = (Resolve-Path -LiteralPath $ProjectRoot).Path
    $rootOutput = (& git -C $resolved rev-parse --show-toplevel 2>$null | Out-String).Trim()
    if ($LASTEXITCODE -ne 0 -or -not $rootOutput) {
        throw "Not a Git repository: $resolved"
    }
    $script:RepoRoot = [IO.Path]::GetFullPath($rootOutput)
    $origin = (& git -C $script:RepoRoot remote get-url origin | Out-String).Trim()
    if ($LASTEXITCODE -ne 0 -or $origin -ne 'https://github.com/DevSpecOps/mlops-credit-scoring.git') {
        throw "Unexpected Git origin: $origin"
    }

    # Git calls this hook only when a commit is attempted. Still guard the
    # empty-index case to avoid doing unnecessary work.
    & git -C $script:RepoRoot diff --cached --quiet
    $diffCode = $LASTEXITCODE
    if ($diffCode -eq 0) {
        Write-Host '[SKIP] No staged changes.' -ForegroundColor Yellow
        exit 0
    }
    if ($diffCode -ne 1) { throw "Unable to inspect staged changes (exit $diffCode)." }

    $docker = Get-Command docker -ErrorAction Stop
    & $docker.Source info --format '{{.ServerVersion}}' | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Docker Engine is unavailable; commit blocked.' }

    # Lint exactly the staged Git tree, not arbitrary unstaged working-copy
    # content. This makes the pre-commit result match the commit payload.
    $treeSha = (& git -C $script:RepoRoot write-tree | Out-String).Trim()
    if ($LASTEXITCODE -ne 0 -or $treeSha -notmatch '^[0-9a-f]{40}$') {
        throw 'Could not materialize the staged Git tree.'
    }

    $tempRoot = Join-Path ([IO.Path]::GetTempPath()) ("mlops-precommit-" + [guid]::NewGuid().ToString('N'))
    $archive = "$tempRoot.zip"
    New-Item -ItemType Directory -Path $tempRoot -Force | Out-Null

    try {
        Invoke-Git -Arguments @('archive', '--format=zip', "--output=$archive", $treeSha) -Label 'Export staged Git tree'
        Expand-Archive -LiteralPath $archive -DestinationPath $tempRoot -Force

        $imageExists = $true
        & $docker.Source image inspect $DockerImage *> $null
        if ($LASTEXITCODE -ne 0) { $imageExists = $false }

        $stagedNames = @(& git -C $script:RepoRoot diff --cached --name-only)
        if ($LASTEXITCODE -ne 0) { throw 'Could not read staged file list.' }
        $testInputsChanged = @(
            'deployment/docker/Dockerfile.test',
            'requirements-api.txt',
            'requirements-test.txt'
        ) | Where-Object { $stagedNames -contains $_ }

        if (-not $imageExists -or $testInputsChanged.Count -gt 0) {
            Invoke-Docker -Arguments @(
                'build', '--file', (Join-Path $script:RepoRoot 'deployment\docker\Dockerfile.test'),
                '--tag', $DockerImage, $tempRoot
            ) -Label 'Build Docker lint environment'
        }

        # Do not bind-mount the host temporary directory: with Docker Desktop
        # the Git/sandbox path may not exist on the daemon host. Stream only the
        # staged lint targets into an isolated container via `docker cp` instead.
        $containerName = "mlops-precommit-$([guid]::NewGuid().ToString('N'))"
        Invoke-Docker -Arguments @(
            'create', '--name', $containerName, '--network', 'none',
            '--entrypoint', '/bin/sh', $DockerImage,
            '-c', 'while true; do sleep 30; done'
        ) -Label 'Create isolated staged-tree lint container'

        try {
            Invoke-Docker -Arguments @('start', $containerName) -Label 'Start isolated lint container'
            Invoke-Docker -Arguments @(
                'exec', '--user', '0:0', $containerName,
                'sh', '-c', 'rm -rf /workspace/api /workspace/scripts /workspace/tests /workspace/monitoring && mkdir -p /workspace'
            ) -Label 'Prepare clean lint workspace'

            foreach ($directory in @('api', 'scripts', 'tests', 'monitoring')) {
                $source = Join-Path $tempRoot $directory
                if (-not (Test-Path -LiteralPath $source -PathType Container)) {
                    throw "Staged lint directory is missing: $directory"
                }
                Invoke-Docker -Arguments @('cp', $source, ("{0}:/workspace" -f $containerName)) `
                    -Label "Copy staged $directory snapshot"
            }

            foreach ($configName in @('.flake8', 'setup.cfg', 'tox.ini', 'pyproject.toml')) {
                $configPath = Join-Path $tempRoot $configName
                if (Test-Path -LiteralPath $configPath -PathType Leaf) {
                    Invoke-Docker -Arguments @('cp', $configPath, ("{0}:/workspace" -f $containerName)) `
                        -Label "Copy staged lint configuration $configName"
                }
            }

            Invoke-Docker -Arguments @(
                'exec', '--user', '10001:10001', $containerName,
                'flake8', 'api/', 'scripts/', 'tests/', 'monitoring/',
                '--max-line-length=120', '--ignore=E501,W503'
            ) -Label 'Flake8 / PEP 8 on staged commit snapshot'
        }
        finally {
            & $docker.Source rm --force $containerName *> $null
        }

        Write-Host '[PASS] Flake8 / PEP 8 passed. Commit may proceed.' -ForegroundColor Green
    }
    finally {
        if (Test-Path -LiteralPath $tempRoot -PathType Container) {
            Remove-Item -LiteralPath $tempRoot -Recurse -Force
        }
        if (Test-Path -LiteralPath $archive -PathType Leaf) {
            Remove-Item -LiteralPath $archive -Force
        }
    }
}
catch {
    Write-Host "[FAIL] Pre-commit style gate: $($_.Exception.Message)" -ForegroundColor Red
    Write-Host 'Commit blocked. Fix style errors and stage the corrected files.' -ForegroundColor Yellow
    exit 1
}
