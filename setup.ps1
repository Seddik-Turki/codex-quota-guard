[CmdletBinding()]
param(
    [Guid]$ThreadId = $env:CODEX_THREAD_ID,
    [string]$Workspace = (Get-Location).Path,
    [switch]$AutoResume,
    [ValidateRange(5,99)][int]$Reserve = 5,
    [ValidateRange(0,100)][int]$Priority = 0,
    [switch]$Uninstall
)
$ErrorActionPreference = 'Stop'
if (!$ThreadId -or $ThreadId -eq [Guid]::Empty) { throw 'Pass -ThreadId with the target Codex thread UUID.' }
$id = $ThreadId.ToString('D')
$task = "CodexQuotaGuard-$id"
$folder = Join-Path $env:LOCALAPPDATA "CodexQuotaGuard\$id"
$python = python -c "import sys; print(sys.executable)"
if ($LASTEXITCODE -ne 0) { throw 'Python is required.' }
$windowless = Join-Path (Split-Path $python) 'pythonw.exe'
if (!(Test-Path -LiteralPath $windowless)) { throw 'pythonw.exe is required.' }
$installer = Join-Path $PSScriptRoot 'setup_guard.py'
$old = Get-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue
if ($old -and ($old.Actions.WorkingDirectory -ne $folder -or !(Test-Path -LiteralPath "$folder\install.json"))) {
    throw 'Unexpected task ownership. Review the existing installation.'
}
if ($Uninstall) {
    & $python $installer $id $Workspace --remove
    if ($LASTEXITCODE -ne 0) { throw 'Hook removal failed. The monitor was left alone.' }
    if ($old) {
        Stop-ScheduledTask -TaskName $task
        Unregister-ScheduledTask -TaskName $task -Confirm:$false
    }
    Write-Output "Removed hooks and task. Local state retained in $folder"
    return
}
& $python -c "import tkinter, sys; assert sys.version_info >= (3, 10)"
if ($LASTEXITCODE -ne 0) { throw 'Use Python 3.10+ with Tk.' }
$work = (Resolve-Path -LiteralPath $Workspace).Path
$options = @('--reserve', "$Reserve", '--priority', "$Priority")
if ($AutoResume) { $options += '--resume' }
if ($old) {
    Stop-ScheduledTask -TaskName $task
    $deadline = [DateTime]::UtcNow.AddSeconds(15)
    while ((Get-ScheduledTask -TaskName $task).State -in 'Running', 'Queued') {
        if ([DateTime]::UtcNow -ge $deadline) { throw 'Previous monitor is still stopping. Retry setup.' }
        Start-Sleep -Milliseconds 250
    }
}
try {
    & $python $installer $id $work @options
    if ($LASTEXITCODE -ne 0) { throw 'Installation failed.' }
    $user = [Security.Principal.WindowsIdentity]::GetCurrent().Name
    $action = New-ScheduledTaskAction -Execute $windowless -Argument ('"'+$folder+'\guard.py" monitor') -WorkingDirectory $folder
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User $user
    $principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 10 -RestartInterval (New-TimeSpan -Minutes 1)
    Register-ScheduledTask -TaskName $task -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Force | Out-Null
} finally {
    if (Get-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue) { Start-ScheduledTask -TaskName $task }
}
# IgnoreNew can discard a start request during a Windows task transition.
Start-Sleep -Seconds 2
if ((Get-ScheduledTask -TaskName $task).State -eq 'Ready') {
    Start-ScheduledTask -TaskName $task
    Start-Sleep -Seconds 2
}
if ((Get-ScheduledTask -TaskName $task).State -ne 'Running') {
    throw 'Monitor did not stay running. Check Task Scheduler and rerun setup.'
}
Write-Output "Installed in $folder. Review the three gate.py entries in Codex /hooks and fully restart the app."
