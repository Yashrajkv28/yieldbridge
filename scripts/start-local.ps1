param(
    [ValidatePattern('^[a-z0-9][a-z0-9_-]*$')]
    [string] $ComposeProjectName = "yieldbridge"
)

$ErrorActionPreference = "Stop"

$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$envFile = Join-Path $projectRoot ".env"
$exampleFile = Join-Path $projectRoot ".env.example"

if (-not (Test-Path -LiteralPath $envFile)) {
    Copy-Item -LiteralPath $exampleFile -Destination $envFile
}

function New-RandomHex([int] $byteCount) {
    $bytes = New-Object byte[] $byteCount
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try {
        $rng.GetBytes($bytes)
    }
    finally {
        $rng.Dispose()
    }
    return ([System.BitConverter]::ToString($bytes)).Replace("-", "").ToLowerInvariant()
}

$lines = [System.Collections.Generic.List[string]](Get-Content -LiteralPath $envFile)
$requiredSecrets = @{
    "POSTGRES_PASSWORD" = (New-RandomHex 24)
    "YB_APP_PASSWORD" = (New-RandomHex 24)
    "YB_TRUTH_PASSWORD" = (New-RandomHex 24)
    "JWT_SECRET" = (New-RandomHex 32)
    "AUTH_DEMO_PASSWORD" = (New-RandomHex 16)
    "SIMULATOR_SERVICE_TOKEN" = (New-RandomHex 32)
    "BLINDING_SECRET_VERSIONED" = (New-RandomHex 32)
    "MQTT_HMAC_SECRET" = (New-RandomHex 32)
}

foreach ($name in $requiredSecrets.Keys) {
    $replacement = "$name=$($requiredSecrets[$name])"
    $index = -1
    for ($i = 0; $i -lt $lines.Count; $i++) {
        if ($lines[$i] -match "^$([regex]::Escape($name))=(.*)$") {
            $index = $i
            if ([string]::IsNullOrWhiteSpace($Matches[1])) {
                $lines[$i] = $replacement
            }
            break
        }
    }
    if ($index -lt 0) {
        $lines.Add($replacement)
    }
}

Set-Content -LiteralPath $envFile -Value $lines -Encoding utf8
Push-Location $projectRoot
try {
    docker compose -p $ComposeProjectName up --build -d
    docker compose -p $ComposeProjectName ps
}
finally {
    Pop-Location
}
