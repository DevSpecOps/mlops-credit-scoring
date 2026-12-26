[CmdletBinding()]
param(
    [string]$ProjectRoot = 'D:\session\sem3\autoDelivery\exam\mlops-credit-scoring',
    [string]$DockerImage = 'credit-scoring-test:local-validation',
    [string]$ExpectedBranch = 'main'
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

function Invoke-Docker {
    param([string[]]$DockerArguments, [string]$Label)
    Write-Host "`n>>> $Label" -ForegroundColor Cyan
    & docker @DockerArguments
    $code = $LASTEXITCODE
    if ($code -ne 0) { throw "$Label failed (Docker exit code $code)." }
}

Write-Host "`n============================================================" -ForegroundColor Cyan
Write-Host "REPRODUCIBLE CPU-ONLY MODEL BENCHMARK — DOCKER RUNTIME" -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Cyan
if (-not (Test-Path -LiteralPath $ProjectRoot -PathType Container)) { throw "Project directory not found: $ProjectRoot" }
$requestedRoot = [IO.Path]::GetFullPath($ProjectRoot)
$rootOutput = & git -C $requestedRoot rev-parse --show-toplevel 2>$null
if ($LASTEXITCODE -ne 0 -or -not $rootOutput) { throw "Not a Git repository: $requestedRoot" }
$root = [IO.Path]::GetFullPath(($rootOutput | Out-String).Trim())
Set-Location -LiteralPath $root
if ((& git branch --show-current | Out-String).Trim() -ne $ExpectedBranch) { throw "Expected Git branch '$ExpectedBranch'." }
if ((& git remote get-url origin | Out-String).Trim() -ne 'https://github.com/DevSpecOps/mlops-credit-scoring.git') { throw 'Unexpected Git origin.' }
if (-not (Get-Command docker -ErrorAction SilentlyContinue)) { throw 'Docker CLI not found. Start Docker Desktop.' }

Invoke-Docker -DockerArguments @('info','--format','{{.ServerVersion}}') -Label 'Verify Docker Engine'
$imageId = & docker image inspect $DockerImage --format '{{.Id}}' 2>$null
if ($LASTEXITCODE -ne 0 -or -not $imageId) {
    throw @"
Required image is unavailable: $DockerImage
Do NOT fall back to host Python. Build the isolated test image without running the release gate:
  docker build --file deployment/docker/Dockerfile.test --tag credit-scoring-test:local-validation .
Then rerun:
  .\scripts\validation\run-cpu-benchmark.ps1
"@
}
Write-Host "Docker image: $DockerImage ($imageId)" -ForegroundColor Green

$mount = "type=bind,source=$root,target=/workspace"
$commit = (& git -C $root rev-parse HEAD | Out-String).Trim()
if ($LASTEXITCODE -ne 0 -or $commit -notmatch '^[0-9a-f]{40}$') { throw 'Could not resolve exact 40-character benchmark commit.' }
$workingTreeStatus = @(& git -C $root status --porcelain --untracked-files=all)
if ($LASTEXITCODE -ne 0) { throw 'Could not determine benchmark working-tree state.' }
if ($workingTreeStatus.Count -gt 0) {
    $dirtySummary = $workingTreeStatus -join "`n"
    throw "Benchmark requires a clean working tree. Commit or remove these changes first:`n$dirtySummary"
}
$workingTreeDirty = 'false'
$prefix = @('run','--rm','--network','none','--mount',$mount,'--workdir','/workspace',
    '--env',"GIT_COMMIT=$commit",'--env',"GIT_WORKTREE_DIRTY=$workingTreeDirty",
    '--env','CUDA_VISIBLE_DEVICES=','--env','NVIDIA_VISIBLE_DEVICES=void','--env','CUDA_DEVICE_ORDER=PCI_BUS_ID')
$probe = "import torch, joblib, onnxruntime, sklearn; print('PyTorch:', torch.__version__); print('joblib:', joblib.__version__); print('ONNX Runtime:', onnxruntime.__version__); print('scikit-learn:', sklearn.__version__); print('CUDA available:', torch.cuda.is_available()); print('ORT providers:', onnxruntime.get_available_providers()); assert not torch.cuda.is_available(), 'CUDA must be unavailable in the CPU-only benchmark container'; assert 'CPUExecutionProvider' in onnxruntime.get_available_providers(), 'ONNX Runtime CPU provider is missing'"
Invoke-Docker -DockerArguments ($prefix + @('--entrypoint','python',$DockerImage,'-c',$probe)) -Label 'Verify pinned Python dependencies inside Docker'

Write-Host "`n[1/3] Generate the deterministic validation split and run CPU benchmarks inside Docker..." -ForegroundColor Cyan
$benchmarkCommand = 'set -eu; rm -rf data/processed; python scripts/data/generate_dataset.py; python scripts/model_training/benchmark.py'
Invoke-Docker -DockerArguments ($prefix + @('--entrypoint','sh',$DockerImage,'-c',$benchmarkCommand)) -Label 'Generate seed-42 data and execute CPU-only benchmark in Docker'

$jsonPath = Join-Path $root 'models\benchmark_report.json'
$mdPath = Join-Path $root 'docs/benchmarks/cpu-benchmark.md'
# EXAM_CPU_BENCHMARK_MARKDOWN_BEFORE_EVIDENCE_GATE
# benchmark.py emits JSON only. Generate the human-readable exam report before
# the runner validates its required evidence files.
$cpuBenchRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$cpuBenchSourceJson = Join-Path $cpuBenchRoot 'models\benchmark_report.json'
$cpuBenchDocsDir = Join-Path $cpuBenchRoot 'docs\benchmarks'
$cpuBenchEvidenceJson = Join-Path $cpuBenchDocsDir 'cpu-benchmark.json'
$cpuBenchEvidenceMd = Join-Path $cpuBenchDocsDir 'cpu-benchmark.md'
if (-not (Test-Path -LiteralPath $cpuBenchSourceJson -PathType Leaf)) {
    throw "Benchmark JSON was not generated by the Docker benchmark: $cpuBenchSourceJson"
}
$cpuBenchRawJson = Get-Content -LiteralPath $cpuBenchSourceJson -Raw
$timestampMatch = [regex]::Match($cpuBenchRawJson, '"timestamp"\s*:\s*"([^"]+)"')
if (-not $timestampMatch.Success) { throw 'Benchmark JSON does not contain an ISO timestamp.' }
$cpuBenchTimestamp = $timestampMatch.Groups[1].Value
$cpuBenchReport = $cpuBenchRawJson | ConvertFrom-Json -ErrorAction Stop
New-Item -ItemType Directory -Path $cpuBenchDocsDir -Force | Out-Null
Copy-Item -LiteralPath $cpuBenchSourceJson -Destination $cpuBenchEvidenceJson -Force

function Add-CpuBenchmarkMarkdownRows {
    param(
        [Parameter(Mandatory = $false)][AllowNull()][object]$Node,
        [Parameter(Mandatory = $true)][string]$Path,
        [Parameter(Mandatory = $true)][AllowEmptyCollection()][System.Collections.Generic.List[object]]$Rows
    )
    if ($null -eq $Node) {
        [void]$Rows.Add([pscustomobject]@{ Metric = $Path; Value = 'null' })
        return
    }
    if ($Node -is [System.Collections.IDictionary]) {
        foreach ($key in $Node.Keys) {
            Add-CpuBenchmarkMarkdownRows -Node $Node[$key] -Path ($Path + '.' + [string]$key) -Rows $Rows
        }
        return
    }
    if ($Node -is [pscustomobject]) {
        foreach ($property in $Node.PSObject.Properties) {
            Add-CpuBenchmarkMarkdownRows -Node $property.Value -Path ($Path + '.' + $property.Name) -Rows $Rows
        }
        return
    }
    if (($Node -is [System.Collections.IEnumerable]) -and ($Node -isnot [string])) {
        $index = 0
        foreach ($item in $Node) {
            Add-CpuBenchmarkMarkdownRows -Node $item -Path ($Path + '[' + $index + ']') -Rows $Rows
            $index++
        }
        if ($index -eq 0) {
            [void]$Rows.Add([pscustomobject]@{ Metric = $Path; Value = '[]' })
        }
        return
    }
    $valueText = [string]$Node
    if ($Node -is [bool]) { $valueText = $Node.ToString().ToLowerInvariant() }
    $valueText = $valueText -replace '\|', '\|' -replace '[\r\n]+', ' '
    [void]$Rows.Add([pscustomobject]@{ Metric = $Path; Value = $valueText })
}

$cpuBenchRows = New-Object 'System.Collections.Generic.List[object]'
Add-CpuBenchmarkMarkdownRows -Node $cpuBenchReport -Path 'report' -Rows $cpuBenchRows
$cpuBenchCommit = [string]$cpuBenchReport.git_commit
$cpuBenchMarkdown = New-Object 'System.Collections.Generic.List[string]'
[void]$cpuBenchMarkdown.Add('# Reproducible CPU-only model benchmark')
[void]$cpuBenchMarkdown.Add('')
[void]$cpuBenchMarkdown.Add('Generated from `models/benchmark_report.json` by `scripts/validation/run-cpu-benchmark.ps1`.')
[void]$cpuBenchMarkdown.Add('')
[void]$cpuBenchMarkdown.Add(('- Repository commit: `{0}`' -f $cpuBenchCommit))
[void]$cpuBenchMarkdown.Add(('- Source worktree dirty: `{0}`' -f ([string]$cpuBenchReport.git_worktree_dirty).ToLowerInvariant()))
[void]$cpuBenchMarkdown.Add(('- Benchmark timestamp (UTC): `{0}`' -f $cpuBenchTimestamp))
[void]$cpuBenchMarkdown.Add('')
[void]$cpuBenchMarkdown.Add('| Metric | Value |')
[void]$cpuBenchMarkdown.Add('|---|---|')
foreach ($row in $cpuBenchRows) {
    [void]$cpuBenchMarkdown.Add(('| `{0}` | {1} |' -f $row.Metric, $row.Value))
}
[IO.File]::WriteAllText($cpuBenchEvidenceMd, ($cpuBenchMarkdown -join "`r`n") + "`r`n", (New-Object System.Text.UTF8Encoding($false)))

# Validate both machine-readable and human-readable evidence before the gate.
$null = Get-Content -LiteralPath $cpuBenchEvidenceJson -Raw | ConvertFrom-Json -ErrorAction Stop
if ((Get-Item -LiteralPath $cpuBenchEvidenceMd).Length -lt 100) {
    throw "Generated Markdown benchmark report is unexpectedly small: $cpuBenchEvidenceMd"
}
Write-Host "[PASS] JSON evidence: $cpuBenchEvidenceJson" -ForegroundColor Green
Write-Host "[PASS] Markdown evidence: $cpuBenchEvidenceMd" -ForegroundColor Green
foreach ($file in @($jsonPath,$mdPath)) {
    if (-not (Test-Path -LiteralPath $file -PathType Leaf)) { throw "Required benchmark evidence was not generated: $file" }
    if ((Get-Item -LiteralPath $file).Length -le 0) { throw "Benchmark evidence is empty: $file" }
}
try { $null = Get-Content -LiteralPath $jsonPath -Raw | ConvertFrom-Json }
catch { throw "Invalid CPU benchmark JSON: $($_.Exception.Message)" }

Write-Host "`n[2/3] Evidence files:" -ForegroundColor Cyan
Get-Item -LiteralPath $jsonPath,$mdPath | Select-Object FullName,Length,LastWriteTime | Format-Table -AutoSize
Write-Host "`n[3/3] Execution boundary:" -ForegroundColor Cyan
Write-Host 'Python: Docker image only; host Python NOT USED' -ForegroundColor Green
Write-Host 'CUDA: disabled; no GPU passed to container' -ForegroundColor Green
Write-Host 'Network: none' -ForegroundColor Green
Write-Host "`n[PASS] CPU-only benchmark completed inside Docker." -ForegroundColor Green
