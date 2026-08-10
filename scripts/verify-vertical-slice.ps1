param(
    [string]$BaseUrl = "http://127.0.0.1:4173/api/v1",
    [string]$ComposeProject = "yieldbridge"
)

$ErrorActionPreference = "Stop"
$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path

function Read-DotEnvValue {
    param([string]$Path, [string]$Name)
    foreach ($line in Get-Content -LiteralPath $Path) {
        if ($line -match '^\s*#' -or $line -notmatch '=') { continue }
        $parts = $line -split '=', 2
        if ($parts[0].Trim() -eq $Name) { return $parts[1] }
    }
    return $null
}

Push-Location $projectRoot
try {
    $password = Read-DotEnvValue -Path (Join-Path $projectRoot ".env") -Name "AUTH_DEMO_PASSWORD"
    if ([string]::IsNullOrWhiteSpace($password) -or $password.Length -lt 8) {
        throw "AUTH_DEMO_PASSWORD is not configured in the local .env"
    }
    $loginBody = @{ username = "admin"; password = $password } | ConvertTo-Json -Compress
    $login = Invoke-RestMethod -Method Post -Uri "$BaseUrl/auth/login" -ContentType "application/json" -Body $loginBody -TimeoutSec 10
    $headers = @{ Authorization = "Bearer $($login.access_token)" }

    $active = Invoke-RestMethod -Uri "$BaseUrl/simulations/current" -Headers $headers -TimeoutSec 10
    if ($null -ne $active.run) {
        throw "An active simulation already exists; wait for it to finish before running the isolated vertical-slice check"
    }

    $simulationBody = @{
        mode = "normal"
        seed = 20260201
        speed_multiplier = 100
        devices_per_lot = 1
        lot_count = 1
    } | ConvertTo-Json -Compress
    $run = Invoke-RestMethod -Method Post -Uri "$BaseUrl/simulations" -Headers $headers -ContentType "application/json" -Body $simulationBody -TimeoutSec 10
    $runId = $run.run_id

    $deadline = [DateTime]::UtcNow.AddSeconds(90)
    $trace = $null
    $detail = $null
    do {
        try {
            $run = Invoke-RestMethod -Uri "$BaseUrl/simulations/$runId" -Headers $headers -TimeoutSec 5
            $lots = Invoke-RestMethod -Uri "$BaseUrl/lots?run_id=$runId" -Headers $headers -TimeoutSec 5
            if ($lots.items.Count -eq 1) {
                $lotId = $lots.items[0].lot_id
                $detail = Invoke-RestMethod -Uri "$BaseUrl/lots/$lotId" -Headers $headers -TimeoutSec 5
                if ($detail.devices.items.Count -eq 1) {
                    $deviceId = $detail.devices.items[0].device_id
                    $trace = Invoke-RestMethod -Uri "$BaseUrl/devices/$deviceId/trace" -Headers $headers -TimeoutSec 5
                }
            }
        }
        catch {
            $trace = $null
        }
        if ($null -eq $trace -or -not $trace.route_complete -or $run.state -ne "completed") {
            Start-Sleep -Seconds 2
        }
    } while (($null -eq $trace -or -not $trace.route_complete -or $run.state -ne "completed") -and [DateTime]::UtcNow -lt $deadline)

    if ($null -eq $trace -or -not $trace.route_complete -or $run.state -ne "completed") {
        throw "Vertical slice did not complete before timeout"
    }
    $stationCount = @($trace.events.station_id | Sort-Object -Unique).Count
    if ($trace.events.Count -ne 12) { throw "Expected 12 trace events, got $($trace.events.Count)" }
    if ($stationCount -ne 4) { throw "Expected 4 stations, got $stationCount" }
    if ($trace.final_result.result -ne "pass") { throw "Expected final pass result" }
    $tst02Kinds = @($trace.events | Where-Object { $_.station_id -eq "TST-02" } | ForEach-Object { $_.kind })
    if (($tst02Kinds -join ',') -ne "process_enter,test_result,process_exit") {
        throw "Unexpected TST-02 order: $($tst02Kinds -join ',')"
    }
    if ($detail.lot.status -ne "completed" -or $trace.device.status -ne "completed") {
        throw "Completion was not coordinated on terminal TST-02 exit"
    }

    $countSql = "SELECT concat_ws(chr(44),(SELECT count(*) FROM accepted_events WHERE run_id='$runId'),(SELECT count(*) FROM process_events WHERE run_id='$runId'),(SELECT count(*) FROM telemetry WHERE run_id='$runId'),(SELECT count(*) FROM test_results WHERE run_id='$runId'),(SELECT count(*) FROM quarantined_events WHERE run_id_if_parseable='$runId'));"
    $counts = docker compose -p $ComposeProject exec -T postgres psql -U yieldbridge -d yieldbridge -Atc $countSql
    if ($LASTEXITCODE -ne 0) { throw "Database count query failed" }
    $parts = $counts.Trim().Split(',')
    if ($parts.Count -ne 5) { throw "Database count result was malformed" }
    if ($parts[0] -ne "12" -or $parts[1] -ne "8" -or $parts[2] -ne "22" -or $parts[3] -ne "1" -or $parts[4] -ne "0") {
        throw "Unexpected persisted counts: $counts"
    }
    $privateAccess = docker compose -p $ComposeProject exec -T postgres psql -U yieldbridge -d yieldbridge -Atc "SELECT has_schema_privilege('yb_app','private','USAGE');"
    if ($LASTEXITCODE -ne 0) { throw "Private boundary query failed" }
    if ($privateAccess.Trim() -ne "f") { throw "yb_app unexpectedly has private schema access" }

    Write-Output "run_id=$runId"
    Write-Output "lot_id=$lotId"
    Write-Output "device_id=$deviceId"
    Write-Output "trace_event_count=$($trace.events.Count)"
    Write-Output "station_count=$stationCount"
    Write-Output "accepted_event_count=$($parts[0])"
    Write-Output "process_event_count=$($parts[1])"
    Write-Output "telemetry_measurement_count=$($parts[2])"
    Write-Output "test_result_count=$($parts[3])"
    Write-Output "quarantine_count=$($parts[4])"
    Write-Output "final_result=$($trace.final_result.result)"
    Write-Output "route_complete=$($trace.route_complete.ToString().ToLowerInvariant())"
    Write-Output "tst02_order=process_enter,test_result,process_exit"
    Write-Output "ordinary_private_access=false"
}
finally {
    Pop-Location
}
