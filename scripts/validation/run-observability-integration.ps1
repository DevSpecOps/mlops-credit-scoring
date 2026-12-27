[CmdletBinding()]
param(
    [string]$ProjectRoot = (Join-Path $PSScriptRoot '..\..'),
    [int]$LokiPort = 13101,
    [int]$GrafanaPort = 13001,
    [int]$AlertmanagerPort = 19093
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$Namespace = 'mlops-observability-test'
$kubectl = (Get-Command kubectl -ErrorAction Stop).Source
$ProjectRoot = [IO.Path]::GetFullPath($ProjectRoot)
$manifest = Join-Path $ProjectRoot 'monitoring/logging/observability-validation.yaml'
if (-not (Test-Path -LiteralPath $manifest -PathType Leaf)) { throw "Manifest not found: $manifest" }

function Invoke-Kubectl {
    param([Parameter(Mandatory = $true)][string[]]$Arguments, [string]$Label = 'kubectl', [switch]$QuietOutput)
    Write-Host ">>> $Label" -ForegroundColor Cyan
    $output = & $script:kubectl @Arguments 2>&1
    $code = $LASTEXITCODE
    if ($code -ne 0) { throw "$Label failed (exit $code): $($output -join "`n")" }
    if ($output -and -not $QuietOutput) { $output | ForEach-Object { Write-Host $_ } }
    return ($output -join "`n")
}

function Wait-Http {
    param([string]$Uri, [int]$TimeoutSeconds = 90)
    $deadline = [DateTime]::UtcNow.AddSeconds($TimeoutSeconds)
    do {
        try {
            $response = Invoke-WebRequest -Uri $Uri -Method Get -TimeoutSec 3 -UseBasicParsing
            if ($response.StatusCode -ge 200 -and $response.StatusCode -lt 500) { return }
        } catch { }
        Start-Sleep -Seconds 2
    } while ([DateTime]::UtcNow -lt $deadline)
    throw "HTTP endpoint did not become ready: $Uri"
}

function Start-PortForward {
    param([string]$Service, [int]$LocalPort, [int]$RemotePort, [string]$LogBase)
    $stdout = "$LogBase.stdout.log"
    $stderr = "$LogBase.stderr.log"
    $forwardArgs = @('port-forward', '-n', $script:Namespace, "svc/$Service", "${LocalPort}:${RemotePort}")
    $process = Start-Process -FilePath $script:kubectl -ArgumentList $forwardArgs -PassThru -NoNewWindow `
        -RedirectStandardOutput $stdout -RedirectStandardError $stderr
    return $process
}

$context = (Invoke-Kubectl -Arguments @('config', 'current-context') -Label 'Verify Kubernetes context').Trim()
if ($context -ne 'docker-desktop') { throw "Expected docker-desktop context, found '$context'. Refusing to modify any other cluster." }

$runStamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$evidenceRoot = Join-Path $ProjectRoot 'artifacts/test-results/observability-validation'
$evidenceDir = Join-Path $evidenceRoot $runStamp
New-Item -ItemType Directory -Path $evidenceDir -Force | Out-Null
$portForwards = New-Object 'System.Collections.Generic.List[System.Diagnostics.Process]'

try {
    # Create or apply the dedicated validation namespace. No application or production namespace is targeted.
    $namespaceYaml = & $kubectl create namespace $Namespace --dry-run=client -o yaml
    if ($LASTEXITCODE -ne 0) { throw 'Could not render the dedicated validation namespace.' }
    $namespaceYaml | & $kubectl apply -f - | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Could not apply the dedicated validation namespace.' }

    # Create a random admin credential only when the isolated validation Secret is absent.
    $null = & $kubectl get secret grafana-loki-validation-admin -n $Namespace -o name 2>$null
    $secretExit = $LASTEXITCODE
    if ($secretExit -ne 0) {
        $bytes = New-Object byte[] 36
        $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
        try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
        $password = [Convert]::ToBase64String($bytes).TrimEnd('=').Replace('+', '-').Replace('/', '_')
        $secret = @{
            apiVersion = 'v1'
            kind = 'Secret'
            metadata = @{ name = 'grafana-loki-validation-admin'; namespace = $Namespace }
            type = 'Opaque'
            data = @{
                'admin-user' = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes('admin'))
                'admin-password' = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($password))
            }
        }
        $secretJson = ConvertTo-Json -InputObject $secret -Depth 10 -Compress
        $secretJson | & $kubectl apply -f - | Out-Null
        if ($LASTEXITCODE -ne 0) { throw 'Could not create the isolated Grafana Secret.' }
        Remove-Variable password, secretJson, secret -ErrorAction SilentlyContinue
        Write-Host '[PASS] Generated isolated Grafana credential without printing or persisting it.' -ForegroundColor Green
    } else {
        Write-Host '[INFO] Reusing the existing isolated Grafana Secret; its value is not displayed.' -ForegroundColor Yellow
    }

    Invoke-Kubectl -Arguments @('apply', '-f', $manifest) -Label 'Apply isolated Loki Ruler and Grafana validation manifests' | Out-Null
    Invoke-Kubectl -Arguments @('rollout', 'restart', 'deployment/loki-ruler-validation', '-n', $Namespace) -Label 'Reload isolated Loki Ruler configuration' | Out-Null
    Invoke-Kubectl -Arguments @('rollout', 'restart', 'deployment/grafana-loki-validation', '-n', $Namespace) -Label 'Reload isolated Grafana provisioning' | Out-Null
    Invoke-Kubectl -Arguments @('rollout', 'status', 'deployment/loki-ruler-validation', '-n', $Namespace, '--timeout=180s') -Label 'Wait for isolated Loki Ruler' | Out-Null
    Invoke-Kubectl -Arguments @('rollout', 'status', 'deployment/grafana-loki-validation', '-n', $Namespace, '--timeout=180s') -Label 'Wait for isolated Grafana' | Out-Null

    $portForwards.Add((Start-PortForward 'loki-ruler-validation' $LokiPort 3100 (Join-Path $evidenceDir 'loki-port-forward')))
    $portForwards.Add((Start-PortForward 'grafana-loki-validation' $GrafanaPort 80 (Join-Path $evidenceDir 'grafana-port-forward')))
    $portForwards.Add((Start-Process -FilePath $kubectl -ArgumentList @('port-forward', '-n', 'monitoring', 'svc/mlops-monitoring-kube-prom-alertmanager', "${AlertmanagerPort}:9093") -PassThru -NoNewWindow `
        -RedirectStandardOutput (Join-Path $evidenceDir 'alertmanager-port-forward.stdout.log') `
        -RedirectStandardError (Join-Path $evidenceDir 'alertmanager-port-forward.stderr.log')))

    $lokiBase = "http://127.0.0.1:$LokiPort"
    $grafanaBase = "http://127.0.0.1:$GrafanaPort"
    $alertmanagerBase = "http://127.0.0.1:$AlertmanagerPort"
    Wait-Http "$lokiBase/ready"
    Wait-Http "$grafanaBase/api/health"
    Wait-Http "$alertmanagerBase/-/healthy"

    # Read the ephemeral Secret into memory only; never print or log its values.
    $secretObject = (Invoke-Kubectl -Arguments @('get', 'secret', 'grafana-loki-validation-admin', '-n', $Namespace, '-o', 'json') -Label 'Read isolated Grafana authentication Secret' -QuietOutput) | ConvertFrom-Json
    $adminUser = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($secretObject.data.'admin-user'))
    $adminPassword = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($secretObject.data.'admin-password'))
    $basic = [Convert]::ToBase64String([Text.Encoding]::ASCII.GetBytes("${adminUser}:${adminPassword}"))
    $headers = @{ Authorization = "Basic $basic" }

    $grafanaHealth = Invoke-RestMethod -Uri "$grafanaBase/api/health" -TimeoutSec 15
    if ($grafanaHealth.database -ne 'ok') { throw 'Isolated Grafana database health check failed.' }
    $datasourceResponse = Invoke-WebRequest -Uri "$grafanaBase/api/datasources" -Headers $headers -TimeoutSec 15 -UseBasicParsing
    $datasources = ConvertFrom-Json -InputObject $datasourceResponse.Content -NoEnumerate
    if ($datasources -isnot [array]) { throw 'Grafana datasource API did not return a JSON array.' }
    $datasourceUids = @($datasources | ForEach-Object { [string]$_.uid })
    foreach ($uid in @('loki-local', 'loki-alert-validation')) {
        if ($datasourceUids -notcontains $uid) { throw "Grafana datasource was not provisioned: $uid" }
    }
    $datasourceSummary = @(
        foreach ($uid in @('loki-local', 'loki-alert-validation')) {
            $source = $datasources | Where-Object { $_.uid -eq $uid } | Select-Object -First 1
            if (-not $source) { throw "Grafana datasource metadata is missing: $uid" }
            [ordered]@{ name = [string]$source.name; uid = [string]$source.uid; type = [string]$source.type; url = [string]$source.url }
        }
    )
    Write-Host '[PASS] Grafana 13.3.2 loaded the Loki and Loki Alert Validation datasources.' -ForegroundColor Green

    $loadedRule = $null
    for ($syncAttempt = 0; $syncAttempt -lt 30; $syncAttempt++) {
        try {
            $loadedRules = Invoke-RestMethod -Uri "$lokiBase/prometheus/api/v1/rules" -TimeoutSec 10
            $loadedRule = @($loadedRules.data.groups | ForEach-Object { $_.rules }) |
                Where-Object { $_.name -eq 'CreditScoringApplicationErrors' } |
                Select-Object -First 1
            if ($loadedRule) { break }
        } catch { }
        Start-Sleep -Seconds 2
    }
    if (-not $loadedRule) { throw 'Loki Ruler did not load CreditScoringApplicationErrors after 60 seconds.' }
    Write-Host '[PASS] Loki Ruler loaded the LogQL alert rule.' -ForegroundColor Green

    $marker = 'OBSERVABILITY-VALIDATION-' + [Guid]::NewGuid().ToString('N').Substring(0, 12)
    $ruleState = 'inactive'
    $activeAlert = $null
    for ($attempt = 0; $attempt -lt 12; $attempt++) {
        $timestampNs = [string](([DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()) * 1000000)
        $line = @{ level = 'ERROR'; message = 'synthetic local alert validation event'; marker = $marker; attempt = $attempt } |
            ConvertTo-Json -Compress
        $payload = @{
            streams = @(
                @{
                    stream = @{
                        job = 'credit-scoring-log-alert-test'
                        environment = 'local'
                        namespace = $Namespace
                        app = 'scoring-api'
                    }
                    values = @(, @($timestampNs, $line))
                }
            )
        } | ConvertTo-Json -Depth 10 -Compress
        $push = Invoke-WebRequest -Uri "$lokiBase/loki/api/v1/push" -Method Post -ContentType 'application/json' -Body $payload -TimeoutSec 15 -UseBasicParsing
        if ($push.StatusCode -ne 204) { throw "Synthetic log push returned HTTP $($push.StatusCode)." }

        $ruleData = Invoke-RestMethod -Uri "$lokiBase/prometheus/api/v1/rules" -TimeoutSec 15
        $rule = @($ruleData.data.groups | ForEach-Object { $_.rules }) | Where-Object { $_.name -eq 'CreditScoringApplicationErrors' } | Select-Object -First 1
        if (-not $rule) { throw 'Loki Ruler API did not return CreditScoringApplicationErrors.' }
        $ruleState = [string]$rule.state

        $alertData = @(Invoke-RestMethod -Uri "$alertmanagerBase/api/v2/alerts" -TimeoutSec 15)
        $activeAlert = $alertData | Where-Object {
            $_.labels.alertname -eq 'CreditScoringApplicationErrors' -and $_.status.state -eq 'active'
        } | Select-Object -First 1
        if ($ruleState -eq 'firing' -and $activeAlert) { break }
        Start-Sleep -Seconds 5
    }
    if ($ruleState -ne 'firing' -or -not $activeAlert) {
        throw "Log alert did not reach firing in Loki and Alertmanager (rule state: $ruleState)."
    }
    Write-Host '[PASS] ERROR log caused CreditScoringApplicationErrors to fire and arrive in Alertmanager.' -ForegroundColor Green

    $query = '{job="credit-scoring-log-alert-test"} |= "ERROR"'
    $encoded = [uri]::EscapeDataString($query)
    $startNs = [string](([DateTimeOffset]::UtcNow.AddMinutes(-2).ToUnixTimeMilliseconds()) * 1000000)
    $endNs = [string](([DateTimeOffset]::UtcNow.AddSeconds(30).ToUnixTimeMilliseconds()) * 1000000)
    $queryUri = "$grafanaBase/api/datasources/proxy/uid/loki-alert-validation/loki/api/v1/query_range?query=$encoded&start=$startNs&end=$endNs&direction=backward&limit=50"
    $grafanaQuery = Invoke-RestMethod -Uri $queryUri -Headers $headers -TimeoutSec 20
    $queryJson = ConvertTo-Json -InputObject $grafanaQuery -Depth 20 -Compress
    if ($queryJson -notmatch [regex]::Escape($marker)) { throw 'Grafana Loki datasource could not query the synthetic ERROR event.' }
    Write-Host '[PASS] Grafana queried the synthetic ERROR log through the provisioned Loki datasource.' -ForegroundColor Green

    $summary = [ordered]@{
        status = 'PASS'
        timestamp_utc = [DateTime]::UtcNow.ToString('o')
        namespace = $Namespace
        marker = $marker
        loki_rule = 'CreditScoringApplicationErrors'
        loki_rule_state = $ruleState
        alertmanager_state = [string]$activeAlert.status.state
        alert_labels = $activeAlert.labels
        grafana_version = $grafanaHealth.version
        grafana_datasources = $datasourceSummary
        grafana_log_query = 'PASS'
        main_monitoring_namespace_modified = $false
        production_namespace_modified = $false
        yandex_cloud_resources_created = $false
    }
    $summaryPath = Join-Path $evidenceDir 'summary.json'
    [IO.File]::WriteAllText($summaryPath, (ConvertTo-Json -InputObject $summary -Depth 20) + "`n", [Text.UTF8Encoding]::new($false))
    Write-Host "`n[PASS] Observability integration evidence: $summaryPath" -ForegroundColor Green
    Write-Host '[PASS] No Grafana credentials were displayed or written to the evidence report.' -ForegroundColor Green
}
finally {
    foreach ($process in $portForwards) {
        if ($process -and -not $process.HasExited) {
            Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue
        }
    }
    Remove-Variable adminPassword, basic, headers, secretObject -ErrorAction SilentlyContinue
}
