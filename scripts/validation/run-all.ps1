[CmdletBinding()]
param(
    [switch]$RebuildTestImage
)

$ErrorActionPreference = 'Stop'

# ============================================================
# ONE-COMMAND LOCAL MLOPS VALIDATION
#
# Dependencies:
#   - Windows PowerShell 5.1+ or PowerShell 7
#   - Git
#   - Docker Desktop with Linux containers
#
# Network:
#   - Docker build may access package registries.
#   - Test execution container has --network none.
#   - All S3 operations use local s3_local_mirror.
#
# Tests execute in a disposable isolated workspace.
# The developer's models, registry and working tree stay intact.
# ============================================================

$StartedAt = Get-Date
$git = (Get-Command git -ErrorAction Stop).Source
$docker = (Get-Command docker -ErrorAction Stop).Source

$rootResult = & $git rev-parse --show-toplevel
if ($LASTEXITCODE -ne 0) {
    throw 'Git repository not found.'
}

$root = [System.IO.Path]::GetFullPath($rootResult.Trim())
Set-Location -LiteralPath $root

$stamp = Get-Date -Format 'yyyyMMdd-HHmmss-fff'
$resultDir = Join-Path $root "artifacts\test-results\$stamp"
$workspace = Join-Path $env:TEMP "mlops-validation-workspace-$stamp"
$helperDir = Join-Path $env:TEMP "mlops-validation-helpers-$stamp"

$image = 'credit-scoring-test:local-validation'
$containerName = "mlops-validation-$stamp"

$containerCreated = $false
$artifactsCopied = $false
$success = $false

$stages = [System.Collections.Generic.List[object]]::new()

New-Item -ItemType Directory -Path $resultDir -Force | Out-Null
New-Item -ItemType Directory -Path $helperDir -Force | Out-Null

function Copy-RepositoryDirectoryPortable {
    param(
        [Parameter(Mandatory = $true)][string]$SourceRoot,
        [Parameter(Mandatory = $true)][string]$SourceDirectory,
        [Parameter(Mandatory = $true)][string]$DestinationRoot,
        [Parameter(Mandatory = $true)][string[]]$ExcludedDirectories,
        [Parameter(Mandatory = $true)][System.StringComparison]$PathComparison
    )

    foreach ($entry in [System.IO.Directory]::EnumerateFileSystemEntries($SourceDirectory)) {
        $entryPath = [System.IO.Path]::GetFullPath($entry)
        $relativePath = [System.IO.Path]::GetRelativePath($SourceRoot, $entryPath).Replace('\\', '/')
        $attributes = [System.IO.File]::GetAttributes($entryPath)

        # Do not follow symlinks/reparse points while preparing the disposable copy.
        if (($attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
            continue
        }

        if (($attributes -band [System.IO.FileAttributes]::Directory) -ne 0) {
            $excluded = $false
            foreach ($excludedDirectory in $ExcludedDirectories) {
                if ($relativePath.Equals($excludedDirectory, $PathComparison) -or
                    $relativePath.StartsWith("$excludedDirectory/", $PathComparison)) {
                    $excluded = $true
                    break
                }
            }
            if ($excluded) { continue }

            $destinationDirectory = Join-Path $DestinationRoot $relativePath.Replace('/', [System.IO.Path]::DirectorySeparatorChar)
            New-Item -ItemType Directory -Path $destinationDirectory -Force | Out-Null
            Copy-RepositoryDirectoryPortable -SourceRoot $SourceRoot `
                -SourceDirectory $entryPath -DestinationRoot $DestinationRoot `
                -ExcludedDirectories $ExcludedDirectories -PathComparison $PathComparison
            [System.IO.Directory]::SetLastWriteTimeUtc(
                $destinationDirectory,
                [System.IO.Directory]::GetLastWriteTimeUtc($entryPath)
            )
            continue
        }

        $fileName = [System.IO.Path]::GetFileName($entryPath)
        if ($fileName -eq '.env' -or $fileName.StartsWith('.env.') -or
            $fileName -eq 'config.local' -or $fileName -like '*.pyc') {
            continue
        }

        $destinationFile = Join-Path $DestinationRoot $relativePath.Replace('/', [System.IO.Path]::DirectorySeparatorChar)
        $destinationParent = [System.IO.Path]::GetDirectoryName($destinationFile)
        New-Item -ItemType Directory -Path $destinationParent -Force | Out-Null
        [System.IO.File]::Copy($entryPath, $destinationFile, $true)
        [System.IO.File]::SetLastWriteTimeUtc(
            $destinationFile,
            [System.IO.File]::GetLastWriteTimeUtc($entryPath)
        )
    }
}

function Add-StageResult {
    param(
        [string]$Name,
        [string]$Status,
        [int]$ExitCode
    )

    $script:stages.Add([PSCustomObject]@{
        name = $Name
        status = $Status
        exit_code = $ExitCode
    })
}

function Invoke-ContainerGate {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Name,

        [Parameter(Mandatory = $true)]
        [string]$Command
    )

    Write-Host "`n============================================================" -ForegroundColor Cyan
    Write-Host "GATE: $Name" -ForegroundColor Cyan
    Write-Host "============================================================" -ForegroundColor Cyan

    $output = & $script:docker exec `
        --workdir /workspace `
        $script:containerName `
        /bin/sh -lc $Command 2>&1

    $exitCode = $LASTEXITCODE

    $logPath = Join-Path $script:resultDir "$Name.log"
    $lines = @($output | ForEach-Object { [string]$_ })

    [System.IO.File]::WriteAllLines(
        $logPath,
        $lines,
        [System.Text.UTF8Encoding]::new($false)
    )

    foreach ($line in $lines) {
        Write-Host $line
    }

    if ($exitCode -ne 0) {
        Add-StageResult $Name 'FAIL' $exitCode
        throw "Gate '$Name' failed with exit code $exitCode. Log: $logPath"
    }

    Add-StageResult $Name 'PASS' 0
    Write-Host "[PASS] $Name" -ForegroundColor Green
}

function Copy-ContainerArtifacts {
    if (-not $script:containerCreated -or $script:artifactsCopied) {
        return
    }

    Write-Host "`n=== EXPORT CONTAINER RESULTS ===" -ForegroundColor Cyan

    # The test image is built from the repository root and may therefore
    # contain historical artifacts/test-results directories. Export only the
    # three reports generated by this run, not stale files baked into the image.
    $requiredArtifacts = @(
        'junit.xml',
        'stage6-drift-report.html',
        'stage6-drift-metrics.json'
    )
    foreach ($artifact in $requiredArtifacts) {
        $source = "$($script:containerName):/workspace/artifacts/test-results/$artifact"
        $destination = Join-Path $script:resultDir $artifact
        & $script:docker cp $source $destination
        if ($LASTEXITCODE -ne 0) {
            Write-Host "[WARN] Could not copy container artifact: $artifact" -ForegroundColor Yellow
            return
        }
    }

    $script:artifactsCopied = $true
    Write-Host '[PASS] Current-run JUnit and drift artifacts copied.' -ForegroundColor Green
}

try {
    # --------------------------------------------------------
    # 0. PREFLIGHT
    # --------------------------------------------------------

    Write-Host "`n=== 0. PREFLIGHT ===" -ForegroundColor Cyan
    Write-Host "Repository: $root"
    Write-Host "Results: $resultDir"

    if (-not (Test-Path 'deployment/docker/Dockerfile.test')) {
        throw 'Dockerfile.test is missing.'
    }

    if (-not (Test-Path 'tests')) {
        throw 'tests directory is missing.'
    }

    & $docker info --format '{{.ServerVersion}}'
    if ($LASTEXITCODE -ne 0) {
        throw 'Docker Engine is unavailable.'
    }

    Write-Host '[PASS] Docker Engine available.' -ForegroundColor Green

    # --------------------------------------------------------
    # 1. BUILD OR REUSE TEST RUNNER
    # --------------------------------------------------------

    Write-Host "`n=== 1. TEST RUNNER IMAGE ===" -ForegroundColor Cyan

    & $docker image inspect $image *> $null
    $imageExists = ($LASTEXITCODE -eq 0)

    if (-not $imageExists -or $RebuildTestImage) {
        & $docker build `
            -f deployment/docker/Dockerfile.test `
            -t $image `
            .

        if ($LASTEXITCODE -ne 0) {
            throw 'Test runner image build failed.'
        }
    }

    Write-Host "[PASS] Test runner image: $image" -ForegroundColor Green

    # --------------------------------------------------------
    # 2. PREPARE DISPOSABLE WORKSPACE
    # --------------------------------------------------------

    Write-Host "`n=== 2. ISOLATED WORKSPACE ===" -ForegroundColor Cyan

    $excludeDirs = @(
        (Join-Path $root '.git'),
        (Join-Path $root '.mlops-fix-backup'),
        (Join-Path $root '.venv'),
        (Join-Path $root 'venv'),
        (Join-Path $root 'node_modules'),
        (Join-Path $root '.terraform'),
        (Join-Path $root '.pytest_cache'),
        (Join-Path $root 's3_local_mirror'),
        (Join-Path $root 'mlruns'),
        (Join-Path $root '.dvc\cache'),
        (Join-Path $root 'patch'),
        (Join-Path $root 'models\releases'),
        (Join-Path $root 'data\simulation'),
        (Join-Path $root 'artifacts\test-results')
    )

    $robocopy = Get-Command robocopy -ErrorAction SilentlyContinue
    if ($robocopy) {
        $copyArgs = @(
            $root,
            $workspace,
            '/E',
            '/COPY:DAT',
            '/DCOPY:DAT',
            '/R:1',
            '/W:1',
            '/NP',
            '/NFL',
            '/NDL',
            '/NJH',
            '/NJS',
            '/XD'
        ) + $excludeDirs + @(
            '/XF',
            '.env',
            '.env.*',
            'config.local',
            '*.pyc'
        )

        & $robocopy.Source @copyArgs
        $copyExit = $LASTEXITCODE
        if ($copyExit -ge 8) {
            throw "Robocopy failed: exit code $copyExit."
        }
    } else {
        Write-Host '[INFO] Robocopy is unavailable; using the PowerShell portable tree-copy implementation.' -ForegroundColor Gray
        $excludedRelativeDirectories = @(
            '.git', '.mlops-fix-backup', '.venv', 'venv', 'node_modules',
            '.terraform', '.pytest_cache', 's3_local_mirror', 'mlruns',
            '.dvc/cache', 'patch', 'models/releases', 'data/simulation',
            'artifacts/test-results'
        )
        $pathComparison = if ($env:OS -eq 'Windows_NT') {
            [System.StringComparison]::OrdinalIgnoreCase
        } else {
            [System.StringComparison]::Ordinal
        }
        New-Item -ItemType Directory -Path $workspace -Force | Out-Null
        Copy-RepositoryDirectoryPortable -SourceRoot $root -SourceDirectory $root `
            -DestinationRoot $workspace -ExcludedDirectories $excludedRelativeDirectories `
            -PathComparison $pathComparison
    }

    foreach ($required in @(
        'tests\test_closed_loop_e2e.py',
        'monitoring\airflow_drift.py',
        'scripts\data\generate_drift_scenario.py',
        'models\model_quantized.onnx',
        'models\scaler.pkl',
        'models\metrics.json',
        'data\processed\current.csv',
        'data\processed\reference.csv'
    )) {
        if (-not (Test-Path (Join-Path $workspace $required) -PathType Leaf)) {
            throw "Required validation input missing: $required"
        }
    }

    Write-Host '[PASS] Disposable project copy created.' -ForegroundColor Green

    # --------------------------------------------------------
    # 3. CREATE CONTAINER — NETWORK DISABLED
    # --------------------------------------------------------

    Write-Host "`n=== 3. DISPOSABLE TEST CONTAINER ===" -ForegroundColor Cyan

    $createArgs = @(
        'create',
        '--name', $containerName,
        '--network', 'none',
        '--user', '0:0',
        '--env', 'MLOPS_ENVIRONMENT=local',
        '--env', 'S3_STORAGE_MODE=local',
        '--env', 'S3_BUCKET=credit-scoring-validation',
        '--env', 'AWS_DEFAULT_REGION=us-east-1',
        '--env', 'AWS_EC2_METADATA_DISABLED=true',
        '--env', 'S3_ACCESS_KEY=',
        '--env', 'S3_SECRET_KEY=',
        '--env', 'AWS_ACCESS_KEY_ID=',
        '--env', 'AWS_SECRET_ACCESS_KEY=',
        '--entrypoint', '/bin/sh',
        $image,
        '-c',
        'while :; do sleep 3600; done'
    )

    & $docker @createArgs
    if ($LASTEXITCODE -ne 0) {
        throw 'Could not create disposable Docker container.'
    }

    $containerCreated = $true

    & $docker start $containerName
    if ($LASTEXITCODE -ne 0) {
        throw 'Could not start disposable Docker container.'
    }

    & $docker exec $containerName /bin/sh -lc 'mkdir -p /workspace/artifacts/test-results && test -w /workspace'
    if ($LASTEXITCODE -ne 0) {
        throw 'Container workspace is not writable.'
    }

    $containerTarget = "${containerName}:/workspace"
    $workspaceContents = Join-Path $workspace '.'
    & $docker cp $workspaceContents $containerTarget

    if ($LASTEXITCODE -ne 0) {
        throw 'Could not copy project into disposable container.'
    }

    Write-Host '[PASS] Writable isolated workspace mounted in container filesystem.' -ForegroundColor Green
    Write-Host '[PASS] Docker network disabled.' -ForegroundColor Green
    Write-Host '[PASS] External S3 credentials unset.' -ForegroundColor Green

    # --------------------------------------------------------
    # 4. PYTHON HELPERS
    # --------------------------------------------------------

    $yamlScript = @"
import pathlib
import yaml

root = pathlib.Path("/workspace")
excluded = {
    ".git", ".venv", "venv", "__pycache__", "site-packages",
    "node_modules", ".terraform", ".pytest_cache",
    ".mlops-fix-backup", "patch", "artifacts"
}

files = [
    p for p in root.rglob("*")
    if p.is_file()
    and p.suffix.lower() in {".yaml", ".yml"}
    and not any(part in excluded for part in p.parts)
]

documents = 0

for path in files:
    with path.open("r", encoding="utf-8-sig") as handle:
        documents += len(list(yaml.safe_load_all(handle)))

print(f"YAML files parsed: {len(files)}")
print(f"YAML documents parsed: {documents}")

if not files:
    raise SystemExit("No YAML files found.")

print("PASS: YAML syntax.")
"@

    $integrityScript = @"
import hashlib
import pathlib

root = pathlib.Path("/workspace")
path = root / "models/model_quantized.onnx"

expected = "69e39292815ef4caeb45e8dc895ec20ab13b034149f8f3c5b999542447a23176"
actual = hashlib.sha256(path.read_bytes()).hexdigest()

print("Champion ONNX SHA256:", actual)

if actual != expected:
    raise SystemExit("Champion ONNX SHA256 mismatch.")

for relative in [
    "models/model.onnx",
    "models/scaler.pkl",
    "models/metrics.json",
    "models/benchmark_report.json",
]:
    if not (root / relative).is_file():
        raise SystemExit(f"Required model artifact missing: {relative}")

print("PASS: Champion ONNX and required model assets.")
"@

    $driftScript = @"
import json
import shutil
from pathlib import Path

from scripts.data.generate_drift_scenario import generate_scenario
from monitoring.airflow_drift import run_drift_check

scenario_path = "data/simulation/reproducibility_covariate_drift.csv"

generate_scenario(
    "covariate_drift",
    output_path=scenario_path,
    seed=42,
)

triggered = run_drift_check(
    current_path=scenario_path,
    reference_path="data/processed/reference.csv",
    threshold=0.35,
    min_window_size=100,
    min_labeled_samples=50,
    cooldown_hours=0,
    inject_drift=False,
)

summary = json.loads(
    Path("monitoring/reports/drift_metrics.json").read_text(encoding="utf-8")
)

print(json.dumps(summary, indent=2, ensure_ascii=False))

assert summary["data_drift"]["dataset_drift_detected"] is True
assert summary["data_drift"]["drifted_features_share"] >= 0.35
assert summary["retraining_required"] is True
assert triggered is True

output = Path("artifacts/test-results")
output.mkdir(parents=True, exist_ok=True)

shutil.copy2(
    "monitoring/reports/drift_report.html",
    output / "stage6-drift-report.html"
)
shutil.copy2(
    "monitoring/reports/drift_metrics.json",
    output / "stage6-drift-metrics.json"
)

print("PASS: Drift detection and retraining trigger.")
"@

    $helperFiles = @{
        'validate_yaml.py' = $yamlScript
        'validate_model.py' = $integrityScript
        'run_drift.py' = $driftScript
    }

    foreach ($entry in $helperFiles.GetEnumerator()) {
        $path = Join-Path $helperDir $entry.Key

        [System.IO.File]::WriteAllText(
            $path,
            $entry.Value,
            [System.Text.UTF8Encoding]::new($false)
        )

        & $docker cp $path "${containerName}:/tmp/$($entry.Key)"

        if ($LASTEXITCODE -ne 0) {
            throw "Could not copy helper file: $($entry.Key)"
        }
    }

    # --------------------------------------------------------
    # 5. EXECUTE EXISTING VALIDATIONS
    # --------------------------------------------------------

    Invoke-ContainerGate '01-dependency-check' 'python -m pip check'

    Invoke-ContainerGate '02-flake8' 'flake8 api scripts tests monitoring --max-line-length=120 --ignore=E501,W503'

    Invoke-ContainerGate '03-yaml-validation' 'python /tmp/validate_yaml.py'

    Invoke-ContainerGate '04-model-integrity' 'python /tmp/validate_model.py'

    Invoke-ContainerGate '05-drift-detection' 'python /tmp/run_drift.py'

    Invoke-ContainerGate '06-full-pytest' 'python -m pytest tests/ -v --junitxml=artifacts/test-results/junit.xml'

    # --------------------------------------------------------
    # 6. EXPORT RESULTS
    # --------------------------------------------------------

    Copy-ContainerArtifacts

    $junitPath = Join-Path $resultDir 'junit.xml'

    if (-not (Test-Path -LiteralPath $junitPath -PathType Leaf)) {
        throw 'JUnit XML report was not generated.'
    }

    [xml]$junit = [System.IO.File]::ReadAllText($junitPath)

    $suites = @($junit.SelectNodes('//testsuite'))

    if ($suites.Count -eq 0) {
        throw 'JUnit XML does not contain testsuite elements.'
    }

    $testCount = 0
    $failureCount = 0
    $errorCount = 0
    $skippedCount = 0

    foreach ($suite in $suites) {
        $testCount += [int]$suite.GetAttribute('tests')
        $failureCount += [int]$suite.GetAttribute('failures')
        $errorCount += [int]$suite.GetAttribute('errors')
        $skippedCount += [int]$suite.GetAttribute('skipped')
    }

    $e2eCases = @(
        $junit.SelectNodes(
            "//testcase[contains(@classname,'test_closed_loop_e2e') or contains(@name,'test_end_to_end_closed_loop')]"
        )
    )

    if ($e2eCases.Count -ne 1) {
        throw "Expected one Closed-Loop E2E testcase, found $($e2eCases.Count)."
    }

    if ($null -ne $e2eCases[0].SelectSingleNode('failure') -or
        $null -ne $e2eCases[0].SelectSingleNode('error')) {
        throw 'Closed-Loop E2E testcase has a failure or error in JUnit.'
    }

    if ($failureCount -gt 0 -or $errorCount -gt 0) {
        throw "Pytest failures=$failureCount, errors=$errorCount."
    }

    Write-Host "`n=== 7. JUNIT TEST SUMMARY ===" -ForegroundColor Cyan
    Write-Host "Total tests: $testCount"
    Write-Host "Failures: $failureCount"
    Write-Host "Errors: $errorCount"
    Write-Host "Skipped: $skippedCount"
    Write-Host '[PASS] Closed-Loop E2E is present and passed.' -ForegroundColor Green

    # --------------------------------------------------------
    # 8. MACHINE-READABLE SUMMARY
    # --------------------------------------------------------

    $summary = [ordered]@{
        project = 'mlops-credit-scoring'
        execution_mode = 'isolated-local-docker'
        external_s3 = $false
        docker_network = 'none'
        started_at = $StartedAt.ToString('o')
        finished_at = (Get-Date).ToString('o')
        status = 'PASS'
        python_tests = [ordered]@{
            total = $testCount
            failures = $failureCount
            errors = $errorCount
            skipped = $skippedCount
        }
        closed_loop_e2e = 'PASS'
        gates = @($stages)
        reports = @(
            'junit.xml',
            'stage6-drift-report.html',
            'stage6-drift-metrics.json'
        )
    }

    $summary |
        ConvertTo-Json -Depth 10 |
        Set-Content -LiteralPath (Join-Path $resultDir 'run-summary.json') -Encoding UTF8

    $success = $true

    Write-Host "`n============================================================" -ForegroundColor Green
    Write-Host "LOCAL REPRODUCIBILITY — PASS" -ForegroundColor Green
    Write-Host "============================================================" -ForegroundColor Green
    Write-Host "Tests: $testCount"
    Write-Host "Closed-Loop E2E: PASS"
    Write-Host "Artifacts: $resultDir"
}
catch {
    Write-Host "`n[FAIL] $($_.Exception.Message)" -ForegroundColor Red

    $failedSummary = [ordered]@{
        project = 'mlops-credit-scoring'
        started_at = $StartedAt.ToString('o')
        finished_at = (Get-Date).ToString('o')
        status = 'FAIL'
        gates = @($stages)
        error = $_.Exception.Message
        result_directory = $resultDir
    }

    $failedSummary |
        ConvertTo-Json -Depth 10 |
        Set-Content -LiteralPath (Join-Path $resultDir 'run-summary.json') -Encoding UTF8

    throw
}
finally {
    if ($containerCreated) {
        if (-not $artifactsCopied) {
            Copy-ContainerArtifacts
        }

        & $docker rm -f $containerName *> $null

        if ($LASTEXITCODE -eq 0) {
            Write-Host '[INFO] Disposable container removed.' -ForegroundColor Gray
        }
    }

    if (Test-Path -LiteralPath $workspace) {
        Remove-Item -LiteralPath $workspace -Recurse -Force -ErrorAction SilentlyContinue
    }

    if (Test-Path -LiteralPath $helperDir) {
        Remove-Item -LiteralPath $helperDir -Recurse -Force -ErrorAction SilentlyContinue
    }

    if (-not $success) {
        Write-Host "Partial logs and reports: $resultDir" -ForegroundColor Yellow
    }
}