$ErrorActionPreference = 'Stop'

function Write-Utf8NoBom {
    param([Parameter(Mandatory)][string]$Path, [Parameter(Mandatory)][string]$Content)
    $parent = Split-Path -Parent $Path
    if ($parent -and -not (Test-Path -LiteralPath $parent)) {
        New-Item -ItemType Directory -Path $parent -Force | Out-Null
    }
    [System.IO.File]::WriteAllText($Path, $Content, [System.Text.UTF8Encoding]::new($false))
}

function Invoke-KubectlJson {
    param([Parameter(Mandatory)][string[]]$KubectlArgs)
    $raw = & kubectl @KubectlArgs
    if ($LASTEXITCODE -ne 0) { throw "kubectl failed: kubectl $($KubectlArgs -join ' ')" }
    return (($raw -join "`n") | ConvertFrom-Json)
}

function Get-FreeLocalPort {
    param([Parameter(Mandatory)][int]$Start)
    for ($port = $Start; $port -lt ($Start + 100); $port++) {
        $listener = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
        if (-not $listener) { return $port }
    }
    throw "No free TCP port found in range $Start-$($Start + 99)."
}

function Start-PortForward {
    param(
        [Parameter(Mandatory)][string]$KubectlPath,
        [Parameter(Mandatory)][string]$Resource,
        [Parameter(Mandatory)][string]$Namespace,
        [Parameter(Mandatory)][int]$LocalPort,
        [Parameter(Mandatory)][int]$RemotePort
    )
    $processArgs = @('port-forward', $Resource, "$LocalPort`:$RemotePort", '-n', $Namespace, '--address=127.0.0.1')
    $process = Start-Process -FilePath $KubectlPath -ArgumentList $processArgs -PassThru -WindowStyle Hidden
    return $process
}

function Wait-HttpReady {
    param(
        [Parameter(Mandatory)][string]$Uri,
        [Parameter(Mandatory)][System.Diagnostics.Process]$Process,
        [int]$TimeoutSeconds = 35
    )
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        if ($Process.HasExited) { throw "kubectl port-forward exited (code $($Process.ExitCode)) for $Uri." }
        try {
            $null = Invoke-WebRequest -Uri $Uri -UseBasicParsing -TimeoutSec 3
            return
        } catch { Start-Sleep -Milliseconds 500 }
    }
    throw "Timed out waiting for $Uri."
}

function Get-SchemaValue {
    param(
        [Parameter(Mandatory)]$Schema,
        [Parameter(Mandatory)]$OpenApi,
        [string]$PropertyName = '',
        [int]$Depth = 0
    )
    if ($Depth -gt 12) { return $null }
    if ($null -eq $Schema) { return $null }

    if ($Schema.PSObject.Properties['example']) { return $Schema.example }
    if ($Schema.PSObject.Properties['default']) { return $Schema.default }
    if ($Schema.PSObject.Properties['enum'] -and @($Schema.enum).Count -gt 0) { return $Schema.enum[0] }

    if ($Schema.PSObject.Properties['$ref']) {
        $refName = ([string]$Schema.'$ref').Split('/')[-1]
        $refSchema = $OpenApi.components.schemas.PSObject.Properties[$refName]
        if ($null -eq $refSchema) { throw "OpenAPI schema reference '$refName' could not be resolved." }
        return Get-SchemaValue -Schema $refSchema.Value -OpenApi $OpenApi -PropertyName $PropertyName -Depth ($Depth + 1)
    }

    foreach ($composition in @('oneOf', 'anyOf', 'allOf')) {
        $comp = $Schema.PSObject.Properties[$composition]
        if ($null -ne $comp -and @($comp.Value).Count -gt 0) {
            if ($composition -eq 'allOf') {
                $combined = [ordered]@{}
                foreach ($part in @($comp.Value)) {
                    $partValue = Get-SchemaValue -Schema $part -OpenApi $OpenApi -PropertyName $PropertyName -Depth ($Depth + 1)
                    if ($partValue -is [System.Collections.IDictionary]) {
                        foreach ($key in $partValue.Keys) { $combined[$key] = $partValue[$key] }
                    }
                }
                if ($combined.Count -gt 0) { return $combined }
            }
            return Get-SchemaValue -Schema $comp.Value[0] -OpenApi $OpenApi -PropertyName $PropertyName -Depth ($Depth + 1)
        }
    }

    $type = [string]$Schema.type
    if (-not $type -and $Schema.PSObject.Properties['properties']) { $type = 'object' }

    switch ($type) {
        'object' {
            $result = [ordered]@{}
            $props = $Schema.properties
            if ($null -eq $props) { return $result }
            $required = @($Schema.required)
            foreach ($prop in $props.PSObject.Properties) {
                $isRequired = $required -contains $prop.Name
                $hasDefault = $prop.Value.PSObject.Properties['default'] -or $prop.Value.PSObject.Properties['example'] -or $prop.Value.PSObject.Properties['enum']
                if ($isRequired -or $hasDefault) {
                    $result[$prop.Name] = Get-SchemaValue -Schema $prop.Value -OpenApi $OpenApi -PropertyName $prop.Name -Depth ($Depth + 1)
                }
            }
            return $result
        }
        'array' {
            $count = 1
            if ($null -ne $Schema.minItems) { $count = [math]::Max(1, [int]$Schema.minItems) }
            elseif ($PropertyName -match '(?i)features|vector|inputs|values') { $count = 20 }
            if ($null -ne $Schema.maxItems) { $count = [math]::Min($count, [int]$Schema.maxItems) }
            $items = @()
            for ($i = 0; $i -lt $count; $i++) {
                $items += ,(Get-SchemaValue -Schema $Schema.items -OpenApi $OpenApi -PropertyName $PropertyName -Depth ($Depth + 1))
            }
            return ,$items
        }
        'number' {
            if ($null -ne $Schema.minimum -and $null -ne $Schema.maximum) { return ([double]$Schema.minimum + [double]$Schema.maximum) / 2.0 }
            if ($null -ne $Schema.minimum) { return [double]$Schema.minimum }
            if ($null -ne $Schema.maximum) { return [double]$Schema.maximum / 2.0 }
            return 0.5
        }
        'integer' {
            if ($null -ne $Schema.minimum -and $null -ne $Schema.maximum) { return [int][math]::Floor(([double]$Schema.minimum + [double]$Schema.maximum) / 2.0) }
            if ($null -ne $Schema.minimum) { return [int]$Schema.minimum }
            return 1
        }
        'boolean' { return $false }
        'string' {
            if ($Schema.format -eq 'date') { return (Get-Date -Format 'yyyy-MM-dd') }
            if ($Schema.format -eq 'date-time') { return (Get-Date).ToUniversalTime().ToString('o') }
            if ($Schema.format -eq 'uuid') { return [guid]::NewGuid().ToString() }
            if ($Schema.minLength -gt 8) { return ('demo-' + ('x' * [math]::Min(16, [int]$Schema.minLength))) }
            return 'demo'
        }
        default { return $null }
    }
}

function Get-OpenApiRequestCandidates {
    param([Parameter(Mandatory)]$OpenApi)
    $items = @()
    foreach ($pathEntry in $OpenApi.paths.PSObject.Properties) {
        if ($pathEntry.Name -notmatch '(?i)predict|inference|score') { continue }
        $postProperty = $pathEntry.Value.PSObject.Properties['post']
        if ($null -eq $postProperty) { continue }
        $operation = $postProperty.Value
        $body = $null
        $bodyContent = $null
        if ($operation.requestBody -and $operation.requestBody.content) {
            $bodyContent = $operation.requestBody.content.PSObject.Properties['application/json']
            if ($bodyContent) { $body = $bodyContent.Value }
        }
        $schemaValue = $null
        if ($body -and $body.schema) { $schemaValue = Get-SchemaValue -Schema $body.schema -OpenApi $OpenApi }
        elseif ($body -and $body.example) { $schemaValue = $body.example }
        elseif ($operation.requestBody -and $operation.requestBody.example) { $schemaValue = $operation.requestBody.example }

        $pathParameterTypes = @{}
        $pathParameterFormats = @{}
        $pathParameterCanVary = @{}
        $pathParameterSchemas = @{}
        foreach ($parameter in @($operation.parameters)) {
            if ($parameter.in -eq 'path') {
                $parameterName = [string]$parameter.name
                $pathParameterTypes[$parameterName] = [string]$parameter.schema.type
                $pathParameterFormats[$parameterName] = [string]$parameter.schema.format
                $pathParameterCanVary[$parameterName] = (@($parameter.schema.enum).Count -eq 0)
                $pathParameterSchemas[$parameterName] = $parameter.schema
            }
        }
        $pathParameterDefaults = @{}
        $resolvedPath = [regex]::Replace($pathEntry.Name, '\{([^}]+)\}', {
            param($match)
            $parameterName = $match.Groups[1].Value
            $parameterType = [string]$pathParameterTypes[$parameterName]
            $parameterFormat = [string]$pathParameterFormats[$parameterName]
            $schema = $pathParameterSchemas[$parameterName]
            $value = Get-SchemaValue -Schema $schema -OpenApi $OpenApi -PropertyName $parameterName
            if ($null -eq $value) {
                if ($parameterFormat -eq 'uuid') { $value = [guid]::NewGuid().ToString() }
                elseif ($parameterType -eq 'integer') { $value = 100001 }
                elseif ($parameterType -eq 'number') { $value = 100001.5 }
                else { $value = ('exam-' + $parameterName + '-1') }
            }
            $pathParameterDefaults[$parameterName] = [string]$value
            return [uri]::EscapeDataString([string]$value)
        })
        $queryParts = @()
        foreach ($parameter in @($operation.parameters)) {
            if ($parameter.in -eq 'query' -and $parameter.required) {
                $value = Get-SchemaValue -Schema $parameter.schema -OpenApi $OpenApi -PropertyName $parameter.name
                $queryParts += ([uri]::EscapeDataString([string]$parameter.name) + '=' + [uri]::EscapeDataString([string]$value))
            }
        }
        if ($queryParts.Count -gt 0) { $resolvedPath += '?' + ($queryParts -join '&') }
        $items += [pscustomobject]@{
            Path = $resolvedPath
            OriginalPath = $pathEntry.Name
            Operation = $operation
            Body = $schemaValue
            HasBody = ($null -ne $body)
            PathParameterTypes = $pathParameterTypes
            PathParameterFormats = $pathParameterFormats
            PathParameterCanVary = $pathParameterCanVary
            PathParameterDefaults = $pathParameterDefaults
        }
    }
    return @($items | Sort-Object { if ($_.OriginalPath -match '(?i)^/predict') { 0 } else { 1 } })
}

function Invoke-PredictionRequest {
    param(
        [Parameter(Mandatory)][string]$BaseUrl,
        [Parameter(Mandatory)]$Candidate,
        [int]$Sequence = 1
    )
    $requestPath = [string]$Candidate.Path
    foreach ($parameterName in $Candidate.PathParameterTypes.Keys) {
        if (-not $Candidate.PathParameterCanVary[$parameterName]) { continue }
        $parameterType = [string]$Candidate.PathParameterTypes[$parameterName]
        $parameterFormat = [string]$Candidate.PathParameterFormats[$parameterName]
        if ($parameterFormat -eq 'uuid') {
            $uniqueValue = [guid]::NewGuid().ToString()
        }
        elseif ($parameterType -eq 'integer') {
            $uniqueValue = [string](100000 + $Sequence)
        }
        elseif ($parameterType -eq 'number') {
            $uniqueValue = [string](100000.0 + $Sequence)
        }
        else {
            $uniqueValue = "exam-$parameterName-$Sequence"
        }
        $originalValue = [string]$Candidate.PathParameterDefaults[$parameterName]
        $requestPath = $requestPath.Replace([uri]::EscapeDataString($originalValue), [uri]::EscapeDataString($uniqueValue))
    }
    $uri = $BaseUrl.TrimEnd('/') + $requestPath
    $params = @{
        Uri = $uri
        Method = 'Post'
        UseBasicParsing = $true
        TimeoutSec = 20
        Headers = @{
            'X-Validation-Source' = 'mlops-exam-live-observability'
            'X-Validation-Request-ID' = "live-$Sequence"
        }
    }
    if ($Candidate.HasBody) {
        $params.ContentType = 'application/json'
        $params.Body = ConvertTo-Json -InputObject $Candidate.Body -Depth 30 -Compress
    }
    $response = Invoke-WebRequest @params
    if ([int]$response.StatusCode -lt 200 -or [int]$response.StatusCode -ge 300) {
        throw "Prediction endpoint returned HTTP $($response.StatusCode)."
    }
    return [int]$response.StatusCode
}

function Invoke-PrometheusQuery {
    param([Parameter(Mandatory)][string]$BaseUrl, [Parameter(Mandatory)][string]$Expression)
    $encoded = [uri]::EscapeDataString($Expression)
    $result = Invoke-RestMethod -Uri "$($BaseUrl.TrimEnd('/'))/api/v1/query?query=$encoded" -Method Get -TimeoutSec 15
    if ($result.status -ne 'success') { throw "Prometheus query failed: $Expression" }
    return @($result.data.result)
}

function Get-MetricLabels {
    param([Parameter(Mandatory)][string]$MetricLine)
    $map = @{}
    $labelMatch = [regex]::Match($MetricLine, '\{(?<labels>[^}]*)\}')
    if (-not $labelMatch.Success) { return $map }
    foreach ($match in [regex]::Matches($labelMatch.Groups['labels'].Value, '(?<key>[a-zA-Z_][a-zA-Z0-9_]*)="(?<value>(?:\\.|[^"])*)"')) {
        $map[$match.Groups['key'].Value] = $match.Groups['value'].Value
    }
    return $map
}

function Set-JsonProperty {
    param([Parameter(Mandatory)]$Object, [Parameter(Mandatory)][string]$Name, [AllowNull()]$Value)
    $property = $Object.PSObject.Properties[$Name]
    if ($null -ne $property) { $property.Value = $Value }
    else { $Object | Add-Member -MemberType NoteProperty -Name $Name -Value $Value }
}

function Set-PanelPosition {
    param([Parameter(Mandatory)]$Panel, [int]$X, [int]$Y, [int]$W, [int]$H)
    if (-not $Panel.gridPos) { Set-JsonProperty -Object $Panel -Name 'gridPos' -Value ([pscustomobject]@{}) }
    Set-JsonProperty -Object $Panel.gridPos -Name 'x' -Value $X
    Set-JsonProperty -Object $Panel.gridPos -Name 'y' -Value $Y
    Set-JsonProperty -Object $Panel.gridPos -Name 'w' -Value $W
    Set-JsonProperty -Object $Panel.gridPos -Name 'h' -Value $H
}

function New-PromTarget {
    param([string]$RefId, [string]$Expression, [string]$Legend)
    return @{
        refId = $RefId
        datasource = $script:PromDatasource
        expr = $Expression
        legendFormat = $Legend
        instant = $false
        range = $true
        format = 'time_series'
        editorMode = 'code'
    }
}

Write-Host "`n============================================================" -ForegroundColor Cyan
Write-Host 'LIVE KUBERNETES OBSERVABILITY — REAL API TRAFFIC + GRAFANA' -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Cyan

$repoRoot = (& git rev-parse --show-toplevel).Trim()
if ($LASTEXITCODE -ne 0 -or -not $repoRoot) { throw 'Run this script from inside the mlops-credit-scoring Git repository.' }
Set-Location $repoRoot

# The repository currently ignores all *.ps1 files. Explicitly keep the reproducibility
# runner and this live verification script versioned.
$gitIgnorePath = Join-Path $repoRoot '.gitignore'
if (Test-Path -LiteralPath $gitIgnorePath) {
    $gitIgnoreText = [System.IO.File]::ReadAllText($gitIgnorePath)
    $requiredExceptions = @(
        '!scripts/',
        '!scripts/validation/',
        '!scripts/validation/run-all.ps1',
        '!scripts/validation/run-live-observability.ps1'
    )
    $missingExceptions = @($requiredExceptions | Where-Object { $gitIgnoreText -notmatch [regex]::Escape($_) })
    if ($missingExceptions.Count -gt 0) {
        $gitIgnoreText = $gitIgnoreText.TrimEnd() + "`r`n`r`n# Keep reproducible validation scripts in Git`r`n" + ($missingExceptions -join "`r`n") + "`r`n"
        Write-Utf8NoBom -Path $gitIgnorePath -Content $gitIgnoreText
    }
}

$context = (& kubectl config current-context).Trim()
if ($LASTEXITCODE -ne 0) { throw 'Cannot read Kubernetes context.' }
if ($context -ne 'docker-desktop') { throw "Expected docker-desktop context; found '$context'. Refusing to change another cluster." }

$kubectlPath = (Get-Command kubectl -ErrorAction Stop).Source
$apiNamespace = 'default'
$monitoringNamespace = 'monitoring'
$apiServiceName = 'credit-scoring-service'
$promServiceName = 'mlops-monitoring-kube-prom-prometheus'
$dashboardConfigMap = 'credit-scoring-dashboard'
$apiForward = $null
$promForward = $null
$grafanaForward = $null
$leaveGrafanaForwardRunning = $false
$createdForwardProcesses = @()

try {
    Write-Host "`n[1/7] Checking the live Kubernetes deployment..." -ForegroundColor Cyan
    $apiService = Invoke-KubectlJson -KubectlArgs @('get', 'service', $apiServiceName, '-n', $apiNamespace, '-o', 'json')
    $apiPort = [int]$apiService.spec.ports[0].port
    $selectorParts = @()
    foreach ($selectorProperty in $apiService.spec.selector.PSObject.Properties) {
        $selectorParts += ($selectorProperty.Name + '=' + [string]$selectorProperty.Value)
    }
    if ($selectorParts.Count -eq 0) { throw 'API Service has no pod selector; cannot verify its backing pods.' }
    $apiPods = Invoke-KubectlJson -KubectlArgs @('get', 'pods', '-n', $apiNamespace, '-l', ($selectorParts -join ','), '-o', 'json')
    $readyApiPods = @($apiPods.items | Where-Object {
        $_.status.phase -eq 'Running' -and @($_.status.conditions | Where-Object { $_.type -eq 'Ready' -and $_.status -eq 'True' }).Count -gt 0
    })
    if ($readyApiPods.Count -lt 1) { throw 'No Ready API pods found in namespace default.' }
    Write-Host "[PASS] API service port $apiPort; Ready API pods: $($readyApiPods.Count)." -ForegroundColor Green

    $apiLocalPort = Get-FreeLocalPort -Start 18080
    $apiForward = Start-PortForward -KubectlPath $kubectlPath -Resource "svc/$apiServiceName" -Namespace $apiNamespace -LocalPort $apiLocalPort -RemotePort $apiPort
    $createdForwardProcesses += $apiForward
    $apiBase = "http://127.0.0.1:$apiLocalPort"

    Write-Host "`n[2/7] Discovering the actual API contract and exported metrics..." -ForegroundColor Cyan
    Wait-HttpReady -Uri "$apiBase/openapi.json" -Process $apiForward
    $openApi = Invoke-RestMethod -Uri "$apiBase/openapi.json" -TimeoutSec 15
    $metricsResponse = Invoke-WebRequest -Uri "$apiBase/metrics" -UseBasicParsing -TimeoutSec 15
    $metricsText = [string]$metricsResponse.Content
    if ($metricsText -notmatch '(?m)^# TYPE ') { throw 'API /metrics returned no Prometheus metric families.' }

    $metricTypes = @{}
    foreach ($line in ($metricsText -split "`n")) {
        if ($line -match '^# TYPE\s+(\S+)\s+(\S+)') { $metricTypes[$Matches[1]] = $Matches[2] }
    }
    $latencyCandidates = @($metricTypes.Keys | Where-Object {
        $metricTypes[$_] -eq 'histogram' -and $_ -match '(?i)(inference|prediction|request).*(latency|duration)|(?:latency|duration).*(inference|prediction|request)'
    })
    if ($latencyCandidates.Count -eq 0 -and $metricTypes.ContainsKey('credit_scoring_inference_latency_seconds') -and $metricTypes['credit_scoring_inference_latency_seconds'] -eq 'histogram') {
        $latencyCandidates = @('credit_scoring_inference_latency_seconds')
    }
    if ($latencyCandidates.Count -eq 0) {
        $metricTypes.GetEnumerator() | Sort-Object Name | ForEach-Object { Write-Host "  $($_.Name) [$($_.Value)]" }
        throw 'No inference/request latency histogram found in the live API /metrics output.'
    }
    $latencyMetric = [string]($latencyCandidates | Select-Object -First 1)
    $countMetric = "${latencyMetric}_count"
    $bucketMetric = "${latencyMetric}_bucket"
    Write-Host "[INFO] Histogram family discovered: $latencyMetric. Sample/label validation will run after the first successful prediction request." -ForegroundColor Yellow

    $candidates = Get-OpenApiRequestCandidates -OpenApi $openApi
    if ($candidates.Count -eq 0) { throw 'OpenAPI contains no POST prediction/inference/score endpoint. Cannot generate real API traffic safely.' }
    $workingCandidate = $null
    $firstStatus = $null
    $candidateErrors = @()
    foreach ($candidate in $candidates) {
        try {
            $firstStatus = Invoke-PredictionRequest -BaseUrl $apiBase -Candidate $candidate -Sequence 1
            $workingCandidate = $candidate
            break
        } catch {
            $candidateErrors += "$($candidate.OriginalPath): $($_.Exception.Message)"
        }
    }
    if (-not $workingCandidate) {
        $candidateErrors | ForEach-Object { Write-Host "  $_" -ForegroundColor Yellow }
        throw 'Could not identify a working prediction endpoint from OpenAPI. No load was generated.'
    }
    Write-Host "[PASS] Prediction endpoint: POST $($workingCandidate.OriginalPath) (HTTP $firstStatus)." -ForegroundColor Green

    # Prometheus client libraries commonly create labeled Histogram children lazily.
    # Before the first observation, /metrics can expose '# TYPE ... histogram' but
    # no *_count / *_bucket samples. The successful warm-up request above creates them.
    $sampleMetricLine = $null
    $bucketSampleLine = $null
    $metricsText = ''
    for ($attempt = 1; $attempt -le 6; $attempt++) {
        $metricsResponse = Invoke-WebRequest -Uri "$apiBase/metrics" -UseBasicParsing -TimeoutSec 15
        $metricsText = [string]$metricsResponse.Content
        $sampleMetricLine = ($metricsText -split "`n" | Where-Object {
            $_ -match "^$([regex]::Escape($countMetric))(?:\{|\s)"
        } | Select-Object -First 1)
        $bucketSampleLine = ($metricsText -split "`n" | Where-Object {
            $_ -match "^$([regex]::Escape($bucketMetric))\{"
        } | Select-Object -First 1)
        if ($sampleMetricLine -and $bucketSampleLine) { break }
        Start-Sleep -Milliseconds 500
    }
    if (-not $sampleMetricLine) {
        $metricDiagnostics = @($metricsText -split "`n" | Where-Object {
            $_ -match [regex]::Escape($latencyMetric)
        } | Select-Object -First 12)
        if ($metricDiagnostics.Count -gt 0) {
            $metricDiagnostics | ForEach-Object { Write-Host "  $_" -ForegroundColor Yellow }
        }
        throw "Histogram '$latencyMetric' still has no $countMetric sample after the first successful prediction request."
    }
    if (-not $bucketSampleLine) {
        throw "Histogram '$latencyMetric' emitted _count but no $bucketMetric bucket samples after the first successful prediction request."
    }
    $sampleLabels = Get-MetricLabels -MetricLine $sampleMetricLine
    $preferredModelLabels = @($sampleLabels.Keys | Where-Object { $_ -match '(?i)variant|arm' })
    if ($preferredModelLabels.Count -gt 0) {
        $modelLabel = [string]($preferredModelLabels | Select-Object -First 1)
    }
    else {
        $fallbackModelLabels = @($sampleLabels.Keys | Where-Object { $_ -match '(?i)model' })
        $modelLabel = [string]($fallbackModelLabels | Select-Object -First 1)
    }
    if ([string]::IsNullOrWhiteSpace($modelLabel)) {
        throw "The live histogram '$latencyMetric' has no model/variant label. Available labels: $($sampleLabels.Keys -join ', '). A/B telemetry cannot be honestly shown."
    }
    Write-Host "[PASS] Live histogram sample created after warm-up: $latencyMetric; model split label: $modelLabel." -ForegroundColor Green

    Write-Host "`n[3/7] Generating controlled traffic against the live Kubernetes Service..." -ForegroundColor Cyan
    $requestCount = 120
    $successCount = 1
    $failureCount = 0
    $statusCounts = @{}
    $statusCounts[[string]$firstStatus] = 1
    $startedAt = (Get-Date).ToUniversalTime()
    for ($i = 2; $i -le $requestCount; $i++) {
        try {
            $status = Invoke-PredictionRequest -BaseUrl $apiBase -Candidate $workingCandidate -Sequence $i
            $successCount++
            $key = [string]$status
            if (-not $statusCounts.ContainsKey($key)) { $statusCounts[$key] = 0 }
            $statusCounts[$key]++
        } catch {
            $failureCount++
            Write-Host "[FAIL] Request $i failed: $($_.Exception.Message)" -ForegroundColor Red
        }
        Start-Sleep -Milliseconds 60
    }
    $finishedAt = (Get-Date).ToUniversalTime()
    if ($failureCount -gt 0) { throw "Live load finished with $failureCount failed requests out of $requestCount. Do not capture this as a clean run." }
    Write-Host "[PASS] $successCount/$requestCount real HTTP prediction requests returned 2xx." -ForegroundColor Green

    Write-Host "`n[4/7] Connecting to Prometheus and verifying live time-series..." -ForegroundColor Cyan
    $promService = Invoke-KubectlJson -KubectlArgs @('get', 'service', $promServiceName, '-n', $monitoringNamespace, '-o', 'json')
    $promPort = [int]$promService.spec.ports[0].port
    $promLocalPort = Get-FreeLocalPort -Start 19090
    $promForward = Start-PortForward -KubectlPath $kubectlPath -Resource "svc/$promServiceName" -Namespace $monitoringNamespace -LocalPort $promLocalPort -RemotePort $promPort
    $createdForwardProcesses += $promForward
    $promBase = "http://127.0.0.1:$promLocalPort"
    Wait-HttpReady -Uri "$promBase/-/ready" -Process $promForward

    # Determine whether Prometheus has a namespace label and scope to the final release
    # namespace so the legacy integration namespace cannot inflate the dashboard.
    $seriesUri = "$promBase/api/v1/series?match%5B%5D=$([uri]::EscapeDataString($countMetric))"
    $seriesResponse = Invoke-RestMethod -Uri $seriesUri -TimeoutSec 15
    if ($seriesResponse.status -ne 'success') { throw 'Could not inspect Prometheus series labels.' }
    $defaultSeries = @($seriesResponse.data | Where-Object { $_.namespace -eq 'default' })
    if ($defaultSeries.Count -gt 0) { $scope = '{namespace="default"}' }
    else {
        $hasNamespace = @($seriesResponse.data | Where-Object { $_.PSObject.Properties['namespace'] }).Count -gt 0
        if ($hasNamespace) { throw "Prometheus has no $countMetric series in namespace default." }
        throw "Prometheus series '$countMetric' has no namespace label. Refusing to mix the legacy integration namespace with the final release."
    }
    $rateExpr = "sum(rate(${countMetric}${scope}[5m]))"
    $p50Expr = "histogram_quantile(0.50, sum by (le) (rate(${bucketMetric}${scope}[5m])))"
    $p95Expr = "histogram_quantile(0.95, sum by (le) (rate(${bucketMetric}${scope}[5m])))"
    $modelExpr = "sum by ($modelLabel) (rate(${countMetric}${scope}[5m]))"
    $rulesResponse = Invoke-RestMethod -Uri "$promBase/api/v1/rules" -TimeoutSec 15
    if ($rulesResponse.status -ne 'success') { throw 'Prometheus rule API did not return success.' }
    $loadedRules = @()
    foreach ($group in @($rulesResponse.data.groups)) { $loadedRules += @($group.rules) }
    if ($loadedRules.Count -eq 0) { throw 'Prometheus returned no loaded rules; alerting cannot be verified.' }
    $firingRules = @($loadedRules | Where-Object { $_.state -eq 'firing' })
    $pendingRules = @($loadedRules | Where-Object { $_.state -eq 'pending' })
    Write-Host "[PASS] Prometheus rules loaded: $($loadedRules.Count); firing: $($firingRules.Count); pending: $($pendingRules.Count). No firing alert is a healthy state unless a condition is deliberately violated." -ForegroundColor Green
    $deadline = (Get-Date).AddSeconds(100)
    $rateResult = @()
    $p50Result = @()
    $p95Result = @()
    $modelResult = @()
    do {
        $rateResult = Invoke-PrometheusQuery -BaseUrl $promBase -Expression $rateExpr
        $p50Result = Invoke-PrometheusQuery -BaseUrl $promBase -Expression $p50Expr
        $p95Result = Invoke-PrometheusQuery -BaseUrl $promBase -Expression $p95Expr
        $modelResult = Invoke-PrometheusQuery -BaseUrl $promBase -Expression $modelExpr
        $hasLiveRate = $false
        if ($rateResult.Count -gt 0) { $hasLiveRate = ([double]$rateResult[0].value[1] -gt 0) }
        if (-not $hasLiveRate -or $p50Result.Count -eq 0 -or $p95Result.Count -eq 0 -or $modelResult.Count -eq 0) {
            Write-Host '[WAIT] Waiting for Prometheus scrape and live query results...' -ForegroundColor Yellow
            Start-Sleep -Seconds 5
        }
    } while (((Get-Date) -lt $deadline) -and ((-not $hasLiveRate) -or $p50Result.Count -eq 0 -or $p95Result.Count -eq 0 -or $modelResult.Count -eq 0))
    if (-not $hasLiveRate -or $p50Result.Count -eq 0 -or $p95Result.Count -eq 0 -or $modelResult.Count -eq 0) {
        throw "Prometheus did not return all live series within 100 seconds: RPS=$($rateResult.Count), p50=$($p50Result.Count), p95=$($p95Result.Count), A/B=$($modelResult.Count)."
    }
    $variantValues = @($modelResult | ForEach-Object { [string]$_.metric.$modelLabel } | Sort-Object -Unique)
    if ($variantValues.Count -lt 2) {
        throw "Live traffic produced only $($variantValues.Count) distinct model series for label '$modelLabel'. Refusing to present this as A/B evidence."
    }
    $rpsValue = [double]$rateResult[0].value[1]
    $p50Value = [double]$p50Result[0].value[1]
    $p95Value = [double]$p95Result[0].value[1]
    if ([double]::IsNaN($rpsValue) -or [double]::IsInfinity($rpsValue) -or $rpsValue -le 0) {
        throw "Inference throughput is not a positive finite value after $requestCount successful HTTP requests."
    }
    if ([double]::IsNaN($p50Value) -or [double]::IsNaN($p95Value) -or
        [double]::IsInfinity($p50Value) -or [double]::IsInfinity($p95Value) -or
        $p50Value -lt 0 -or $p95Value -lt $p50Value) {
        throw 'Prometheus returned invalid p50/p95 latency values; refusing to publish an inaccurate dashboard.'
    }
    Write-Host ("[PASS] Live Prometheus RPS={0:N3}; p50={1:N5}s; p95={2:N5}s; A/B series={3}." -f $rpsValue, $p50Value, $p95Value, $modelResult.Count) -ForegroundColor Green
    foreach ($series in $modelResult) {
        $labelValue = $series.metric.$modelLabel
        Write-Host ("  {0}: {1:N3} inference/s" -f $labelValue, [double]$series.value[1])
    }

    Write-Host "`n[5/7] Updating the real Grafana dashboard with verified PromQL..." -ForegroundColor Cyan
    $cm = Invoke-KubectlJson -KubectlArgs @('get', 'configmap', $dashboardConfigMap, '-n', $monitoringNamespace, '-o', 'json')
    $dashboardProperty = $cm.data.PSObject.Properties['dashboard.json']
    if ($null -eq $dashboardProperty) { throw 'Grafana dashboard ConfigMap has no dashboard.json key.' }
    $dashboardText = [string]$dashboardProperty.Value
    $dashboard = $dashboardText | ConvertFrom-Json
    if ($dashboard.uid -ne 'credit-scoring-prod') { throw "Unexpected dashboard UID '$($dashboard.uid)'; refusing to update." }

    $backupStamp = Get-Date -Format 'yyyyMMdd-HHmmss'
    $liveBackup = Join-Path $env:TEMP "grafana-dashboard-before-live-traffic-$backupStamp.json"
    Write-Utf8NoBom -Path $liveBackup -Content $dashboardText
    Write-Host "Live dashboard backup: $liveBackup" -ForegroundColor Yellow

    $datasourceUid = $null
    foreach ($panel in @($dashboard.panels)) {
        if ($panel.datasource -and $panel.datasource.uid -and $panel.datasource.type -eq 'prometheus') { $datasourceUid = [string]$panel.datasource.uid; break }
        foreach ($target in @($panel.targets)) {
            if ($target.datasource -and $target.datasource.uid -and $target.datasource.type -eq 'prometheus') { $datasourceUid = [string]$target.datasource.uid; break }
        }
        if ($datasourceUid) { break }
    }
    if (-not $datasourceUid) { $datasourceUid = 'prometheus' }
    $script:PromDatasource = @{ type = 'prometheus'; uid = $datasourceUid }

    $byId = @{}
    foreach ($panel in @($dashboard.panels)) { if ($null -ne $panel.id) { $byId[[int]$panel.id] = $panel } }
    foreach ($requiredId in @(1, 3, 701, 702, 703, 704, 705, 706, 707)) {
        if (-not $byId.ContainsKey($requiredId)) { throw "Expected dashboard panel ID $requiredId is missing; no dashboard update made." }
    }

    Set-JsonProperty -Object $byId[1] -Name 'title' -Value '1. API Health | Live inference latency (p50 / p95)'
    Set-JsonProperty -Object $byId[1] -Name 'description' -Value "Live latency from actual POST $($workingCandidate.OriginalPath) requests. PromQL discovered from the API /metrics endpoint."
    Set-JsonProperty -Object $byId[1] -Name 'targets' -Value @(
        (New-PromTarget -RefId 'A' -Expression $p50Expr -Legend 'p50'),
        (New-PromTarget -RefId 'B' -Expression $p95Expr -Legend 'p95')
    )
    Set-PanelPosition -Panel $byId[1] -X 0 -Y 0 -W 8 -H 5
    if ($byId[1].fieldConfig -and $byId[1].fieldConfig.defaults) { Set-JsonProperty -Object $byId[1].fieldConfig.defaults -Name 'unit' -Value 's' }

    Set-JsonProperty -Object $byId[3] -Name 'title' -Value '3. Model Monitoring | Live inference split'
    Set-JsonProperty -Object $byId[3] -Name 'description' -Value "Live inference counters grouped by the actual '$modelLabel' label exported by the deployed API."
    Set-JsonProperty -Object $byId[3] -Name 'targets' -Value @((New-PromTarget -RefId 'A' -Expression $modelExpr -Legend ("{{" + $modelLabel + "}}")))
    Set-PanelPosition -Panel $byId[3] -X 16 -Y 0 -W 8 -H 5
    if ($byId[3].fieldConfig -and $byId[3].fieldConfig.defaults) { Set-JsonProperty -Object $byId[3].fieldConfig.defaults -Name 'unit' -Value 'reqps' }

    $rpsPanel = @($dashboard.panels | Where-Object { [int]$_.id -eq 708 } | Select-Object -First 1)
    if ($rpsPanel.Count -gt 0) { $byId[708] = $rpsPanel[0] }
    else {
        $newPanel = [pscustomobject]@{
            id = 708
            type = 'timeseries'
            title = '2. API Health | Live inference throughput'
            description = 'Real inference requests per second, generated against the Kubernetes Service and counted by the API histogram.'
            datasource = $script:PromDatasource
            targets = @()
            gridPos = [pscustomobject]@{ x = 8; y = 0; w = 8; h = 5 }
            fieldConfig = @{ defaults = @{ unit = 'reqps'; min = 0; color = @{ mode = 'palette-classic' }; custom = @{ drawStyle = 'line'; lineInterpolation = 'smooth'; lineWidth = 2; fillOpacity = 15; showPoints = 'never'; spanNulls = $false } }; overrides = @() }
            options = @{ legend = @{ calcs = @('lastNotNull', 'max'); displayMode = 'list'; placement = 'bottom'; showLegend = $true }; tooltip = @{ mode = 'multi'; sort = 'desc' } }
        }
        $dashboard.panels = @($dashboard.panels) + @($newPanel)
        $byId[708] = $newPanel
    }
    Set-JsonProperty -Object $byId[708] -Name 'title' -Value '2. API Health | Live inference throughput'
    Set-JsonProperty -Object $byId[708] -Name 'description' -Value 'Real inference requests per second, generated against the Kubernetes Service and counted by the API histogram.'
    Set-JsonProperty -Object $byId[708] -Name 'datasource' -Value $script:PromDatasource
    Set-JsonProperty -Object $byId[708] -Name 'targets' -Value @((New-PromTarget -RefId 'A' -Expression $rateExpr -Legend 'Inference requests/sec'))
    Set-PanelPosition -Panel $byId[708] -X 8 -Y 0 -W 8 -H 5

    $evidenceLayouts = @{
        701 = @{ x = 0;  y = 5;  w = 8;  h = 4 }
        703 = @{ x = 8;  y = 5;  w = 8;  h = 4 }
        704 = @{ x = 16; y = 5;  w = 8;  h = 4 }
        702 = @{ x = 0;  y = 9;  w = 24; h = 5 }
        705 = @{ x = 0;  y = 14; w = 8;  h = 4 }
        706 = @{ x = 8;  y = 14; w = 16; h = 4 }
        707 = @{ x = 0;  y = 18; w = 24; h = 6 }
    }
    foreach ($id in $evidenceLayouts.Keys) {
        $pos = $evidenceLayouts[$id]
        Set-PanelPosition -Panel $byId[[int]$id] -X $pos.x -Y $pos.y -W $pos.w -H $pos.h
    }
    foreach ($id in @(702, 706)) {
        if ($byId[$id].options) {
            Set-JsonProperty -Object $byId[$id].options -Name 'displayMode' -Value 'basic'
            $orientation = if ($id -eq 702) { 'vertical' } else { 'horizontal' }
            Set-JsonProperty -Object $byId[$id].options -Name 'orientation' -Value $orientation
        }
    }

    $cleanTitles = @{
        2 = '4. Infrastructure | Node memory and container CPU'
        4 = '5. Drift and Decay | Validation ROC-AUC and default probability'
        5 = '6. Kubernetes | HPA replicas and pod restarts'
        6 = '7. Alerts | Active firing alerts'
    }
    foreach ($id in $cleanTitles.Keys) {
        if ($byId.ContainsKey([int]$id)) {
            Set-JsonProperty -Object $byId[[int]$id] -Name 'title' -Value $cleanTitles[$id]
            $row = if ($id -in @(2, 4)) { 24 } else { 29 }
            $column = if ($id -in @(2, 5)) { 0 } else { 12 }
            Set-PanelPosition -Panel $byId[[int]$id] -X $column -Y $row -W 12 -H 5
        }
    }

    # Scope runtime panels to the final release namespace. This prevents the legacy
    # mlops-local-gate namespace from being mixed into the production-like dashboard.
    $byId[2].targets[0].expr = 'sum(rate(container_cpu_usage_seconds_total{namespace="default",container="scoring-api"}[5m])) by (pod)'
    $byId[2].targets[1].expr = 'node_memory_MemAvailable_bytes / 1024 / 1024 / 1024'
    $byId[4].targets[0].expr = 'credit_scoring_validation_roc_auc{namespace="default"}'
    $byId[4].targets[1].expr = 'histogram_quantile(0.50, sum(rate(credit_scoring_default_probability_bucket{namespace="default"}[5m])) by (le))'
    $byId[5].targets[0].expr = 'kube_horizontalpodautoscaler_status_current_replicas{namespace="default",horizontalpodautoscaler="credit-scoring-hpa"}'
    $byId[5].targets[1].expr = 'sum(kube_pod_container_status_restarts_total{namespace="default",container="scoring-api"})'
    Set-JsonProperty -Object $byId[6] -Name 'title' -Value '7. Alerts | Firing and pending alerts'

    $snapshotTitles = @{
        701 = 'STAGE 6 SNAPSHOT | Drift share vs threshold'
        702 = 'STAGE 6 SNAPSHOT | Drift map across 20 features'
        703 = 'STAGE 6 SNAPSHOT | Detection and retraining decision'
        704 = 'STAGE 6 SNAPSHOT | Champion ROC-AUC under drift'
        705 = 'STAGE 7 LOCAL E2E SNAPSHOT | Closed-loop gate'
        706 = 'STAGE 7 LOCAL E2E SNAPSHOT | Verified lifecycle'
        707 = 'STAGE 7 LOCAL E2E SNAPSHOT | v1 baseline and v2 candidate metrics'
    }
    foreach ($id in $snapshotTitles.Keys) {
        Set-JsonProperty -Object $byId[[int]$id] -Name 'title' -Value $snapshotTitles[$id]
        Set-JsonProperty -Object $byId[[int]$id] -Name 'description' -Value 'Evidence snapshot from the latest verified local run. Grafana refresh does not rerun drift detection or the closed-loop E2E test.'
    }
    Set-JsonProperty -Object $byId[705] -Name 'description' -Value 'JUnit-backed local isolated E2E snapshot. This is not a live Airflow DAG execution or a Kubernetes rollout.'
    Set-JsonProperty -Object $byId[706] -Name 'description' -Value 'Six lifecycle assertions passed in test_end_to_end_closed_loop_v1_to_v2_and_rollback; local test evidence, not an external deployment.'

    Set-JsonProperty -Object $dashboard -Name 'refresh' -Value '5s'
    Set-JsonProperty -Object $dashboard -Name 'time' -Value @{ from = 'now-15m'; to = 'now' }
    Set-JsonProperty -Object $dashboard -Name 'description' -Value 'Live API inference traffic and latency from the deployed Kubernetes Service, plus clearly labeled Stage 6 drift and Stage 7 isolated local E2E evidence snapshots.'
    $version = 0
    if ($dashboard.version) { $version = [int]$dashboard.version }
    Set-JsonProperty -Object $dashboard -Name 'version' -Value ($version + 1)

    $dashboardJson = $dashboard | ConvertTo-Json -Depth 100 -Compress
    $dashboardSourcePath = Join-Path $repoRoot 'monitoring\grafana\dashboard.json'
    $sourceBackupPath = $null
    if (Test-Path -LiteralPath $dashboardSourcePath) {
        $sourceBackupPath = Join-Path $env:TEMP "grafana-dashboard-source-before-live-$backupStamp.json"
        Copy-Item -LiteralPath $dashboardSourcePath -Destination $sourceBackupPath -Force
    }

    $patchPath = Join-Path $env:TEMP "grafana-dashboard-live-patch-$([guid]::NewGuid().ToString('N')).json"
    $patchJson = @{ data = @{ 'dashboard.json' = $dashboardJson } } | ConvertTo-Json -Depth 100 -Compress
    Write-Utf8NoBom -Path $patchPath -Content $patchJson
    $liveDashboardUpdated = $false
    try {
        & kubectl patch configmap $dashboardConfigMap -n $monitoringNamespace --type=merge --patch-file=$patchPath | Out-Host
        if ($LASTEXITCODE -ne 0) { throw 'Could not apply the live Grafana dashboard ConfigMap patch.' }
        $liveDashboardUpdated = $true

        $verify = Invoke-KubectlJson -KubectlArgs @('get', 'configmap', $dashboardConfigMap, '-n', $monitoringNamespace, '-o', 'json')
        $verifyDashboard = [string]$verify.data.'dashboard.json' | ConvertFrom-Json
        $verifyById = @{}
        foreach ($panel in @($verifyDashboard.panels)) { $verifyById[[int]$panel.id] = $panel }
        foreach ($id in @(1, 3, 701, 702, 703, 704, 705, 706, 707, 708)) {
            if (-not $verifyById.ContainsKey($id)) { throw "Dashboard panel $id missing after ConfigMap update." }
        }
        if ($verifyById[1].targets[0].expr -ne $p50Expr -or $verifyById[3].targets[0].expr -ne $modelExpr -or $verifyById[708].targets[0].expr -ne $rateExpr) {
            throw 'Grafana PromQL did not persist exactly as generated.'
        }
    }
    catch {
        $updateError = $_.Exception.Message
        if ($liveDashboardUpdated) {
            Write-Host '[ROLLBACK] Restoring the pre-change live Grafana dashboard...' -ForegroundColor Yellow
            $rollbackPath = Join-Path $env:TEMP "grafana-dashboard-live-rollback-$([guid]::NewGuid().ToString('N')).json"
            $rollbackJson = @{ data = @{ 'dashboard.json' = $dashboardText } } | ConvertTo-Json -Depth 100 -Compress
            Write-Utf8NoBom -Path $rollbackPath -Content $rollbackJson
            & kubectl patch configmap $dashboardConfigMap -n $monitoringNamespace --type=merge --patch-file=$rollbackPath | Out-Host
            if ($LASTEXITCODE -ne 0) { Write-Host '[WARN] Automatic dashboard rollback failed; live backup is in TEMP.' -ForegroundColor Red }
        }
        throw "Dashboard update failed: $updateError"
    }
    Write-Utf8NoBom -Path $dashboardSourcePath -Content ($dashboard | ConvertTo-Json -Depth 100)
    Write-Host '[PASS] Dashboard saved; API Health and Model Monitoring now use verified live PromQL.' -ForegroundColor Green

    Write-Host "`n[6/7] Saving a reproducible live-run record and opening Grafana..." -ForegroundColor Cyan
    $evidenceDir = Join-Path $repoRoot 'artifacts\live-observability'
    New-Item -ItemType Directory -Path $evidenceDir -Force | Out-Null
    $runStamp = Get-Date -Format 'yyyyMMdd-HHmmss'
    $record = [ordered]@{
        run_id = $runStamp
        cluster_context = $context
        namespace = $apiNamespace
        service = $apiServiceName
        endpoint = "POST $($workingCandidate.OriginalPath)"
        request_source_header = 'X-Validation-Source: mlops-exam-live-observability'
        request_count = $requestCount
        successful_requests = $successCount
        failed_requests = $failureCount
        started_at_utc = $startedAt.ToString('o')
        finished_at_utc = $finishedAt.ToString('o')
        http_status_counts = $statusCounts
        latency_histogram = $latencyMetric
        model_split_label = $modelLabel
        prometheus_queries = @{ inference_rps = $rateExpr; p50_seconds = $p50Expr; p95_seconds = $p95Expr; model_split = $modelExpr }
        prometheus_observed = @{ inference_rps = $rpsValue; p50_seconds = $p50Value; p95_seconds = $p95Value; model_series = $modelResult.Count }
        prometheus_alerting = @{ loaded_rules = $loadedRules.Count; firing_rules = $firingRules.Count; pending_rules = $pendingRules.Count }
        evidence_scope = 'Real HTTP requests to the running local Docker Desktop Kubernetes API Service. This is a live local deployment check, not paid-cloud production traffic.'
    }
    $recordPath = Join-Path $evidenceDir "live-run-$runStamp.json"
    Write-Utf8NoBom -Path $recordPath -Content ($record | ConvertTo-Json -Depth 20)

    $grafanaLocalPort = Get-FreeLocalPort -Start 13000
    $grafanaForward = Start-PortForward -KubectlPath $kubectlPath -Resource 'svc/mlops-monitoring-grafana' -Namespace $monitoringNamespace -LocalPort $grafanaLocalPort -RemotePort 80
    # Intentionally leave the Grafana port-forward running after this script exits so
    # the user can capture the dashboard. API and Prometheus forwards are cleaned up.
    $grafanaUrl = "http://127.0.0.1:$grafanaLocalPort/d/credit-scoring-prod/mlops-production-observability?orgId=1&refresh=5s"
    Wait-HttpReady -Uri "http://127.0.0.1:$grafanaLocalPort/api/health" -Process $grafanaForward -TimeoutSeconds 30
    Start-Process $grafanaUrl | Out-Null
    $leaveGrafanaForwardRunning = $true

    Write-Host "`n[7/7] LIVE OBSERVABILITY RESULT" -ForegroundColor Cyan
    Write-Host "[PASS] HTTP prediction requests: $successCount/$requestCount" -ForegroundColor Green
    Write-Host ("[PASS] Prometheus live inference rate: {0:N3} req/s" -f $rpsValue) -ForegroundColor Green
    Write-Host ("[PASS] Live latency: p50={0:N5}s; p95={1:N5}s" -f $p50Value, $p95Value) -ForegroundColor Green
    Write-Host "[PASS] Model split series: $($modelResult.Count)" -ForegroundColor Green
    Write-Host "[PASS] Prometheus alert rules loaded: $($loadedRules.Count); firing: $($firingRules.Count)" -ForegroundColor Green
    Write-Host "[PASS] Grafana URL: $grafanaUrl" -ForegroundColor Green
    Write-Host "[PASS] Run record: $recordPath" -ForegroundColor Green
    Write-Host "`nTake the full-screen screenshot now. First row is live API latency / throughput / model split; Stage 6 and Stage 7 evidence is directly below." -ForegroundColor Yellow
}
finally {
    foreach ($process in $createdForwardProcesses) {
        if ($null -ne $process -and -not $process.HasExited) {
            Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue
        }
    }
    if (-not $leaveGrafanaForwardRunning -and $null -ne $grafanaForward -and -not $grafanaForward.HasExited) {
        Stop-Process -Id $grafanaForward.Id -Force -ErrorAction SilentlyContinue
    }
}
