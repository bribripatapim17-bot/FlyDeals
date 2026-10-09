# Lance un scan en local et ajoute la sortie a logs\scan-AAAA-MM-JJ.log
#   .\run_local.ps1                 scan normal (envoie les alertes)
#   .\run_local.ps1 -DryRun         affiche ce qui serait envoye, sans rien envoyer
#   .\run_local.ps1 -Limit 30       nombre max de requetes Google pour ce run
param(
    [switch]$DryRun,
    [int]$Limit = 0
)

Set-Location $PSScriptRoot
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
New-Item -ItemType Directory -Force "logs" | Out-Null

$py = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) {
    Write-Error "Environnement Python introuvable. Lance d'abord : python -m venv .venv ; .\.venv\Scripts\pip install -e ."
    exit 2
}

$argsList = @("-m", "flightbot")
if ($DryRun) { $argsList += "--dry-run" }
if ($Limit -gt 0) { $argsList += @("--limit", "$Limit") }

$log = Join-Path $PSScriptRoot ("logs\scan-{0}.log" -f (Get-Date -Format "yyyy-MM-dd"))
$utf8 = New-Object System.Text.UTF8Encoding($false)
# Tee-Object ecrit en UTF-16 sous Windows PowerShell 5.1 : on ajoute au log nous-memes, en UTF-8.
function Write-Log([string]$line) { [System.IO.File]::AppendAllText($log, $line + "`r`n", $utf8) }
Write-Log "=== $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') ==="

$ErrorActionPreference = "Continue"
& $py @argsList 2>&1 | ForEach-Object { $line = "$_"; $line; Write-Log $line }
exit $LASTEXITCODE
