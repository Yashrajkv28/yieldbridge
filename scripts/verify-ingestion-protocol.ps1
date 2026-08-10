$ErrorActionPreference = "Stop"
$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path

Push-Location $projectRoot
try {
    docker compose exec -T api python -m yieldbridge_api.ingestion_probe
    if ($LASTEXITCODE -ne 0) { throw "Ingestion integration probe failed with exit code $LASTEXITCODE" }
}
finally {
    Pop-Location
}
