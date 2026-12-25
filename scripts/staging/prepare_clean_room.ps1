[CmdletBinding()]
param(
    [string]$StagingDir = (Join-Path $env:TEMP "smart-parking-staging"),
    [switch]$BuildFrontend,
    [string]$ModelPath = "",
    # Deprecated for passing real secrets on CLI (avoid exposing secrets in shell history);
    # pass a placeholder or omit and set $env:APP_EXTERNAL_API_KEY interactively before launch.
    [string]$ExternalApiKey = ""
)

$ErrorActionPreference = "Stop"

$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$venvPython = Join-Path $repoRoot ".venv\Scripts\python.exe"
$repoFrontendDir = Join-Path $repoRoot "apps\frontend"
$repoFrontendDist = Join-Path $repoFrontendDir "dist"
$stagingFrontendDist = Join-Path $StagingDir "apps\frontend\dist"

if (Test-Path $StagingDir) {
    Write-Host "Removing existing staging directory: $StagingDir"
    Remove-Item -Path $StagingDir -Recurse -Force
}
New-Item -ItemType Directory -Path $StagingDir -Force | Out-Null

$zipPath = Join-Path $env:TEMP ("smart-parking-archive-" + [Guid]::NewGuid().ToString("N") + ".zip")
try {
    Push-Location $repoRoot
    try {
        & git archive --format=zip --output $zipPath HEAD
        if ($LASTEXITCODE -ne 0) {
            throw "git archive failed with exit code $LASTEXITCODE"
        }
    }
    finally {
        Pop-Location
    }

    Expand-Archive -Path $zipPath -DestinationPath $StagingDir -Force
}
finally {
    if (Test-Path $zipPath) {
        Remove-Item -Path $zipPath -Force
    }
}

if ($BuildFrontend) {
    Push-Location $repoFrontendDir
    try {
        & npm ci
        if ($LASTEXITCODE -ne 0) {
            throw "npm ci failed with exit code $LASTEXITCODE"
        }
        & npm run build
        if ($LASTEXITCODE -ne 0) {
            throw "npm run build failed with exit code $LASTEXITCODE"
        }
    }
    finally {
        Pop-Location
    }

    if (Test-Path $stagingFrontendDist) {
        Remove-Item -Path $stagingFrontendDist -Recurse -Force
    }
    New-Item -ItemType Directory -Path (Split-Path -Parent $stagingFrontendDist) -Force | Out-Null
    Copy-Item -Path $repoFrontendDist -Destination $stagingFrontendDist -Recurse -Force
}
elseif (Test-Path (Join-Path $repoFrontendDist "index.html")) {
    if (Test-Path $stagingFrontendDist) {
        Remove-Item -Path $stagingFrontendDist -Recurse -Force
    }
    New-Item -ItemType Directory -Path (Split-Path -Parent $stagingFrontendDist) -Force | Out-Null
    Copy-Item -Path $repoFrontendDist -Destination $stagingFrontendDist -Recurse -Force
}
else {
    Write-Warning "Frontend dist not found at $repoFrontendDist; pass -BuildFrontend to build it."
}

if (-not [string]::IsNullOrWhiteSpace($ModelPath)) {
    if (-not (Test-Path $ModelPath)) {
        throw "Model file not found: $ModelPath"
    }
    $stagingModelsDir = Join-Path $StagingDir "models"
    New-Item -ItemType Directory -Path $stagingModelsDir -Force | Out-Null
    Copy-Item -Path $ModelPath -Destination (Join-Path $stagingModelsDir "yolo.onnx") -Force
}

if (-not (Test-Path $venvPython)) {
    throw "Virtual environment Python not found: $venvPython"
}

$pythonVersion = & $venvPython --version
if ($LASTEXITCODE -ne 0) {
    throw "Failed to run $venvPython --version"
}
Write-Host "Using Python: $pythonVersion ($venvPython)"
Write-Host "Clean-room staging prepared at: $StagingDir"
Write-Host ""
Write-Host "Run Smart Parking in clean-room staging with:"
Write-Host "  Set-Location `"$StagingDir`""
Write-Host "  `$env:APP_DB_PATH = `"$StagingDir\data\parking.db`""
if (-not [string]::IsNullOrWhiteSpace($ExternalApiKey)) {
    Write-Warning "Do not pass real secrets via -ExternalApiKey on the command line; set `$env:APP_EXTERNAL_API_KEY in your shell session instead."
    Write-Host "  # Provide your ExternalApiKey via `$env:APP_EXTERNAL_API_KEY before launching:"
    Write-Host "  `$env:APP_EXTERNAL_API_KEY = `"<your-external-api-key>`""
}
Write-Host "  `$env:PYTHONPATH = `"$StagingDir`""
Write-Host "  & `"$venvPython`" -m apps.desktop.launcher"
