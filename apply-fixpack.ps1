$ErrorActionPreference = 'Stop'

$repoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$patchRoot = Join-Path $repoRoot 'patch'
if (-not (Test-Path (Join-Path $repoRoot '.git'))) {
    throw "Run this script from the extracted fix pack placed at the repository root. .git was not found in: $repoRoot"
}
if (-not (Test-Path $patchRoot)) {
    throw "Patch directory was not found: $patchRoot"
}

$workflowPath = Join-Path $repoRoot '.github\workflows\ci-cd.yml'
if (-not (Test-Path $workflowPath)) {
    throw "Expected CI workflow was not found: $workflowPath"
}
$workflowContent = [System.IO.File]::ReadAllText($workflowPath)
$workflowAnchor = '  deploy-staging:'
if (-not $workflowContent.Contains($workflowAnchor)) {
    throw 'CI workflow deploy-staging anchor was not found; no files have been changed.'
}

$dummySecret = Join-Path $repoRoot 'deployment\kubernetes\secret.yaml'
$removeSecretManifest = $false
if (Test-Path $dummySecret) {
    $secretContent = [System.IO.File]::ReadAllText($dummySecret)
    $isKnownDummyS3 = $secretContent -match 'dummy-s3-access-key' -and $secretContent -match 'dummy-s3-secret-key'
    $isApiKeySecret = $secretContent -match '(?m)^\s*name:\s*scoring-api-secrets\s*$' -and $secretContent -match '(?m)^\s*API_KEY:'
    if ($isKnownDummyS3 -or $isApiKeySecret) {
        $removeSecretManifest = $true
    }
    else {
        throw 'deployment/kubernetes/secret.yaml is neither the known dummy S3 Secret nor the scoring-api-secrets manifest. Move/provision it outside the apply directory first; no files have been changed.'
    }
}

$relativeFiles = @(
    '.dockerignore',
    'deployment\docker\Dockerfile.trainer',
    'deployment\docker\Dockerfile.trainer.dockerignore',
    'deployment\docker\Dockerfile.airflow.dockerignore',
    'deployment\docker\Dockerfile.airflow',
    'deployment\airflow\rbac.yaml',
    'deployment\airflow\README.md',
    'deployment\examples\scoring-api-secrets.yaml.example',
    'deployment\examples\scoring-s3-credentials.yaml.example',
    'deployment\kubernetes\deployment.yaml',
    'deployment\kubernetes\configmap.yaml',
    'requirements-trainer.txt',
    'requirements-airflow.txt',
    'monitoring\airflow_drift.py',
    'scripts\orchestration\dag_tasks.py',
    'scripts\orchestration\retraining_dag.py',
    'scripts\orchestration\publish_dvc_state.py',
    'scripts\model_training\package_release.py',
    'tests\test_orchestration_runtime.py'
)

# Validate every source before touching the working tree, so an incomplete archive cannot partially apply.
foreach ($relative in $relativeFiles) {
    $source = Join-Path $patchRoot $relative
    if (-not (Test-Path $source)) {
        throw "Fix pack is incomplete; missing source file: $source. No project files have been changed."
    }
}

$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$backupRoot = Join-Path $repoRoot ".mlops-fix-backup\$stamp"
New-Item -ItemType Directory -Path $backupRoot -Force | Out-Null

foreach ($relative in $relativeFiles) {
    $source = Join-Path $patchRoot $relative
    $destination = Join-Path $repoRoot $relative
    $destinationDir = Split-Path -Parent $destination
    New-Item -ItemType Directory -Path $destinationDir -Force | Out-Null

    if (Test-Path $destination) {
        $backup = Join-Path $backupRoot $relative
        New-Item -ItemType Directory -Path (Split-Path -Parent $backup) -Force | Out-Null
        Copy-Item -LiteralPath $destination -Destination $backup -Force
    }

    Copy-Item -LiteralPath $source -Destination $destination -Force
    Write-Host "Updated: $relative"
}

# Scan the exact Trainer image already pushed to GHCR by the existing build step.
# This avoids a second build and keeps the scan tied to github.sha.
if ($workflowContent -notmatch 'Trivy Security Gate - Model Trainer') {
    $workflowBackup = Join-Path $backupRoot '.github\workflows\ci-cd.yml'
    New-Item -ItemType Directory -Path (Split-Path -Parent $workflowBackup) -Force | Out-Null
    Copy-Item -LiteralPath $workflowPath -Destination $workflowBackup -Force

    $trainerScan = @'
      - name: Trivy Security Gate - Model Trainer (blocks on HIGH/CRITICAL)
        if: github.event_name != 'pull_request'
        uses: aquasecurity/trivy-action@v0.36.0
        with:
          image-ref: ${{ env.REGISTRY }}/${{ env.TRAINER_IMAGE }}:${{ github.sha }}
          format: "table"
          exit-code: "1"
          ignore-unfixed: true
          vuln-type: "os,library"
          severity: "HIGH,CRITICAL"
'@
    $workflowContent = $workflowContent.Replace($workflowAnchor, $trainerScan + $workflowAnchor)
    [System.IO.File]::WriteAllText($workflowPath, $workflowContent, [System.Text.UTF8Encoding]::new($false))
    Write-Host 'Added blocking Trivy scan for the already-published Trainer SHA image.'
}

# Preserve a checked-in application Secret in the backup, then remove it from
# the Kubernetes apply directory. Production credentials are provisioned out-of-band.
if ($removeSecretManifest -and (Test-Path $dummySecret)) {
    $backup = Join-Path $backupRoot 'deployment\kubernetes\secret.yaml'
    New-Item -ItemType Directory -Path (Split-Path -Parent $backup) -Force | Out-Null
    Copy-Item -LiteralPath $dummySecret -Destination $backup -Force
    Remove-Item -LiteralPath $dummySecret -Force
    Write-Host 'Moved the checked-in placeholder/API Secret manifest to the timestamped backup.'
}

Write-Host ''
Write-Host "Fix pack applied. Backups: $backupRoot" -ForegroundColor Green
Write-Host 'No Git commands, DVC remote commands, commits, resets, or clean operations were run.'
