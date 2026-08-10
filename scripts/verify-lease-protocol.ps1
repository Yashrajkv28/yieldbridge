$ErrorActionPreference = "Stop"
$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path

Push-Location $projectRoot
try {
    docker compose exec -T api python -m yieldbridge_api.protocol_probe
    if ($LASTEXITCODE -ne 0) { throw "Lease protocol integration probe failed with exit code $LASTEXITCODE" }
}
finally {
    Pop-Location
}
