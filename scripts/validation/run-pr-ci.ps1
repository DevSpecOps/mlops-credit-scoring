[CmdletBinding()]
param(
    [string]$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path,
    [string]$TestImage = 'credit-scoring-test:local-pr-ci',
    [string]$ApiImage = 'credit-scoring-api:local-pr-ci',
    [string]$FrontendImage = 'credit-scoring-frontend:local-pr-ci',
    [string]$GpuImage = 'credit-scoring-benchmark-gpu:local-pr-ci'
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

function Invoke-Native {
    param([string]$FilePath, [string[]]$Arguments, [string]$Label)
    Write-Host ''
    Write-Host ">>> $Label" -ForegroundColor Cyan
    & $FilePath @Arguments
    $code = $LASTEXITCODE
    if ($code -ne 0) { throw "$Label failed with exit code $code." }
    Write-Host "[PASS] $Label" -ForegroundColor Green
}

function Invoke-NativeCapture {
    param([string]$FilePath, [string[]]$Arguments, [string]$Label)
    Write-Host ''
    Write-Host ">>> $Label" -ForegroundColor Cyan
    $output = & $FilePath @Arguments
    $code = $LASTEXITCODE
    if ($code -ne 0) { throw "$Label failed with exit code $code." }
    return ,@($output)
}

Write-Host ''
Write-Host '============================================================' -ForegroundColor Cyan
Write-Host 'LOCAL PR CI — Docker / pytest / flake8 / Prometheus / Trivy' -ForegroundColor Cyan
Write-Host 'Mirrors GitHub pull_request checks. No push or deployment.' -ForegroundColor Cyan
Write-Host '============================================================' -ForegroundColor Cyan

if (-not (Test-Path -LiteralPath $ProjectRoot -PathType Container)) {
    throw "Project directory not found: $ProjectRoot"
}
$resolved = (Resolve-Path -LiteralPath $ProjectRoot).Path
$topLevel = (& git -C $resolved rev-parse --show-toplevel 2>$null | Out-String).Trim()
if ($LASTEXITCODE -ne 0 -or -not $topLevel) { throw "Not a Git repository: $resolved" }
$repo = [IO.Path]::GetFullPath($topLevel)
$branch = (& git -C $repo branch --show-current | Out-String).Trim()
$origin = (& git -C $repo remote get-url origin | Out-String).Trim()
if ($branch -ne 'exam-finalization') { throw "Expected branch exam-finalization; found '$branch'." }
if ($origin -ne 'https://github.com/DevSpecOps/mlops-credit-scoring.git') { throw "Unexpected Git origin: $origin" }

Write-Host "Repository: $repo"
Write-Host "Branch: $branch"
Write-Host "HEAD: $((& git -C $repo rev-parse HEAD | Out-String).Trim())"
Write-Host "Origin: $origin"

Invoke-Native -FilePath 'git' -Arguments @('-C', $repo, 'fetch', 'origin', 'exam-finalization', '--quiet') -Label 'Fetch latest PR branch'
$localHead = (& git -C $repo rev-parse HEAD | Out-String).Trim()
$remoteHead = (& git -C $repo rev-parse origin/exam-finalization | Out-String).Trim()
if ($localHead -ne $remoteHead) {
    throw "Local HEAD ($localHead) differs from origin/exam-finalization ($remoteHead). Fast-forward the local branch before running PR CI."
}

$required = @(
    'deployment/docker/Dockerfile.test',
    'deployment/docker/Dockerfile.api',
    'deployment/docker/Dockerfile.frontend',
    'deployment/docker/Dockerfile.benchmark-gpu',
    'monitoring/prometheus/prometheus.yml',
    'monitoring/prometheus/alerts.yml',
    'monitoring/prometheus/prometheusrule.yaml',
    'tests', 'api', 'scripts', 'monitoring', '.trivyignore.yaml'
)
foreach ($relative in $required) {
    $path = Join-Path $repo ($relative -replace '/', '\')
    if (-not (Test-Path -LiteralPath $path)) { throw "Required CI input is missing: $relative" }
}

Invoke-Native -FilePath 'git' -Arguments @('-C', $repo, 'diff', '--check') -Label 'Check unstaged diff whitespace'
Invoke-Native -FilePath 'git' -Arguments @('-C', $repo, 'diff', '--cached', '--check') -Label 'Check staged diff whitespace'

$docker = (Get-Command docker -ErrorAction Stop).Source
$trivyCommand = Get-Command trivy.exe -ErrorAction SilentlyContinue
if ($trivyCommand) {
    $trivy = $trivyCommand.Source
} else {
    $fallback = Join-Path $env:LOCALAPPDATA 'Programs\Trivy\trivy.exe'
    if (-not (Test-Path -LiteralPath $fallback -PathType Leaf)) {
        throw 'Trivy 0.70.0 or newer is required. Install Trivy; security scans cannot be skipped.'
    }
    $trivy = $fallback
}
$trivyVersionText = (& $trivy --version 2>&1 | Out-String)
if ($LASTEXITCODE -ne 0) { throw 'Unable to read Trivy version.' }
$trivyVersion = [regex]::Match($trivyVersionText, 'Version:\s*v?(\d+\.\d+\.\d+)')
if (-not $trivyVersion.Success -or [version]$trivyVersion.Groups[1].Value -lt [version]'0.70.0') {
    throw "Trivy 0.70.0 or newer is required. Detected: $trivyVersionText"
}
$dockerVersion = (& $docker info --format '{{.ServerVersion}}' | Out-String).Trim()
if ($LASTEXITCODE -ne 0) { throw 'Docker Engine is unavailable.' }
Write-Host "Docker: $dockerVersion"
Write-Host "Trivy: $($trivyVersion.Groups[1].Value)"

$passed = New-Object 'System.Collections.Generic.List[string]'
$prometheusImage = 'prom/prometheus:v3.16.0'
$repoMount = "type=bind,source=$repo,target=/workspace,readonly"
$promMount = "type=bind,source=$(Join-Path $repo 'monitoring\prometheus'),target=/etc/prometheus,readonly"
$ignoreFile = Join-Path $repo '.trivyignore.yaml'
$tempRules = Join-Path ([IO.Path]::GetTempPath()) ("mlops-pr-ci-rules-" + [guid]::NewGuid().ToString('N') + '.yml')

try {
    Invoke-Native -FilePath $docker -Arguments @(
        'build', '--file', (Join-Path $repo 'deployment\docker\Dockerfile.test'),
        '--tag', $TestImage, $repo
    ) -Label 'Build reproducible Docker test image'
    [void]$passed.Add('Docker test image build')

    Invoke-Native -FilePath $docker -Arguments @(
        'run', '--rm', '--network', 'none', $TestImage, 'python', '-m', 'pip', 'check'
    ) -Label 'Python dependency consistency (pip check)'
    [void]$passed.Add('pip check')

    Invoke-Native -FilePath $docker -Arguments @(
        'run', '--rm', '--network', 'none', $TestImage, 'flake8',
        'api/', 'scripts/', 'tests/', 'monitoring/',
        '--max-line-length=120', '--ignore=E501,W503'
    ) -Label 'Python lint (flake8)'
    [void]$passed.Add('flake8')

    Invoke-Native -FilePath $docker -Arguments @(
        'run', '--rm', '--network', 'none', '--entrypoint', 'promtool',
        '--mount', $promMount, $prometheusImage, 'check', 'config',
        '/etc/prometheus/prometheus.yml'
    ) -Label 'Prometheus configuration validation'
    [void]$passed.Add('Prometheus config')

    Invoke-Native -FilePath $docker -Arguments @(
        'run', '--rm', '--network', 'none', '--entrypoint', 'promtool',
        '--mount', $promMount, $prometheusImage, 'check', 'rules',
        '/etc/prometheus/alerts.yml'
    ) -Label 'Prometheus alert rules validation'
    [void]$passed.Add('Prometheus alert rules')

    $extractCode = @'
from pathlib import Path
import yaml

source = Path("/workspace/monitoring/prometheus/prometheusrule.yaml")
document = yaml.safe_load(source.read_text(encoding="utf-8"))
assert document["apiVersion"] == "monitoring.coreos.com/v1"
assert document["kind"] == "PrometheusRule"
groups = document["spec"]["groups"]
assert groups, "PrometheusRule contains no groups"
print(yaml.safe_dump({"groups": groups}, sort_keys=False), end="")
'@
    Write-Host ''
    Write-Host '>>> Extract Kubernetes PrometheusRule' -ForegroundColor Cyan
    $extractOutput = & $docker 'run' '--rm' '--network' 'none' '--mount' $repoMount '--workdir' '/workspace' $TestImage 'python' '-c' $extractCode
    $extractExitCode = $LASTEXITCODE
    if ($extractExitCode -ne 0) { throw "PrometheusRule extraction failed with exit code $extractExitCode." }
    $yamlText = [string]::Join([Environment]::NewLine, [string[]]$extractOutput).Trim()
    if ([string]::IsNullOrWhiteSpace($yamlText)) { throw 'PrometheusRule extraction returned empty YAML.' }
    Write-Host '[PASS] Extract Kubernetes PrometheusRule' -ForegroundColor Green
    [IO.File]::WriteAllText($tempRules, $yamlText + [Environment]::NewLine, [System.Text.UTF8Encoding]::new($false))
    $rulesMount = "type=bind,source=$tempRules,target=/etc/prometheus/kubernetes-alerts.yml,readonly"

    Invoke-Native -FilePath $docker -Arguments @(
        'run', '--rm', '--network', 'none', '--entrypoint', 'promtool',
        '--mount', $rulesMount, $prometheusImage, 'check', 'rules',
        '/etc/prometheus/kubernetes-alerts.yml'
    ) -Label 'Kubernetes PrometheusRule validation'
    [void]$passed.Add('Kubernetes PrometheusRule')

    Invoke-Native -FilePath $docker -Arguments @(
        'build', '--file', (Join-Path $repo 'deployment\\docker\\Dockerfile.benchmark-gpu'),
        '--tag', $GpuImage, $repo
    ) -Label 'Build pinned CUDA benchmark image'
    [void]$passed.Add('CUDA benchmark image build')

    $gpuProbe = @'
import os
import torch
import numpy
import pandas
import sklearn
import onnx
import onnxruntime

assert os.getuid() == 10001, f"Expected non-root UID 10001, got {os.getuid()}"
assert torch.__version__.startswith("2.10.0"), torch.__version__
assert torch.version.cuda == "13.0", torch.version.cuda
assert torch.cuda.is_available(), "CUDA is not available in the container"
torch.cuda.init()
device = torch.cuda.get_device_name(0)
assert "RTX 3060" in device, device
x = torch.randn((128, 128), device="cuda")
y = x @ x
torch.cuda.synchronize()
assert torch.isfinite(y).all().item()
assert "CPUExecutionProvider" in onnxruntime.get_available_providers()
print("GPU:", device)
print("PyTorch:", torch.__version__)
print("CUDA:", torch.version.cuda)
print("UID:", os.getuid())
print("[PASS] Non-root CUDA runtime and benchmark dependencies")
'@
    Invoke-Native -FilePath $docker -Arguments @(
        'run', '--rm', '--gpus', 'all', '--network', 'none',
        '--entrypoint', 'python', $GpuImage, '-c', $gpuProbe
    ) -Label 'Verify non-root CUDA runtime'
    [void]$passed.Add('Non-root CUDA runtime')

    Invoke-Native -FilePath $trivy -Arguments @(
        'config', '--severity', 'HIGH,CRITICAL', '--exit-code', '1',
        '--skip-dirs', '.mlops-fix-backup,patch',
        '--ignorefile', $ignoreFile, $repo
    ) -Label 'Trivy configuration scan (HIGH/CRITICAL blocking)'
    [void]$passed.Add('Trivy config scan')

    Invoke-Native -FilePath $docker -Arguments @(
        'build', '--file', (Join-Path $repo 'deployment\docker\Dockerfile.api'),
        '--tag', $ApiImage, $repo
    ) -Label 'Build Backend API image'
    [void]$passed.Add('API image build')

    Invoke-Native -FilePath $docker -Arguments @(
        'build', '--file', (Join-Path $repo 'deployment\docker\Dockerfile.frontend'),
        '--tag', $FrontendImage, $repo
    ) -Label 'Build Frontend image'
    [void]$passed.Add('Frontend image build')

    foreach ($image in @($ApiImage, $FrontendImage)) {
        Invoke-Native -FilePath $trivy -Arguments @(
            'image', '--severity', 'HIGH,CRITICAL', '--exit-code', '1',
            '--ignore-unfixed', '--vuln-type', 'os,library',
            '--ignorefile', $ignoreFile, $image
        ) -Label "Trivy image scan: $image"
        [void]$passed.Add("Trivy image scan: $image")
    }

    Invoke-Native -FilePath $docker -Arguments @(
        'run', '--rm', '--network', 'none', $TestImage,
        'python', '-m', 'pytest', 'tests/', '-v'
    ) -Label 'Full Pytest suite'
    [void]$passed.Add('Full Pytest suite')

    Write-Host ''
    Write-Host '============================================================' -ForegroundColor Green
    Write-Host '[PASS] LOCAL PR CI COMPLETED' -ForegroundColor Green
    Write-Host '============================================================' -ForegroundColor Green
    $passed | ForEach-Object { Write-Host "  [PASS] $_" -ForegroundColor Green }
    Write-Host 'No commit, push, registry upload, or deployment was performed.' -ForegroundColor Cyan
}
catch {
    Write-Host ''
    Write-Host "[FAIL] LOCAL PR CI STOPPED: $($_.Exception.Message)" -ForegroundColor Red
    Write-Host 'No commit, push, registry upload, or deployment was performed.' -ForegroundColor Yellow
    throw
}
finally {
    if (Test-Path -LiteralPath $tempRules -PathType Leaf) {
        Remove-Item -LiteralPath $tempRules -Force
    }
}
