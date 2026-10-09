# Cree (ou remplace) la tache planifiee Windows qui lance run_local.ps1 toutes les N heures.
#   .\setup_task.ps1                  toutes les heures (recommande : petits runs reguliers, voir README)
#   .\setup_task.ps1 -EveryHours 2    toutes les 2 h
#   .\setup_task.ps1 -Remove          supprime la tache
# La tache tourne sous TON compte, uniquement quand tu es connecte (aucun mot de passe stocke).
param(
    [int]$EveryHours = 1,
    [switch]$Remove
)

$name = "FlightDealsBot"

if ($Remove) {
    Unregister-ScheduledTask -TaskName $name -Confirm:$false
    Write-Host "Tache '$name' supprimee."
    return
}

$script = Join-Path $PSScriptRoot "run_local.ps1"
$action = New-ScheduledTaskAction -Execute "powershell.exe" `
    -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$script`"" `
    -WorkingDirectory $PSScriptRoot
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(2) `
    -RepetitionInterval (New-TimeSpan -Hours $EveryHours) `
    -RepetitionDuration (New-TimeSpan -Days 3650)
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 30)

Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Settings $settings `
    -Description "Flight Deals Bot : scan des vols toutes les $EveryHours h" -Force | Out-Null

Write-Host "Tache '$name' creee : premier scan dans ~2 min, puis toutes les $EveryHours h."
Write-Host "Test immediat : Start-ScheduledTask -TaskName $name   |   Logs : $PSScriptRoot\logs"
