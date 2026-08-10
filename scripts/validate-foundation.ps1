$ErrorActionPreference = "Stop"
$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path

Push-Location $projectRoot
try {
    $venvPython = Join-Path $projectRoot ".venv\Scripts\python.exe"
    $pythonCommand = if (Test-Path -LiteralPath $venvPython) { $venvPython } else { "python" }
    $testArtifacts = Join-Path $projectRoot ".test-artifacts"
    New-Item -ItemType Directory -Force -Path $testArtifacts | Out-Null
    $testTemp = Join-Path $testArtifacts ("tmp-" + [guid]::NewGuid().ToString("N"))
    & $pythonCommand -m pytest apps/api/tests packages/contracts/tests services/simulator/tests `
        --basetemp $testTemp `
        -p no:cacheprovider
    if ($LASTEXITCODE -ne 0) { throw "pytest failed with exit code $LASTEXITCODE" }
    docker compose --env-file .env.example config --quiet
    if ($LASTEXITCODE -ne 0) { throw "docker compose config failed with exit code $LASTEXITCODE" }
}
finally {
    Pop-Location
}
