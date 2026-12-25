[CmdletBinding()]
param(
    [string]$EnvFile = "",
    [switch]$BuildFrontend
)

$ErrorActionPreference = "Stop"
$repoRoot = $PSScriptRoot
$venvPython = Join-Path $repoRoot ".venv\Scripts\python.exe"

if (-not (Test-Path $venvPython -PathType Leaf)) {
    Write-Error (@"
Missing Python virtual environment at '$venvPython'.
Create .venv with Python 3.12 first:
  py -3.12 -m venv .venv
  .\.venv\Scripts\python.exe -m pip install --upgrade pip
  .\.venv\Scripts\python.exe -m pip install -e ".[dev,cv]"
"@)
    exit 1
}

$frontendDir = Join-Path $repoRoot "apps\frontend"
$frontendDistIndex = Join-Path $frontendDir "dist\index.html"
if ($BuildFrontend -or -not (Test-Path $frontendDistIndex -PathType Leaf)) {
    if (-not (Get-Command npm -ErrorAction SilentlyContinue)) {
        Write-Error "Node.js / npm is required to build apps/frontend/dist. Install Node 22 LTS and retry."
        exit 1
    }
    Push-Location $frontendDir
    try {
        if (-not (Test-Path (Join-Path $frontendDir "node_modules") -PathType Container)) {
            Write-Host "Installing frontend dependencies (npm ci)..."
            npm ci
            if ($LASTEXITCODE -ne 0) {
                exit $LASTEXITCODE
            }
        }
        Write-Host "Building frontend SPA (npm run build)..."
        npm run build
        if ($LASTEXITCODE -ne 0) {
            exit $LASTEXITCODE
        }
    } finally {
        Pop-Location
    }
}

$defaultEnvPath = Join-Path $repoRoot ".env"
$resolvedEnvFile = ""
if (-not [string]::IsNullOrWhiteSpace($EnvFile)) {
    $candidate = if ([System.IO.Path]::IsPathRooted($EnvFile)) {
        $EnvFile
    } elseif (Test-Path (Join-Path (Get-Location) $EnvFile) -PathType Leaf) {
        Join-Path (Get-Location) $EnvFile
    } else {
        Join-Path $repoRoot $EnvFile
    }
    if (-not (Test-Path $candidate -PathType Leaf)) {
        Write-Error "EnvFile not found: '$EnvFile'"
        exit 1
    }
    $resolvedEnvFile = (Resolve-Path $candidate).Path
} else {
    if (-not (Test-Path $defaultEnvPath -PathType Leaf) -and [string]::IsNullOrWhiteSpace($env:APP_ENV_FILE)) {
        Write-Host "Tip: Copy .env.example to .env to customize local settings."
    } elseif (-not [string]::IsNullOrWhiteSpace($env:APP_ENV_FILE)) {
        $resolvedEnvFile = $env:APP_ENV_FILE
    } elseif (Test-Path $defaultEnvPath -PathType Leaf) {
        $resolvedEnvFile = $defaultEnvPath
    }
}

$hasCustomModelPath = -not [string]::IsNullOrWhiteSpace($env:APP_MODEL_PATH)
if (-not $hasCustomModelPath -and -not [string]::IsNullOrWhiteSpace($resolvedEnvFile) -and (Test-Path $resolvedEnvFile -PathType Leaf)) {
    foreach ($line in Get-Content -Path $resolvedEnvFile -Encoding UTF8) {
        $trimmed = $line.Trim()
        if ($trimmed -match '^(?:export\s+)?APP_MODEL_PATH\s*=\s*(.*)$') {
            $rawModel = $Matches[1].Trim()
            if ($rawModel -match '^["''](.*)["''](?:\s*#.*)?$') {
                $rawModel = $Matches[1].Trim()
            } else {
                $rawModel = ($rawModel -split '\s+#', 2)[0].Trim()
            }
            if (-not [string]::IsNullOrWhiteSpace($rawModel)) {
                $hasCustomModelPath = $true
            }
        }
    }
}

$defaultModelPath = Join-Path $repoRoot "models\yolo.onnx"
if (-not $hasCustomModelPath -and -not (Test-Path $defaultModelPath -PathType Leaf)) {
    Write-Warning "models/yolo.onnx not found and APP_MODEL_PATH is unset; cv_worker will fall back to NullDetector (no vehicle detections)."
}

$hadPrevAppEnvFile = Test-Path Env:APP_ENV_FILE
$prevAppEnvFile = $env:APP_ENV_FILE
$exitCode = 0

Push-Location $repoRoot
try {
    if (-not [string]::IsNullOrWhiteSpace($EnvFile)) {
        $env:APP_ENV_FILE = $resolvedEnvFile
    }
    & $venvPython -m apps.desktop.launcher
    $exitCode = $LASTEXITCODE
} finally {
    Pop-Location
    if (-not [string]::IsNullOrWhiteSpace($EnvFile)) {
        if ($hadPrevAppEnvFile) {
            $env:APP_ENV_FILE = $prevAppEnvFile
        } else {
            Remove-Item Env:APP_ENV_FILE -ErrorAction SilentlyContinue
        }
    }
}

exit $exitCode
