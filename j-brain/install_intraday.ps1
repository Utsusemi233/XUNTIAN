param([switch]$Apply)
$ErrorActionPreference='Stop'
$taskName='Xuntian-J-Intraday-Capture'
$python='E:/XUNTIAN/workspace/private/runtime/paperlab-py31215/Scripts/pythonw.exe'
$script='E:/XUNTIAN/workspace/j-brain/intraday_capture.py'
$arguments='-B -X utf8 "'+$script+'"'
$minutes=@(555..690 | Where-Object { ($_-555)%15 -eq 0 })+@(780..900 | Where-Object { ($_-780)%15 -eq 0 })
$times=@($minutes | ForEach-Object { '{0:00}:{1:00}' -f [int][math]::Floor($_/60),($_%60) })
if(-not $Apply){[PSCustomObject]@{Task=$taskName;Times=$times;Python=$python;Arguments=$arguments};return}
$old=Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
if($old -and ($old.Actions.Execute -ne $python -or $old.Actions.Arguments -ne $arguments)){
    throw '同名任务属于其他入口，保留原状。'
}
$action=New-ScheduledTaskAction -Execute $python -Argument $arguments -WorkingDirectory 'E:/XUNTIAN/workspace'
$triggers=@($times | ForEach-Object {New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday,Tuesday,Wednesday,Thursday,Friday -At $_})
$settings=New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
$principal=New-ScheduledTaskPrincipal -UserId ([Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $triggers -Settings $settings -Principal $principal -Force | Select-Object TaskName,State
Get-ScheduledTaskInfo -TaskName $taskName | Select-Object LastRunTime,NextRunTime,LastTaskResult
