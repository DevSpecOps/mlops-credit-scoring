[CmdletBinding()]
param(
    [string]$ProjectRoot = 'D:\session\sem3\autoDelivery\exam\mlops-credit-scoring',
    [string]$DockerImage = 'credit-scoring-benchmark-gpu:local-validation',
    [string]$ExpectedBranch = 'main',
    [string]$ExpectedHead = ''
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

function Invoke-Native {
    param([string]$FilePath, [string[]]$Arguments, [string]$Label)
    Write-Host "`n>>> $Label" -ForegroundColor Cyan
    & $FilePath @Arguments
    $code = $LASTEXITCODE
    if ($code -ne 0) { throw "$Label failed with exit code $code." }
}

Write-Host "`n============================================================" -ForegroundColor Cyan
Write-Host 'REAL GPU BENCHMARK — DOCKER / CPU + CUDA COMPARISON' -ForegroundColor Cyan
Write-Host '============================================================' -ForegroundColor Cyan

if (-not (Test-Path -LiteralPath $ProjectRoot -PathType Container)) { throw "Project directory not found: $ProjectRoot" }
$resolved = (Resolve-Path -LiteralPath $ProjectRoot).Path
$rootOutput = & git -C $resolved rev-parse --show-toplevel 2>$null
if ($LASTEXITCODE -ne 0 -or -not $rootOutput) { throw "Not a Git repository: $resolved" }
$repo = [IO.Path]::GetFullPath(($rootOutput | Out-String).Trim())
$branch = (& git -C $repo branch --show-current | Out-String).Trim()
if ($LASTEXITCODE -ne 0) { throw 'Could not resolve current Git branch.' }
$origin = (& git -C $repo remote get-url origin | Out-String).Trim()
if ($LASTEXITCODE -ne 0) { throw 'Could not resolve Git origin.' }
$head = (& git -C $repo rev-parse HEAD | Out-String).Trim()
if ($LASTEXITCODE -ne 0) { throw 'Could not resolve Git HEAD.' }
if ($branch -ne $ExpectedBranch) { throw "Expected branch '$ExpectedBranch'; found '$branch'." }
if ($origin -ne 'https://github.com/DevSpecOps/mlops-credit-scoring.git') { throw "Unexpected Git origin: $origin" }
if ($ExpectedHead -and $head -ne $ExpectedHead) { throw "HEAD mismatch. Expected $ExpectedHead; found $head." }
if ($head -notmatch '^[0-9a-f]{40}$') { throw 'Git HEAD is not a full 40-character SHA.' }

$workingTreeStatus = @(& git -C $repo status --porcelain --untracked-files=all)
if ($LASTEXITCODE -ne 0) { throw 'Could not determine Git working-tree state.' }
$workingTreeDirty = if ($workingTreeStatus.Count -gt 0) { 'true' } else { 'false' }
Write-Host "Repository: $repo"
Write-Host "Branch: $branch"
Write-Host "HEAD: $head"
Write-Host "Working tree dirty at measurement start: $workingTreeDirty"

$required = @(
    'scripts/model_training/benchmark.py',
    'models/credit_nn.pth',
    'models/model.onnx',
    'models/model_quantized.onnx',
    'models/scaler.pkl',
    'data/processed/validation.csv',
    'deployment/docker/Dockerfile.benchmark-gpu'
)
foreach ($relative in $required) {
    $path = Join-Path $repo ($relative -replace '/', '\')
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw "Required GPU benchmark file is missing: $relative" }
}

$docker = (Get-Command docker -ErrorAction Stop).Source
Invoke-Native $docker @('info', '--format', '{{.ServerVersion}}') 'Verify Docker Engine'

$reportPath = Join-Path $repo 'models\benchmark_report.json'
$quantizedPath = Join-Path $repo 'models\model_quantized.onnx'
$evidenceDir = Join-Path $repo 'docs\benchmarks'
$jsonEvidence = Join-Path $evidenceDir 'cpu-cuda-benchmark.json'
$mdEvidence = Join-Path $evidenceDir 'cpu-cuda-benchmark.md'
$backupDir = Join-Path $env:TEMP ("mlops-gpu-docker-benchmark-backup-" + (Get-Date -Format 'yyyyMMdd-HHmmss-fff'))
New-Item -ItemType Directory -Path $backupDir -Force | Out-Null

$targets = @(
    [pscustomobject]@{ Path = $reportPath; Name = 'benchmark_report.json' },
    [pscustomobject]@{ Path = $quantizedPath; Name = 'model_quantized.onnx' },
    [pscustomobject]@{ Path = $jsonEvidence; Name = 'cpu-cuda-benchmark.json' },
    [pscustomobject]@{ Path = $mdEvidence; Name = 'cpu-cuda-benchmark.md' }
)
$hadFiles = @{}
foreach ($target in $targets) {
    $hadFiles[$target.Name] = Test-Path -LiteralPath $target.Path -PathType Leaf
    if ($hadFiles[$target.Name]) { Copy-Item -LiteralPath $target.Path -Destination (Join-Path $backupDir $target.Name) -Force }
}

$originalQuantizedSha = (Get-FileHash -LiteralPath $quantizedPath -Algorithm SHA256).Hash.ToLowerInvariant()
$dockerfilePath = Join-Path $repo 'deployment\docker\Dockerfile.benchmark-gpu'
$dockerContext = Join-Path $repo 'deployment\docker'
$mount = "type=bind,source=$repo,target=/workspace"

try {
    Invoke-Native $docker @('build', '--file', $dockerfilePath, '--tag', $DockerImage, $dockerContext) 'Build pinned PyTorch CUDA benchmark image'

    $probe = @'
import json, torch, joblib, numpy, pandas, sklearn, onnx, onnxruntime
assert torch.__version__.startswith("2.10.0"), torch.__version__
assert torch.version.cuda == "13.0", torch.version.cuda
assert torch.cuda.is_available(), "CUDA is not visible inside this Docker container"
torch.cuda.init()
device = torch.cuda.get_device_name(0)
assert "RTX 3060" in device, device
x = torch.randn((128, 128), device="cuda")
y = x @ x
torch.cuda.synchronize()
assert torch.isfinite(y).all().item()
assert "CPUExecutionProvider" in onnxruntime.get_available_providers()
print(json.dumps({"torch": torch.__version__, "cuda_runtime": torch.version.cuda, "cuda_available": torch.cuda.is_available(), "device": device, "device_capability": torch.cuda.get_device_capability(0), "python_packages": {"numpy": numpy.__version__, "pandas": pandas.__version__, "scikit_learn": sklearn.__version__, "onnx": onnx.__version__, "onnxruntime": onnxruntime.__version__}, "onnx_providers": onnxruntime.get_available_providers()}, indent=2))
print("[PASS] CUDA tensor operation and benchmark dependencies")
'@
    $probeArgs = @('run', '--rm', '--gpus', 'all', '--network', 'none', '--entrypoint', 'python', $DockerImage, '-c', $probe)
    Invoke-Native $docker $probeArgs 'Verify CUDA and dependencies inside GPU container'

    $runArgs = @(
        'run', '--rm', '--gpus', 'all', '--network', 'none',
        '--mount', $mount, '--workdir', '/workspace',
        '--env', "GIT_COMMIT=$head",
        '--env', "GIT_WORKTREE_DIRTY=$workingTreeDirty",
        '--env', 'NVIDIA_VISIBLE_DEVICES=all',
        '--env', 'NVIDIA_DRIVER_CAPABILITIES=compute,utility',
        '--entrypoint', 'python', $DockerImage,
        'scripts/model_training/benchmark.py'
    )
    Invoke-Native $docker $runArgs 'Execute GPU benchmark inside Docker'

    if (-not (Test-Path -LiteralPath $reportPath -PathType Leaf)) { throw 'Docker benchmark did not produce models/benchmark_report.json.' }
    $report = Get-Content -LiteralPath $reportPath -Raw | ConvertFrom-Json -ErrorAction Stop
    if ($report.git_commit -ne $head) { throw "Benchmark commit provenance mismatch: expected $head; got $($report.git_commit)." }
    if ([bool]$report.git_worktree_dirty -ne ($workingTreeDirty -eq 'true')) { throw 'Benchmark working-tree provenance mismatch.' }
    if ($report.environment.cuda_available -ne $true) { throw 'Benchmark report says CUDA was unavailable.' }
    if (-not $report.environment.gpu -or $report.environment.gpu -notmatch 'RTX 3060') { throw "Unexpected GPU in benchmark report: $($report.environment.gpu)" }
    if (-not $report.environment.cuda_runtime_version) { throw 'CUDA runtime version is missing from benchmark report.' }

    foreach ($batchName in @('batch_1', 'batch_16', 'batch_64', 'batch_256')) {
        $batch = $report.latency_by_batch_size.$batchName
        if (-not $batch.pytorch_cpu -or -not $batch.pytorch_cuda) { throw "Missing PyTorch CPU/CUDA result for $batchName." }
        if ($batch.pytorch_cuda_status -ne 'measured') { throw "CUDA status is not measured for $batchName." }
        foreach ($runtime in @('pytorch_cpu', 'pytorch_cuda', 'onnx_fp32_cpu', 'onnx_int8_cpu')) {
            $measurement = $batch.$runtime
            if ($null -eq $measurement -or [double]$measurement.median_ms -le 0 -or [double]$measurement.p95_ms -le 0) {
                throw "Invalid $runtime measurement for $batchName."
            }
        }
    }
    foreach ($runtime in @('fp32', 'int8')) {
        $providers = @($report.onnx_execution_providers.$runtime)
        if ($providers -notcontains 'CPUExecutionProvider') { throw "ONNX $runtime provider evidence does not include CPUExecutionProvider." }
    }
    $measuredQuantizedSha = (Get-FileHash -LiteralPath $quantizedPath -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($measuredQuantizedSha -ne $originalQuantizedSha) { throw 'The benchmark changed model_quantized.onnx; refusing to publish measurements against an altered artifact.' }

    New-Item -ItemType Directory -Path $evidenceDir -Force | Out-Null
    Copy-Item -LiteralPath $reportPath -Destination $jsonEvidence -Force

    $rows = New-Object 'System.Collections.Generic.List[string]'
    foreach ($batchName in @('batch_1', 'batch_16', 'batch_64', 'batch_256')) {
        $b = $report.latency_by_batch_size.$batchName
        $label = $batchName.Replace('batch_', '')
        [void]$rows.Add("| $label | $($b.pytorch_cpu.median_ms) | $($b.pytorch_cpu.p95_ms) | $($b.pytorch_cuda.median_ms) | $($b.pytorch_cuda.p95_ms) | $($b.onnx_fp32_cpu.median_ms) | $($b.onnx_int8_cpu.median_ms) |")
    }
    $markdown = @(
        '# CPU / CUDA Benchmark Evidence',
        '',
        "- Captured: $($report.timestamp)",
        "- Repository HEAD: ``$($report.git_commit)``",
        "- Working tree dirty at measurement: ``$($report.git_worktree_dirty)``",
        "- GPU: **$($report.environment.gpu)**",
        "- PyTorch: ``$($report.environment.torch_version)``",
        "- CUDA runtime: ``$($report.environment.cuda_runtime_version)``",
        "- ONNX Runtime: ``$($report.environment.onnxruntime_version)``",
        "- Quantized model SHA-256: ``$measuredQuantizedSha``",
        '- GPU measurements are PyTorch CUDA. ONNX FP32 and INT8 measurements use ONNX Runtime CPUExecutionProvider.',
        '',
        '| Batch | PyTorch CPU median (ms) | PyTorch CPU p95 (ms) | PyTorch CUDA median (ms) | PyTorch CUDA p95 (ms) | ONNX FP32 CPU median (ms) | ONNX INT8 CPU median (ms) |',
        '|---:|---:|---:|---:|---:|---:|---:|'
    ) + @($rows)
    $quality = $report.quantization_quality_comparison
    $markdown += @(
        '',
        '## Quantization quality and size',
        '',
        "- FP32 ROC-AUC: $($quality.fp32.roc_auc)",
        "- INT8 ROC-AUC: $($quality.int8.roc_auc)",
        "- Mean absolute probability difference: $($quality.mean_abs_diff)",
        "- Maximum absolute probability difference: $($quality.max_abs_diff)",
        "- FP32 artifact size: $($report.artifact_size_kb.fp32) KB",
        "- INT8 artifact size: $($report.artifact_size_kb.int8) KB",
        '',
        'No ONNX CUDA execution is claimed by this report.'
    )
    [IO.File]::WriteAllText($mdEvidence, ($markdown -join "`r`n") + "`r`n", [Text.UTF8Encoding]::new($false))

    $diffOutput = & git -C $repo diff --check 2>&1
    if ($LASTEXITCODE -ne 0) { throw "git diff --check failed: $($diffOutput -join ' ')" }

    Write-Host "`n[PASS] CUDA-enabled PyTorch benchmark completed inside Docker." -ForegroundColor Green
    Write-Host "[PASS] GPU: $($report.environment.gpu); CUDA runtime: $($report.environment.cuda_runtime_version)" -ForegroundColor Green
    Write-Host "[PASS] Quantized model SHA-256 unchanged: $measuredQuantizedSha" -ForegroundColor Green
    Write-Host "[PASS] JSON evidence: $jsonEvidence" -ForegroundColor Green
    Write-Host "[PASS] Markdown evidence: $mdEvidence" -ForegroundColor Green
    Write-Host "Backup: $backupDir" -ForegroundColor Yellow
}
catch {
    Write-Host "`n[FAIL] GPU Docker benchmark failed; restoring report and evidence..." -ForegroundColor Red
    foreach ($target in $targets) {
        if ($hadFiles[$target.Name]) {
            Copy-Item -LiteralPath (Join-Path $backupDir $target.Name) -Destination $target.Path -Force
        } elseif (Test-Path -LiteralPath $target.Path -PathType Leaf) {
            Remove-Item -LiteralPath $target.Path -Force
        }
    }
    throw
}
