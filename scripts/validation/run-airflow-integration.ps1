[CmdletBinding()]
param(
    [string]$ProjectRoot = (Split-Path -Parent (Split-Path -Parent $PSScriptRoot)),
    [string]$Namespace = 'mlops-airflow-test',
    [string]$SeaweedImage = 'chrislusf/seaweedfs@sha256:99e4fa17c0e5e449e75faa67957a6216b4c342f9c5ab868474c25d5f028c3aef',
    [string]$AirflowImage = 'credit-scoring-airflow:integration',
    [string]$TrainerImage = 'credit-scoring-trainer:airflow-integration',
    [string]$ApiImage = 'credit-api:v3',
    [switch]$SkipImageBuild,
    [switch]$CleanupAfterRun
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

function Invoke-Native {
    param(
        [Parameter(Mandatory = $true)][string]$FilePath,
        [Parameter(Mandatory = $true)][string[]]$Arguments,
        [Parameter(Mandatory = $true)][string]$Label
    )
    Write-Host "`n>>> $Label" -ForegroundColor Cyan
    & $FilePath @Arguments
    $code = $LASTEXITCODE
    if ($code -ne 0) { throw "$Label failed with exit code $code." }
}

function Invoke-KubectlText {
    param([string[]]$Arguments, [string]$Label)
    Write-Host "`n>>> $Label" -ForegroundColor Cyan
    $output = & kubectl @Arguments 2>&1
    $code = $LASTEXITCODE
    if ($code -ne 0) { throw "$Label failed: $($output -join "`n")" }
    return ($output -join "`n")
}

function New-IntegrationSecretValue {
    $bytes = New-Object byte[] 36
    $generator = [Security.Cryptography.RandomNumberGenerator]::Create()
    try { $generator.GetBytes($bytes) } finally { $generator.Dispose() }
    return [Convert]::ToBase64String($bytes).TrimEnd('=').Replace('+', '-').Replace('/', '_')
}

function ConvertFrom-AirflowJson {
    param([Parameter(Mandatory = $true)][string]$Text)
    $lines = $Text -split "`r?`n"
    $start = -1
    for ($index = 0; $index -lt $lines.Count; $index++) {
        $candidate = $lines[$index].TrimStart()
        if ($candidate.StartsWith('[') -or $candidate.StartsWith('{')) {
            $start = $index
            break
        }
    }
    if ($start -lt 0) { throw "Airflow CLI output did not contain JSON: $Text" }
    $jsonText = ($lines[$start..($lines.Count - 1)] -join "`n").Trim()
    return ($jsonText | ConvertFrom-Json -ErrorAction Stop)
}

function ConvertFrom-JsonLine {
    param([Parameter(Mandatory = $true)][string]$Text)
    foreach ($line in ($Text -split "`r?`n")) {
        $candidate = $line.Trim()
        if ($candidate.StartsWith('{')) {
            try { return ($candidate | ConvertFrom-Json -ErrorAction Stop) } catch { }
        }
    }
    throw "Command output did not contain a complete JSON object: $Text"
}

function Wait-Deployment {
    param([string]$Name, [int]$TimeoutSeconds = 600)
    Invoke-Native kubectl @('rollout', 'status', "deployment/$Name", '-n', $Namespace, "--timeout=${TimeoutSeconds}s") "Wait for $Name rollout"
}

$ProjectRoot = [IO.Path]::GetFullPath($ProjectRoot)
$gitMarker = Join-Path $ProjectRoot '.git'
if (-not (Test-Path -LiteralPath $gitMarker)) {
    throw "ProjectRoot is not a Git repository: $ProjectRoot"
}
# Git linked worktrees store a .git text file pointing to the common Git dir;
# normal clones and primary worktrees store .git as a directory. Accept both,
# then ask Git itself to confirm that ProjectRoot is the repository root.
$resolvedGitRoot = (& git -C $ProjectRoot rev-parse --show-toplevel 2>&1 | Out-String).Trim()
if ($LASTEXITCODE -ne 0 -or [IO.Path]::GetFullPath($resolvedGitRoot) -ne $ProjectRoot) {
    throw "Git could not resolve ProjectRoot as the repository root: $ProjectRoot"
}
Set-Location -LiteralPath $ProjectRoot

$branch = (& git branch --show-current | Out-String).Trim()
$head = (& git rev-parse HEAD | Out-String).Trim()
$status = @(& git status --porcelain --untracked-files=all)
if ($LASTEXITCODE -ne 0) { throw 'Could not inspect Git working-tree state.' }
if ($status.Count -gt 0) {
    git status --short --untracked-files=all
    throw 'The integration profile requires a clean committed source tree.'
}
if ($Namespace -eq 'production' -or $Namespace -notmatch '^[a-z0-9]([-a-z0-9]*[a-z0-9])?$') {
    throw "Refusing an unsafe Kubernetes namespace: $Namespace"
}
if ($Namespace -ne 'mlops-airflow-test') {
    throw "This isolated profile is pinned to mlops-airflow-test; refusing namespace '$Namespace'."
}

$manifestRoot = Join-Path $ProjectRoot 'deployment/airflow/integration'
$requiredFiles = @(
    'namespace-rbac.yaml', 'seaweedfs.yaml', 'airflow.yaml', 'api.yaml', 'seed-baseline-job.yaml'
)
foreach ($file in $requiredFiles) {
    if (-not (Test-Path -LiteralPath (Join-Path $manifestRoot $file) -PathType Leaf)) {
        throw "Required integration manifest is missing: $file"
    }
}

$context = (& kubectl config current-context | Out-String).Trim()
if ($LASTEXITCODE -ne 0 -or $context -ne 'docker-desktop') {
    throw "Expected kubectl context docker-desktop; found '$context'. No resources were applied."
}

$apiReady = (& kubectl get --raw='/readyz' 2>&1 | Out-String).Trim()
if ($LASTEXITCODE -ne 0 -or $apiReady -ne 'ok') {
    throw "Kubernetes API server is not ready: $apiReady. No resources were applied."
}
$controllerReady = (& kubectl get pod kube-controller-manager-desktop-control-plane -n kube-system -o jsonpath='{.status.containerStatuses[0].ready}' 2>&1 | Out-String).Trim()
if ($LASTEXITCODE -ne 0 -or $controllerReady -ne 'true') {
    throw "Kubernetes controller manager is not Ready (current status: '$controllerReady'). Restore the Docker Desktop Kubernetes control plane before retrying. No resources were applied."
}

Write-Host "`n============================================================" -ForegroundColor Cyan
Write-Host 'ISOLATED AIRFLOW / KUBERNETES INTEGRATION RUN' -ForegroundColor Cyan
Write-Host '============================================================' -ForegroundColor Cyan
Write-Host "Repository: $ProjectRoot"
Write-Host "Branch:     $branch"
Write-Host "HEAD:       $head"
Write-Host "Context:    $context"
Write-Host "Namespace:  $Namespace"
Write-Host 'Scope:      new test namespace only; production resources are not touched.'

$docker = (Get-Command docker -ErrorAction Stop).Source
$kubectl = (Get-Command kubectl -ErrorAction Stop).Source
$accessKey = New-IntegrationSecretValue
$secretKey = New-IntegrationSecretValue
$timestamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$runSuffix = Get-Date -Format 'yyyyMMddHHmmss'
$bucket = "credit-scoring-airflow-integration-$runSuffix"
$endpoint = "http://seaweedfs.$Namespace.svc.cluster.local:8333"
$runId = "airflow-integration-$runSuffix"
$evidenceRoot = Join-Path $ProjectRoot 'artifacts/test-results/airflow-integration'
New-Item -ItemType Directory -Path $evidenceRoot -Force | Out-Null
$evidenceDir = Join-Path $evidenceRoot $timestamp
New-Item -ItemType Directory -Path $evidenceDir -Force | Out-Null

try {
    Write-Host "`n[1/10] Build isolated runtime images..." -ForegroundColor Cyan
    if (-not $SkipImageBuild) {
        Invoke-Native $docker @(
            'build', '--progress=plain', '--file', 'deployment/docker/Dockerfile.airflow.integration',
            '--tag', $AirflowImage, '.'
        ) 'Build Airflow 3.4.1 integration runtime'
        Invoke-Native $docker @(
            'build', '--progress=plain', '--file', 'deployment/docker/Dockerfile.trainer',
            '--tag', $TrainerImage, '.'
        ) 'Build CPU-only Trainer integration runtime'
    }
    Invoke-Native $docker @('image', 'inspect', '--format={{.Id}}', $AirflowImage) 'Verify Airflow image exists'
    Invoke-Native $docker @('image', 'inspect', '--format={{.Id}}', $TrainerImage) 'Verify Trainer image exists'
    Invoke-Native $docker @('image', 'inspect', '--format={{.Id}}', $ApiImage) 'Verify API image exists'
    Invoke-Native $docker @('pull', $SeaweedImage) 'Pull pinned SeaweedFS release'

    Write-Host "`n[2/10] Create isolated namespace, quota and RBAC..." -ForegroundColor Cyan
    Invoke-Native $kubectl @('apply', '-f', (Join-Path $manifestRoot 'namespace-rbac.yaml')) 'Apply isolated namespace and least-privilege RBAC'

    Write-Host "`n[3/10] Create ephemeral S3 credentials without printing them..." -ForegroundColor Cyan
    $secretData = @{}
    foreach ($entry in @{
        S3_ACCESS_KEY = $accessKey
        S3_SECRET_KEY = $secretKey
        AWS_ACCESS_KEY_ID = $accessKey
        AWS_SECRET_ACCESS_KEY = $secretKey
        S3_BUCKET = $bucket
        S3_ENDPOINT_URL = $endpoint
        AWS_DEFAULT_REGION = 'us-east-1'
    }.GetEnumerator()) {
        $secretData[$entry.Key] = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes([string]$entry.Value))
    }
    $secretManifest = @{
        apiVersion = 'v1'
        kind = 'Secret'
        metadata = @{ name = 'scoring-s3-credentials'; namespace = $Namespace }
        type = 'Opaque'
        data = $secretData
    }
    $secretJson = ConvertTo-Json -InputObject $secretManifest -Depth 10 -Compress
    $secretJson | & $kubectl apply -f -
    if ($LASTEXITCODE -ne 0) { throw 'Could not apply the isolated S3 Kubernetes Secret.' }

    $s3Identity = @{
        identities = @(
            @{
                name = 'airflow-integration'
                credentials = @(@{ accessKey = $accessKey; secretKey = $secretKey })
                actions = @("Read:$bucket", "Write:$bucket", "List:$bucket", "Tagging:$bucket")
            }
        )
    }
    $s3ConfigManifest = @{
        apiVersion = 'v1'
        kind = 'Secret'
        metadata = @{ name = 'seaweedfs-s3-config'; namespace = $Namespace }
        type = 'Opaque'
        stringData = @{ 's3.json' = (ConvertTo-Json -InputObject $s3Identity -Depth 10 -Compress) }
    }
    $s3ConfigJson = ConvertTo-Json -InputObject $s3ConfigManifest -Depth 12 -Compress
    $s3ConfigJson | & $kubectl apply -f -
    if ($LASTEXITCODE -ne 0) { throw 'Could not apply the bucket-scoped SeaweedFS S3 identity Secret.' }

    Write-Host "`n[4/10] Start SeaweedFS S3 storage..." -ForegroundColor Cyan
    Invoke-Native $kubectl @('apply', '-f', (Join-Path $manifestRoot 'seaweedfs.yaml')) 'Apply SeaweedFS S3 deployment'
    Invoke-Native $kubectl @('rollout', 'restart', 'deployment/seaweedfs', '-n', $Namespace) 'Reload SeaweedFS credentials'
    Invoke-Native $kubectl @('rollout', 'status', 'deployment/seaweedfs', '-n', $Namespace, '--timeout=300s') 'Wait for SeaweedFS'
    $probeName = 'seaweedfs-s3-probe-' + (Get-Date -Format 'HHmmss')
    $probeOverrides = @{
        apiVersion = 'v1'
        spec = @{
            containers = @(
                @{
                    name = $probeName
                    resources = @{
                        requests = @{ cpu = '25m'; memory = '32Mi' }
                        limits = @{ cpu = '100m'; memory = '128Mi' }
                    }
                }
            )
        }
    } | ConvertTo-Json -Depth 10 -Compress
    $s3Probe = Invoke-KubectlText @(
        'run', $probeName, '-n', $Namespace, '--rm', '-i', '--restart=Never', '--image', $TrainerImage,
        '--override-type=strategic', '--overrides', $probeOverrides, '--env', "S3_ENDPOINT_URL=$endpoint", '--command', '--',
        'python', '-c', "import os,socket,urllib.parse; u=urllib.parse.urlparse(os.environ['S3_ENDPOINT_URL']); s=socket.create_connection((u.hostname,u.port),timeout=10); s.close(); print('SEAWEEDFS_S3_TCP_READY')"
    ) 'Probe local S3 endpoint'
    if ($s3Probe -notmatch 'SEAWEEDFS_S3_TCP_READY') {
        throw 'The namespace-local SeaweedFS TCP probe did not emit its success marker.'
    }

    Write-Host "`n[5/10] Start Airflow standalone scheduler, DAG processor and API server..." -ForegroundColor Cyan
    Invoke-Native $kubectl @('apply', '-f', (Join-Path $manifestRoot 'airflow.yaml')) 'Apply isolated Airflow runtime'
    Invoke-Native $kubectl @('set', 'env', 'deployment/airflow', '-n', $Namespace, "S3_BUCKET=$bucket") 'Set run-specific isolated S3 bucket'
    Invoke-Native $kubectl @('rollout', 'restart', 'deployment/airflow', '-n', $Namespace) 'Restart Airflow with current image and generated test credentials'
    Wait-Deployment -Name 'airflow' -TimeoutSeconds 900
    $dagImport = Invoke-KubectlText @('exec', '-n', $Namespace, 'deployment/airflow', '--', 'airflow', 'dags', 'list-import-errors', '--local', '-o', 'json') 'Check Airflow DAG import errors'
    $dagImport | Set-Content -LiteralPath (Join-Path $evidenceDir 'dag-import-errors.json') -Encoding utf8
    try { $importErrorRows = @(ConvertFrom-AirflowJson -Text $dagImport) }
    catch { throw "Airflow DAG import error output was not valid JSON: $dagImport" }
    if ($importErrorRows.Count -gt 0) {
        throw "Airflow reports DAG import errors: $dagImport"
    }
    $dagValidation = Invoke-KubectlText @(
        'exec', '-n', $Namespace, 'deployment/airflow', '--',
        'python', 'scripts/validation/validate_airflow_dag.py'
    ) 'Validate the live Airflow manual-only integration profile'
    $dagValidation | Set-Content -LiteralPath (Join-Path $evidenceDir 'dag-validation.log') -Encoding utf8
    Invoke-KubectlText @(
        'exec', '-n', $Namespace, 'deployment/airflow', '--', 'airflow', 'dags', 'pause',
        'credit_scoring_retraining', '-y'
    ) 'Pause the manual-only integration DAG while the baseline and API are seeded'

    Write-Host "`n[6/10] Seed baseline model and DVC cache into the isolated S3 bucket..." -ForegroundColor Cyan
    Invoke-Native $kubectl @('delete', 'job', 'airflow-integration-seed', '-n', $Namespace, '--ignore-not-found=true', '--wait=true') 'Remove previous baseline seed job if present'
    Invoke-Native $kubectl @('apply', '-f', (Join-Path $manifestRoot 'seed-baseline-job.yaml')) 'Start isolated Trainer baseline job'
    Invoke-Native $kubectl @('wait', '--for=condition=complete', 'job/airflow-integration-seed', '-n', $Namespace, '--timeout=900s') 'Wait for initial model training and S3 upload'
    $seedLogs = Invoke-KubectlText @('logs', 'job/airflow-integration-seed', '-n', $Namespace) 'Read baseline seed evidence'
    $seedLogs | Set-Content -LiteralPath (Join-Path $evidenceDir 'baseline-seed.log') -Encoding utf8
    $manifestLine = [regex]::Matches($seedLogs, '(?m)^INTEGRATION_BASELINE_MANIFEST=(\{.*\})\s*$') | Select-Object -Last 1
    if (-not $manifestLine) { throw 'Baseline seed job did not emit its model manifest evidence.' }
    $baseline = $manifestLine.Groups[1].Value | ConvertFrom-Json
    if (-not $baseline.model_version -or -not $baseline.artifact_uri -or -not $baseline.model_sha256) {
        throw 'Baseline model manifest is incomplete.'
    }
    $baseline | ConvertTo-Json -Depth 10 | Set-Content -LiteralPath (Join-Path $evidenceDir 'baseline-manifest.json') -Encoding utf8
    # Completed Pods still count against ResourceQuota; the immutable model and
    # DVC state are already persisted in S3, so remove only the one-shot seed Job.
    Invoke-Native $kubectl @(
        'delete', 'job', 'airflow-integration-seed', '-n', $Namespace, '--wait=true'
    ) 'Remove completed baseline seed Job and release test namespace quota'

    Write-Host "`n[7/10] Deploy isolated API using the baseline model..." -ForegroundColor Cyan
    $configMapArgs = @(
        'create', 'configmap', 'scoring-api-config', '-n', $Namespace,
        "--from-literal=MODEL_VERSION=$($baseline.model_version)",
        "--from-literal=MODEL_URI=$($baseline.artifact_uri)",
        "--from-literal=MODEL_SHA256=$($baseline.model_sha256)",
        '--from-literal=MODEL_PATH=/shared/models/model_quantized.onnx',
        '--from-literal=CANDIDATE_MODEL_PATH=/shared/models/model.onnx',
        '--from-literal=SCALER_PATH=/shared/models/scaler.pkl',
        '--from-literal=METRICS_PATH=/shared/models/metrics.json',
        '--from-literal=AB_TEST_SPLIT=0.2',
        '--from-literal=LOG_LEVEL=info',
        '--from-literal=ENVIRONMENT=integration-test',
        "--from-literal=S3_ENDPOINT_URL=$endpoint",
        '--from-literal=AWS_DEFAULT_REGION=us-east-1',
        '--dry-run=client', '-o', 'yaml'
    )
    $configMapYaml = & $kubectl @configMapArgs
    if ($LASTEXITCODE -ne 0) { throw 'Could not generate isolated API ConfigMap.' }
    $configMapYaml | & $kubectl apply -f -
    if ($LASTEXITCODE -ne 0) { throw 'Could not apply isolated API ConfigMap.' }
    Invoke-Native $kubectl @('apply', '-f', (Join-Path $manifestRoot 'api.yaml')) 'Apply isolated scoring API'
    Invoke-Native $kubectl @('rollout', 'restart', 'deployment/credit-scoring-api', '-n', $Namespace) 'Restart isolated API with the baseline model manifest'
    Wait-Deployment -Name 'credit-scoring-api' -TimeoutSeconds 300

    Write-Host "`n[8/10] Enable the manual-only DAG and trigger exactly one run..." -ForegroundColor Cyan
    Invoke-KubectlText @(
        'exec', '-n', $Namespace, 'deployment/airflow', '--', 'airflow', 'dags', 'unpause',
        'credit_scoring_retraining', '-y'
    ) 'Unpause the manual-only integration DAG'
    $triggerOutput = Invoke-KubectlText @(
        'exec', '-n', $Namespace, 'deployment/airflow', '--', 'airflow', 'dags', 'trigger',
        'credit_scoring_retraining', '-r', $runId, '-o', 'json'
    ) 'Trigger Airflow integration DAG run'
    $triggerOutput | Set-Content -LiteralPath (Join-Path $evidenceDir 'dag-trigger.txt') -Encoding utf8

    Write-Host "`n[9/10] Wait for every real Airflow task instance..." -ForegroundColor Cyan
    $deadline = (Get-Date).AddMinutes(20)
    $finalStates = $null
    while ((Get-Date) -lt $deadline) {
        Start-Sleep -Seconds 10
        $stateOutput = & $kubectl exec -n $Namespace deployment/airflow -- airflow tasks states-for-dag-run credit_scoring_retraining $runId -o json 2>&1
        $stateExit = $LASTEXITCODE
        if ($stateExit -ne 0) { continue }
        $stateText = $stateOutput -join "`n"
        $stateText | Set-Content -LiteralPath (Join-Path $evidenceDir 'task-states-latest.json') -Encoding utf8
        try { $stateJson = ConvertFrom-AirflowJson -Text $stateText } catch { continue }
        $taskRows = @($stateJson)
        $states = @($taskRows | ForEach-Object { [string]($_.state) } | Where-Object { $_ })
        if ($states.Count -ge 6 -and ($states | Where-Object { $_ -in @('failed', 'upstream_failed') }).Count -gt 0) {
            $finalStates = $stateJson
            break
        }
        if ($states.Count -ge 6 -and ($states | Where-Object { $_ -ne 'success' }).Count -eq 0) {
            $finalStates = $stateJson
            break
        }
    }
    if ($null -eq $finalStates) {
        $logs = & $kubectl logs -n $Namespace deployment/airflow --all-containers=true --tail=500 2>&1
        $logs | Set-Content -LiteralPath (Join-Path $evidenceDir 'airflow-timeout.log') -Encoding utf8
        throw 'Airflow DAG did not reach a terminal state within 20 minutes. Inspect the saved task state and scheduler logs.'
    }
    $finalStates | ConvertTo-Json -Depth 20 | Set-Content -LiteralPath (Join-Path $evidenceDir 'task-states-final.json') -Encoding utf8
    $runOutput = Invoke-KubectlText @('exec', '-n', $Namespace, 'deployment/airflow', '--', 'airflow', 'dags', 'list-runs', 'credit_scoring_retraining', '--limit', '5', '-o', 'json') 'Export Airflow DagRun evidence'
    $runOutput | Set-Content -LiteralPath (Join-Path $evidenceDir 'dag-runs.json') -Encoding utf8
    if (($finalStates | Where-Object { $_.state -ne 'success' }).Count -gt 0) {
        $logs = & $kubectl logs -n $Namespace deployment/airflow --all-containers=true --tail=700 2>&1
        $logs | Set-Content -LiteralPath (Join-Path $evidenceDir 'airflow-failed-run.log') -Encoding utf8
        throw 'One or more Airflow task instances did not succeed. The integration environment is retained for diagnosis.'
    }

    Write-Host "`n[10/10] Verify sandbox API and save run evidence..." -ForegroundColor Cyan
    $healthProbeName = 'airflow-integration-health-check-' + (Get-Date -Format 'HHmmss')
    $healthProbeOverrides = @{
        apiVersion = 'v1'
        spec = @{
            containers = @(
                @{
                    name = $healthProbeName
                    resources = @{
                        requests = @{ cpu = '25m'; memory = '32Mi' }
                        limits = @{ cpu = '100m'; memory = '128Mi' }
                    }
                }
            )
        }
    } | ConvertTo-Json -Depth 10 -Compress
    $health = Invoke-KubectlText @(
        'run', $healthProbeName, '-n', $Namespace, '--rm', '-i', '--restart=Never', '--image', $TrainerImage,
        '--override-type=strategic', '--overrides', $healthProbeOverrides, '--command', '--', 'python', '-c',
        "import urllib.request; print(urllib.request.urlopen('http://credit-scoring-service.$Namespace.svc.cluster.local/health',timeout=15).read().decode())"
    ) 'Read isolated API health endpoint'
    $health | Set-Content -LiteralPath (Join-Path $evidenceDir 'api-health.json') -Encoding utf8
    $healthJson = ConvertFrom-JsonLine -Text $health
    $registryScript = "import boto3,os,json; s=boto3.client('s3',endpoint_url=os.environ['S3_ENDPOINT_URL'],region_name=os.getenv('AWS_DEFAULT_REGION','us-east-1'),aws_access_key_id=os.environ['S3_ACCESS_KEY'],aws_secret_access_key=os.environ['S3_SECRET_KEY']); o=s.get_object(Bucket=os.environ['S3_BUCKET'],Key='models/registry.json'); r=json.loads(o['Body'].read()); actual={'champion_version':r['champion']['version'],'sha256':r['champion']['sha256'],'history_count':len(r.get('history',[]))}; print(json.dumps(actual)); assert actual['champion_version']=='$($healthJson.model_version)'; assert actual['sha256']=='$($healthJson.model_sha256)'"
    $registryProbe = Invoke-KubectlText @('exec', '-n', $Namespace, 'deployment/airflow', '--', 'python', '-c', $registryScript) 'Verify the isolated S3 Champion registry'
    $registryProbe | Set-Content -LiteralPath (Join-Path $evidenceDir 'champion-registry.json') -Encoding utf8

    if ($healthJson.status -ne 'ok' -or $healthJson.model_version -eq $baseline.model_version -or $healthJson.model_sha256 -eq $baseline.model_sha256) {
        throw 'The sandbox API did not switch from the baseline to the newly promoted model.'
    }
    Invoke-KubectlText @(
        'exec', '-n', $Namespace, 'deployment/airflow', '--', 'airflow', 'dags', 'pause',
        'credit_scoring_retraining', '-y'
    ) 'Pause the manual-only DAG after the successful integration run'
    $summary = [ordered]@{
        result = 'PASS'
        generated_at = (Get-Date).ToString('o')
        repository_branch = $branch
        source_commit = $head
        kubernetes_context = $context
        namespace = $Namespace
        dag_id = 'credit_scoring_retraining'
        dag_run_id = $runId
        dag_schedule = 'manual-only'
        baseline_version = $baseline.model_version
        promoted_version = $healthJson.model_version
        promoted_model_sha256 = $healthJson.model_sha256
        task_states_file = 'task-states-final.json'
        production_resources_touched = $false
        evidence_directory = $evidenceDir
    }
    $summary | ConvertTo-Json -Depth 10 | Set-Content -LiteralPath (Join-Path $evidenceDir 'summary.json') -Encoding utf8

    Write-Host "`n[PASS] All six Airflow task instances succeeded." -ForegroundColor Green
    Write-Host "[PASS] Isolated API changed from $($baseline.model_version) to $($healthJson.model_version)." -ForegroundColor Green
    Write-Host "[PASS] Model digest verified by API health endpoint." -ForegroundColor Green
    Write-Host "Evidence: $evidenceDir" -ForegroundColor Green
    Write-Host "Airflow UI (port-forward): kubectl port-forward -n $Namespace svc/airflow 8080:8080" -ForegroundColor Yellow
    Write-Host "Cleanup: kubectl delete namespace $Namespace" -ForegroundColor Yellow

    if ($CleanupAfterRun) {
        Invoke-Native $kubectl @('delete', 'namespace', $Namespace, '--wait=true', '--timeout=180s') 'Remove isolated integration namespace'
    }
}
catch {
    Write-Host "`n[FAIL] $($_.Exception.Message)" -ForegroundColor Red
    Write-Host "The isolated namespace is retained for diagnosis. Remove only with: kubectl delete namespace $Namespace" -ForegroundColor Yellow
    throw
}
