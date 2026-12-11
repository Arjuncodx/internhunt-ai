# Optional: start InternSearch automatically (hidden, in the background) every time you log in to Windows,
# so the hourly find-and-apply cycle keeps running without opening start.bat.
#   Install:  powershell -ExecutionPolicy Bypass -File setup_autostart.ps1
#   Remove:   powershell -ExecutionPolicy Bypass -File setup_autostart.ps1 -Remove
param([switch]$Remove)
$name = "InternSearch"
if ($Remove) {
    Unregister-ScheduledTask -TaskName $name -Confirm:$false -ErrorAction SilentlyContinue
    Write-Host "Removed the '$name' startup task."
    exit
}
$dir = $PSScriptRoot
$pythonw = (Get-Command pythonw.exe -ErrorAction Stop).Source
$action = New-ScheduledTaskAction -Execute $pythonw -Argument "-m hunter web" -WorkingDirectory $dir
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 5)
Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Settings $settings -Description "InternSearch hourly job search and applications" -Force | Out-Null
Start-ScheduledTask -TaskName $name
Write-Host "Done. InternSearch now starts at every login. Open http://127.0.0.1:8000 to see it."
