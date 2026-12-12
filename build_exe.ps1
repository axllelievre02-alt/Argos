param(
    [switch]$SkipInstall
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

if (-not $SkipInstall) {
    python -m pip install --upgrade pip
    python -m pip install -r requirements.txt
    python -m pip install pyinstaller==6.21.0
}

python -m PyInstaller `
    --noconfirm `
    --clean `
    --onefile `
    --noconsole `
    --name "Argos" `
    --icon "NONE" `
    --add-data "web;web" `
    --collect-submodules "faster_whisper" `
    --collect-submodules "ctranslate2" `
    --collect-submodules "av" `
    --collect-submodules "huggingface_hub" `
    --collect-submodules "pypdfium2" `
    --collect-submodules "PIL" `
    argos_launcher.py

$built = Join-Path $root "dist\Argos.exe"
if (-not (Test-Path -LiteralPath $built)) {
    throw "La compilation n'a pas produit $built"
}

Copy-Item -LiteralPath $built -Destination (Join-Path $root "Argos.exe") -Force
Write-Host ""
Write-Host "ARGOS est prêt : $root\Argos.exe"
