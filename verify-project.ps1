$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$manifestPath = Join-Path $root "recovery_manifest.json"
if (-not (Test-Path -LiteralPath $manifestPath)) {
    throw "Manifeste de récupération introuvable."
}
$manifest = Get-Content -LiteralPath $manifestPath -Raw | ConvertFrom-Json
$missing = [System.Collections.Generic.List[string]]::new()
$present = [System.Collections.Generic.List[string]]::new()

foreach ($relative in $manifest.required_files + $manifest.required_test_files) {
    $path = Join-Path $root $relative
    if (Test-Path -LiteralPath $path) {
        $present.Add($relative)
    } else {
        $missing.Add($relative)
    }
}

[PSCustomObject]@{
    Project = $root
    Present = $present.Count
    Missing = @($missing)
    Status = if ($missing.Count -eq 0) { "COMPLETE" } else { "INCOMPLETE" }
} | ConvertTo-Json -Depth 4

if ($missing.Count -ne 0) {
    exit 1
}
