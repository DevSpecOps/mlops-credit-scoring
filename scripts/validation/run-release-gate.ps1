[CmdletBinding()]
param(
    [switch]$SkipPythonSuite
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

function Write-Section([string]$Title) {
    Write-Host "`n============================================================" -ForegroundColor Cyan
    Write-Host $Title -ForegroundColor Cyan
    Write-Host "============================================================" -ForegroundColor Cyan
}

function Invoke-Native {
    param(
        [Parameter(Mandatory = $true)][string]$FilePath,
        [Parameter(Mandatory = $true)][string[]]$Arguments,
        [Parameter(Mandatory = $true)][string]$Label
    )
    Write-Host "`n>>> $Label" -ForegroundColor Yellow
    & $FilePath @Arguments
    $code = $LASTEXITCODE
    if ($code -ne 0) {
        throw "$Label failed with exit code $code."
    }
    Write-Host "[PASS] $Label" -ForegroundColor Green
}

function Resolve-CommandPath([string]$Name) {
    $cmd = Get-Command $Name -ErrorAction SilentlyContinue
    if (-not $cmd) { throw "Required command not found: $Name" }
    return $cmd.Source
}

$git = Resolve-CommandPath 'git'
$docker = Resolve-CommandPath 'docker'
$kubectl = Resolve-CommandPath 'kubectl'

$rootOutput = & $git rev-parse --show-toplevel
if ($LASTEXITCODE -ne 0 -or -not $rootOutput) { throw 'Cannot resolve Git root.' }
$root = [IO.Path]::GetFullPath(($rootOutput | Out-String).Trim())
Set-Location -LiteralPath $root

# Security and validation tools are pinned Docker images. No Windows Trivy,
# Terraform, or promtool installation is required on the mentor's machine.
$TrivyImage = 'aquasec/trivy:0.77.0'
$PrometheusToolImage = 'prom/prometheus:v3.16.0'
$TerraformImage = 'hashicorp/terraform:1.7.5'
$TestRunnerImage = 'credit-scoring-test:local-validation'
$rootDocker = $root.Replace('\', '/')
$trivyCache = Join-Path $env:LOCALAPPDATA 'Trivy\docker-cache'
New-Item -ItemType Directory -Path $trivyCache -Force | Out-Null
$trivyCacheDocker = $trivyCache.Replace('\', '/')

function Invoke-TrivyContainer {
    param(
        [Parameter(Mandatory = $true)][string[]]$TrivyArguments,
        [Parameter(Mandatory = $true)][string]$Label,
        [switch]$NeedsDockerSocket
    )

    $dockerArgs = @(
        'run', '--rm', '--entrypoint', 'trivy',
        '-v', "${rootDocker}:/workspace:ro",
        '-v', "${trivyCacheDocker}:/root/.cache/"
    )
    if ($NeedsDockerSocket) {
        $dockerArgs += @('-v', '/var/run/docker.sock:/var/run/docker.sock')
    }
    $dockerArgs += @($TrivyImage) + $TrivyArguments
    Invoke-Native $docker $dockerArgs $Label
}

$branch = (& $git branch --show-current | Out-String).Trim()
$origin = (& $git remote get-url origin | Out-String).Trim()
$head = (& $git rev-parse HEAD | Out-String).Trim()
if ($branch -ne 'main') { throw "Expected branch main, found '$branch'." }
if ($origin -ne 'https://github.com/DevSpecOps/mlops-credit-scoring.git') {
    throw "Unexpected origin remote: $origin"
}

$stamp = Get-Date -Format 'yyyyMMdd-HHmmss-fff'
$artifactRoot = Join-Path $root 'artifacts\test-results\release-gate'
$resultDir = Join-Path $artifactRoot $stamp
New-Item -ItemType Directory -Path $resultDir -Force | Out-Null
$transcript = Join-Path $resultDir 'release-gate-transcript.txt'
Start-Transcript -Path $transcript -Force | Out-Null

try {
    Write-Section 'FINAL RELEASE GATE — NO COMMIT / NO PUSH'
    Write-Host "Repository: $root"
    Write-Host "Branch: $branch"
    Write-Host "HEAD: $head"
    Write-Host "Origin: $origin"
    Write-Host "Artifacts: $resultDir"

    # 1. Static repository/screenshot checks.
    Write-Section '1/8 — REPOSITORY, SCREENSHOTS, README, GIT HYGIENE'
    $requiredFiles = @(
        'README.md',
        '.trivyignore.yaml',
        'scripts/validation/run-all.ps1',
        'scripts/validation/run-live-observability.ps1',
        'monitoring/grafana/dashboard.json',
        'monitoring/evidence-exporter/server.py',
        'monitoring/evidence-exporter/metrics.prom',
        'monitoring/evidence-exporter/kustomization.yaml',
        'monitoring/grafana/kustomization.yaml',
        'docs/screenshots/stage1-benchmarks.png',
        'docs/screenshots/stage2-terraform_1.png',
        'docs/screenshots/stage2-terraform_2.png',
        'docs/screenshots/stage3-1-k8s-workloads.png',
        'docs/screenshots/stage3-2-service-hpa.png',
        'docs/screenshots/stage3-3-model-inference.png',
        'docs/screenshots/stage3-4-prometheus-validation.png',
        'docs/screenshots/stage6-stage7-grafana.png'
    )
    foreach ($relative in $requiredFiles) {
        if (-not (Test-Path -LiteralPath (Join-Path $root $relative) -PathType Leaf)) {
            throw "Required release file missing: $relative"
        }
    }
    foreach ($obsolete in @('docs/screenshots/stage6-drift.png','docs/screenshots/stage7-closed-loop.png')) {
        if (Test-Path -LiteralPath (Join-Path $root $obsolete)) {
            throw "Obsolete screenshot still exists: $obsolete"
        }
    }
    $readme = [IO.File]::ReadAllText((Join-Path $root 'README.md'))
    if ($readme -notmatch 'docs/screenshots/stage6-stage7-grafana\.png') {
        throw 'README does not reference the final combined Grafana screenshot.'
    }
    if ($readme -match 'stage6-drift\.png|stage7-closed-loop\.png') {
        throw 'README still references obsolete Stage 6/7 screenshots.'
    }
    $imageRefs = [regex]::Matches($readme, '!\[[^\]]*\]\((docs/screenshots/[^)]+)\)')
    foreach ($match in $imageRefs) {
        $imagePath = $match.Groups[1].Value
        if (-not (Test-Path -LiteralPath (Join-Path $root $imagePath) -PathType Leaf)) {
            throw "Broken README screenshot link: $imagePath"
        }
    }
    $screenshot = Get-Item (Join-Path $root 'docs/screenshots/stage6-stage7-grafana.png')
    if ($screenshot.Length -lt 100KB) { throw 'Combined Grafana screenshot is unexpectedly small.' }
    & $git diff --check
    if ($LASTEXITCODE -ne 0) { throw 'git diff --check failed.' }
    Write-Host "[PASS] Required files and $($imageRefs.Count) README screenshot links." -ForegroundColor Green
    Write-Host "[PASS] Combined screenshot size: $([math]::Round($screenshot.Length / 1KB)) KB." -ForegroundColor Green

    # 2. Python test suite via existing isolated runner.
    if (-not $SkipPythonSuite) {
        Write-Section '2/8 — COMPLETE ISOLATED PYTHON VALIDATION'
        $pythonRunner = Join-Path $root 'scripts\validation\run-all.ps1'
        & $pythonRunner
        if (-not $?) { throw 'The isolated Python validation runner failed.' }
    } else {
        Write-Section '2/8 — PYTHON VALIDATION SKIPPED BY EXPLICIT SWITCH'
        Write-Host '[WARN] SkipPythonSuite was supplied; previous 29/29 result must be retained separately.' -ForegroundColor Yellow
    }

    # 3. Prometheus config/rules. Use the official Prometheus server image,
    # not the Prometheus Operator image (the Operator does not contain promtool).
    # Keep the same pinned image used in .github/workflows/ci-cd.yml.
    Write-Section '3/8 — PROMETHEUS CONFIGURATION AND RULES'
    $promDir = Join-Path $root 'monitoring\prometheus'
    $promConfig = Join-Path $promDir 'prometheus.yml'
    $promRules = Join-Path $promDir 'alerts.yml'
    $kubePromRule = Join-Path $promDir 'prometheusrule.yaml'
    foreach ($required in @($promConfig, $promRules, $kubePromRule)) {
        if (-not (Test-Path -LiteralPath $required -PathType Leaf)) {
            throw "Required Prometheus validation input is missing: $required"
        }
    }
    $promDirDocker = $promDir.Replace('\', '/')
    Write-Host "Using official Prometheus validation image: $PrometheusToolImage"
    Invoke-Native $docker @(
        'run','--rm','--entrypoint','/bin/promtool',
        '-v',"${promDirDocker}:/etc/prometheus:ro",
        $PrometheusToolImage,'check','config','/etc/prometheus/prometheus.yml'
    ) 'Prometheus promtool check config'
    Invoke-Native $docker @(
        'run','--rm','--entrypoint','/bin/promtool',
        '-v',"${promDirDocker}:/etc/prometheus:ro",
        $PrometheusToolImage,'check','rules','/etc/prometheus/alerts.yml'
    ) 'Prometheus promtool check standalone rules'

    # Validate the Kubernetes PrometheusRule CRD using the same PyYAML test image
    # and promtool image used by CI. This mirrors the repository workflow.
    $extractScript = @'
from pathlib import Path
import yaml
source = Path("monitoring/prometheus/prometheusrule.yaml")
document = yaml.safe_load(source.read_text(encoding="utf-8"))
assert document["apiVersion"] == "monitoring.coreos.com/v1"
assert document["kind"] == "PrometheusRule"
groups = document["spec"]["groups"]
assert groups, "PrometheusRule contains no groups"
print(yaml.safe_dump({"groups": groups}, sort_keys=False), end="")
'@
    $groupsOutput = & $docker run --rm `
        -v "${rootDocker}:/workspace:ro" `
        -w /workspace `
        $TestRunnerImage python -c $extractScript
    $extractExit = $LASTEXITCODE
    if ($extractExit -ne 0) {
        throw "Could not extract Kubernetes PrometheusRule groups (exit $extractExit)."
    }
    $kubeRulesPath = Join-Path $resultDir 'kubernetes-alerts.yml'
    $kubeRulesText = (($groupsOutput -join "`n").TrimEnd() + "`n")
    [IO.File]::WriteAllText($kubeRulesPath, $kubeRulesText, [Text.UTF8Encoding]::new($false))
    $kubeRulesDocker = $kubeRulesPath.Replace('\', '/')
    Invoke-Native $docker @(
        'run','--rm','--entrypoint','/bin/promtool',
        '-v',"${kubeRulesDocker}:/etc/prometheus/kubernetes-alerts.yml:ro",
        $PrometheusToolImage,'check','rules','/etc/prometheus/kubernetes-alerts.yml'
    ) 'Prometheus promtool check Kubernetes PrometheusRule'

    # 4. Terraform static validation. No apply/provisioning is performed.
    Write-Section '4/8 — TERRAFORM FORMAT / INIT / VALIDATE (NO APPLY)'
    $infra = Join-Path $root 'infrastructure'
    if (-not (Test-Path (Join-Path $infra 'environments\staging')) -or
        -not (Test-Path (Join-Path $infra 'environments\production'))) {
        throw 'Terraform staging/production environment folders were not found.'
    }
    $tfImage = $TerraformImage
    $infraDockerPath = $infra
    Invoke-Native $docker @(
        'run','--rm','--entrypoint','sh',
        '-v',"${infraDockerPath}:/infra",'-w','/infra',$tfImage,
        '-c',
        'set -eu; terraform fmt -check -recursive; terraform -chdir=environments/staging init -backend=false -input=false -lockfile=readonly; terraform -chdir=environments/staging validate; terraform -chdir=environments/production init -backend=false -input=false -lockfile=readonly; terraform -chdir=environments/production validate'
    ) 'Terraform staging/production validation (no apply)'

    # 5. Trivy config scan through the official pinned Trivy container.
    # This is reproducible with Docker Desktop; no local trivy.exe is required.
    Write-Section '5/8 — TRIVY CONFIG SCAN (BLOCKING HIGH/CRITICAL; DOCKER IMAGE)'
    Write-Host "Using official Trivy container: $TrivyImage"
    Invoke-Native $docker @('run','--rm',$TrivyImage,'--version') 'Trivy container version'
    foreach ($scanPath in @('deployment','monitoring','infrastructure','.github/workflows')) {
        if (-not (Test-Path (Join-Path $root $scanPath))) {
            throw "Trivy config path missing: $scanPath"
        }
        $containerPath = '/workspace/' + $scanPath.Replace('\', '/')
        Invoke-TrivyContainer -TrivyArguments @(
            'config','--severity','HIGH,CRITICAL','--exit-code','1',
            '--skip-dirs','.git,.venv,.terraform,patch,artifacts',
            $containerPath
        ) -Label "Trivy config: $scanPath"
    }

    # 6. Scan the same three local production image roles as CI. The official
    # Trivy container reads Docker Desktop images through the mounted engine socket.
    Write-Section '6/8 — TRIVY PRODUCTION IMAGE SCANS (BLOCKING HIGH/CRITICAL; DOCKER IMAGE)'
    $requiredImages = @('credit-api:v3','credit-frontend:v1')
    foreach ($image in $requiredImages) {
        & $docker image inspect $image *> $null
        if ($LASTEXITCODE -ne 0) {
            throw "Required deployed production image is missing locally: $image"
        }
    }
    # Build the trainer from the tracked production Dockerfile so a mentor
    # can reproduce its scan from a clean checkout without guessing a local tag.
    $trainerImage = 'credit-scoring-trainer:release-gate'
    Invoke-Native $docker @(
        'build','--file',(Join-Path $root 'deployment\docker\Dockerfile.trainer'),
        '--tag',$trainerImage,$root
    ) 'Build reproducible trainer production image for security scan'
    $imagesToScan = @($requiredImages + @($trainerImage)) | Select-Object -Unique
    foreach ($image in $imagesToScan) {
        Invoke-TrivyContainer -TrivyArguments @(
            'image','--scanners','vuln','--severity','HIGH,CRITICAL',
            '--exit-code','1','--ignore-unfixed','--vuln-type','os,library',
            '--ignorefile','/workspace/.trivyignore.yaml',$image
        ) -Label "Trivy image: $image" -NeedsDockerSocket
    }

    # 7. Kubernetes server-side validation and actual rollout checks.
    Write-Section '7/8 — KUBERNETES SERVER-SIDE VALIDATION AND LIVE ROLLOUTS'
    $context = (& $kubectl config current-context | Out-String).Trim()
    if ($context -ne 'docker-desktop') { throw "Expected kubectl context docker-desktop, found '$context'." }
    Invoke-Native $kubectl @('apply','--dry-run=server','-f',(Join-Path $root 'deployment\kubernetes')) 'Kubernetes application manifests server-side dry-run'
    Invoke-Native $kubectl @('apply','--dry-run=server','-k',(Join-Path $root 'monitoring\evidence-exporter')) 'Evidence exporter Kustomize server-side dry-run'
    Invoke-Native $kubectl @('apply','--dry-run=server','-k',(Join-Path $root 'monitoring\grafana')) 'Grafana Kustomize server-side dry-run'
    Invoke-Native $kubectl @('rollout','status','deployment/credit-scoring-api','-n','default','--timeout=120s') 'API deployment rollout'
    Invoke-Native $kubectl @('rollout','status','deployment/credit-scoring-frontend','-n','default','--timeout=120s') 'Frontend deployment rollout'
    Invoke-Native $kubectl @('rollout','status','deployment/mlops-evidence-exporter','-n','monitoring','--timeout=120s') 'Evidence exporter rollout'

    $apiDeployment = (& $kubectl get deployment credit-scoring-api -n default -o json | Out-String) | ConvertFrom-Json
    if ([int]$apiDeployment.status.readyReplicas -lt 2) { throw 'API has fewer than two ready replicas.' }
    $promTarget = (& $kubectl get servicemonitor mlops-evidence-exporter -n monitoring -o name 2>$null | Out-String).Trim()
    if (-not $promTarget) { throw 'Evidence exporter ServiceMonitor is missing.' }
    $dashboardCM = (& $kubectl get configmap credit-scoring-dashboard -n monitoring -o json | Out-String) | ConvertFrom-Json
    $liveDashboard = $dashboardCM.data.'dashboard.json'
    if (-not $liveDashboard) { throw 'Grafana dashboard ConfigMap has no dashboard.json.' }
    $sourceDashboard = [IO.File]::ReadAllText((Join-Path $root 'monitoring\grafana\dashboard.json')) | ConvertFrom-Json
    $clusterDashboard = $liveDashboard | ConvertFrom-Json
    if ($sourceDashboard.uid -ne $clusterDashboard.uid -or $sourceDashboard.title -ne $clusterDashboard.title) {
        throw 'Source Grafana dashboard and live ConfigMap identity differ.'
    }
    Write-Host "[PASS] Kubernetes context=$context; API ready replicas=$($apiDeployment.status.readyReplicas); dashboard UID=$($sourceDashboard.uid)." -ForegroundColor Green

    # 8. Final git hygiene and report. Deliberately no add/commit/push.
    Write-Section '8/8 — FINAL GIT HYGIENE / RELEASE SUMMARY'
    & $git diff --check
    if ($LASTEXITCODE -ne 0) { throw 'Final git diff --check failed.' }
    $status = & $git status --short --untracked-files=all
    $status | Set-Content -LiteralPath (Join-Path $resultDir 'git-status.txt') -Encoding UTF8
    $diffStat = & $git diff --stat
    $diffStat | Set-Content -LiteralPath (Join-Path $resultDir 'git-diff-stat.txt') -Encoding UTF8
    $summary = [ordered]@{
        result = 'PASS'
        repository = $root
        branch = $branch
        origin = $origin
        head_before_commit = $head
        completed_at = (Get-Date).ToString('o')
        commit_performed = $false
        push_performed = $false
        terraform_apply_performed = $false
        artifacts = $resultDir
        trainer_image_scanned = $trainerImage
        trivy_container = $TrivyImage
        prometheus_tool_container = $PrometheusToolImage
        terraform_container = $TerraformImage
        scanned_images = $imagesToScan
        kubernetes_context = $context
        api_ready_replicas = [int]$apiDeployment.status.readyReplicas
        grafana_dashboard_uid = $sourceDashboard.uid
    }
    $summary | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath (Join-Path $resultDir 'release-gate-summary.json') -Encoding UTF8
    Write-Host "`n[PASS] FINAL RELEASE GATE PASSED. No commit or push was performed." -ForegroundColor Green
    Write-Host "Artifacts: $resultDir"
}
catch {
    Write-Host "`n[FAIL] RELEASE GATE FAILED: $($_.Exception.Message)" -ForegroundColor Red
    throw
}
finally {
    Stop-Transcript | Out-Null
}
