param(
    [switch]$ImportHostModels,
    [switch]$PullExpected
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$modelsRoot = Join-Path $root "models"
$ollamaModels = Join-Path $modelsRoot "ollama"
$whisperModels = Join-Path $modelsRoot "whisper"
$database = Join-Path $root "data\argos.sqlite3"
$workspace = $root

New-Item -ItemType Directory -Force -Path $modelsRoot, $ollamaModels, $whisperModels, (Join-Path $root "data") | Out-Null

$hostOllamaSource = $env:OLLAMA_MODELS
if (-not $hostOllamaSource) {
    $hostOllamaSource = Join-Path $env:USERPROFILE ".ollama\models"
}
if (Test-Path -LiteralPath $hostOllamaSource) {
    $resolvedHostSource = (Resolve-Path -LiteralPath $hostOllamaSource).Path
    $resolvedOllamaTarget = (Resolve-Path -LiteralPath $ollamaModels).Path
    if ($resolvedHostSource -ne $resolvedOllamaTarget) {
        Write-Host "Synchronisation des modèles Ollama vers $ollamaModels..."
        & robocopy.exe $resolvedHostSource $resolvedOllamaTarget /E /COPY:DAT /R:2 /W:2 /NFL /NDL /NP
        if ($LASTEXITCODE -gt 7) { throw "Impossible de synchroniser le cache Ollama." }
    }
} elseif ($ImportHostModels) {
    throw "Aucune source Ollama locale trouvée : $hostOllamaSource"
}

$whisperSource = Join-Path $env:LOCALAPPDATA "Argos\models"
if (Test-Path -LiteralPath $whisperSource) {
    $resolvedWhisperSource = (Resolve-Path -LiteralPath $whisperSource).Path
    $resolvedWhisperTarget = (Resolve-Path -LiteralPath $whisperModels).Path
    if ($resolvedWhisperSource -ne $resolvedWhisperTarget) {
        Write-Host "Synchronisation du modèle Whisper vers $whisperModels..."
        & robocopy.exe $resolvedWhisperSource $resolvedWhisperTarget /E /COPY:DAT /R:2 /W:2 /NFL /NDL /NP
        if ($LASTEXITCODE -gt 7) { throw "Impossible de synchroniser Whisper." }
    }
}

$env:ARGOS_MODELS = $modelsRoot
$env:ARGOS_OLLAMA_MODELS = $ollamaModels
$env:ARGOS_WHISPER_MODELS = $whisperModels
$env:ARGOS_DATABASE = $database
$env:ARGOS_WORKSPACE = $workspace
$env:OLLAMA_MODELS = $ollamaModels
$env:OLLAMA_HOST = "127.0.0.1:11434"

$ollama = $null
$command = Get-Command "ollama.exe" -ErrorAction SilentlyContinue
if ($command) {
    $ollama = $command.Source
} else {
    $candidates = @(
        (Join-Path $env:LOCALAPPDATA "Programs\Ollama\ollama.exe"),
        (Join-Path $env:ProgramFiles "Ollama\ollama.exe")
    )
    foreach ($candidate in $candidates) {
        if ($candidate -and (Test-Path -LiteralPath $candidate)) {
            $ollama = $candidate
            break
        }
    }
}
if (-not $ollama) {
    throw "Ollama n'est pas installé sur cet ordinateur. Installe Ollama, puis relance ce script."
}

$startedServer = $false
$ollamaServer = $null
$ollamaProcesses = Get-CimInstance Win32_Process -Filter "Name = 'ollama.exe'" -ErrorAction SilentlyContinue |
    Select-Object -ExpandProperty ProcessId
foreach ($processId in $ollamaProcesses) {
    Stop-Process -Id $processId -Force -ErrorAction SilentlyContinue
}
if ($ollamaProcesses) {
    Start-Sleep -Milliseconds 800
}
$ollamaServer = Start-Process -FilePath $ollama -ArgumentList "serve" -PassThru -WindowStyle Hidden
$startedServer = $true
$ready = $false
for ($i = 0; $i -lt 30; $i++) {
    Start-Sleep -Milliseconds 500
    try {
        Invoke-RestMethod "http://127.0.0.1:11434/api/tags" -TimeoutSec 2 | Out-Null
        $ready = $true
        break
    } catch {}
}
if (-not $ready) {
    throw "Ollama n'a pas démarré avec le cache portable sur le port 11434."
}

if ($PullExpected) {
    $manifestPath = Join-Path $modelsRoot "portable-models.json"
    $manifest = Get-Content -LiteralPath $manifestPath -Raw | ConvertFrom-Json
    $uniqueModels = @($manifest.models.PSObject.Properties.Value | Sort-Object -Unique)
    foreach ($model in $uniqueModels) {
        Write-Host "Téléchargement explicite du modèle $model..."
        & $ollama pull $model
        if ($LASTEXITCODE -ne 0) {
            throw "Échec du téléchargement du modèle $model."
        }
    }
}

$python = $null
$pythonCommand = Get-Command "python.exe" -ErrorAction SilentlyContinue
if ($pythonCommand) {
    $python = $pythonCommand.Source
} else {
    $pyCommand = Get-Command "py.exe" -ErrorAction SilentlyContinue
    if ($pyCommand) {
        $python = $pyCommand.Source
    }
}
if (-not $python) {
    throw "Python n'est pas installé ou n'est pas dans PATH."
}

Set-Location $root
if ((Split-Path -Leaf $python) -eq "py.exe") {
    & $python -3 -m argos
} else {
    & $python -m argos
}
$exitCode = $LASTEXITCODE

if ($startedServer -and $ollamaServer -and -not $ollamaServer.HasExited) {
    Stop-Process -Id $ollamaServer.Id -Force
}
exit $exitCode
