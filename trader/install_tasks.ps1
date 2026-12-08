param([switch]$Apply,[switch]$OnlyIntraday)
$ErrorActionPreference='Stop'
$traderDir='E:/XUNTIAN/workspace/trader'
$now=Get-Date
$existing=Get-ScheduledTask -TaskName 'Xuntian-J-Limit-Calls-Daily'
$specs=@(
    @{Name='Xuntian-Trader-Evening'; Python='E:/Xuntian-Compute/experiments/20261026-qlib-native-v1/venv/Scripts/pythonw.exe'; Arguments='-B -X utf8 "E:/XUNTIAN/workspace/trader/evening.py"'; Times=@('21:05'); Limit=300},
    @{Name='Xuntian-Trader-Opening'; Python='E:/Xuntian-Compute/paperlab-rqalpha642-20261023/Scripts/pythonw.exe'; Arguments='-B -X utf8 "E:/XUNTIAN/workspace/trader/run.py" open'; Times=@('09:25','09:30'); Limit=10},
    @{Name='Xuntian-Trader-Intraday'; Python='E:/Xuntian-Compute/paperlab-rqalpha642-20261023/Scripts/pythonw.exe'; Arguments='-B -X utf8 "E:/XUNTIAN/workspace/trader/run.py" intraday --watch'; Times=@('09:15','13:00'); Limit=240}
)
if($OnlyIntraday){$specs=@($specs | Where-Object {$_.Name -eq 'Xuntian-Trader-Intraday'})}
if(-not $Apply){
    $specs | ForEach-Object { [pscustomobject]@{TaskName=$_.Name;Times=$_.Times -join ', ';Arguments=$_.Arguments;Mode='Preview; no scheduled task changed'} }
    return
}
if($now.Date -eq [datetime]'2026-11-06' -and $now.Hour -lt 21){throw '首发保护：2026-11-06 21:00之前不修改每日任务配置'}
$principal=New-ScheduledTaskPrincipal -UserId $existing.Principal.UserId -LogonType Interactive -RunLevel Limited
foreach($spec in $specs){
    $old=Get-ScheduledTask -TaskName $spec.Name -ErrorAction SilentlyContinue
    if($old -and ($old.Actions.Execute -ne $spec.Python -or $old.Actions.Arguments -ne $spec.Arguments)){
        throw "同名任务配置不同，保留现状：$($spec.Name)"
    }
    $action=New-ScheduledTaskAction -Execute $spec.Python -Argument $spec.Arguments -WorkingDirectory $traderDir
    $triggers=@($spec.Times | ForEach-Object {
        if($spec.Name -eq 'Xuntian-Trader-Intraday'){
            $start=[datetime]'2026-11-09'+[timespan]::Parse($_)
            $trigger=New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday,Tuesday,Wednesday,Thursday,Friday -At $start
            $duration=if($_ -eq '09:15'){New-TimeSpan -Minutes 136}else{New-TimeSpan -Minutes 121}
            $trigger.Repetition=(New-ScheduledTaskTrigger -Once -At $start -RepetitionInterval (New-TimeSpan -Minutes 1) -RepetitionDuration $duration).Repetition
            $trigger
            return
        }
        $start=$now.Date.Add([timespan]::Parse($_))
        if($spec.Name -eq 'Xuntian-Trader-Evening' -and $start -le $now){
            $start=$start.AddDays(1)
        }
        if($spec.Name -eq 'Xuntian-Trader-Opening' -and $start -lt [datetime]'2026-11-09'){
            $start=[datetime]'2026-11-09'+[timespan]::Parse($_)
        }
        New-ScheduledTaskTrigger -Daily -At $start
    })
    if($spec.Name -eq 'Xuntian-Trader-Evening'){
        $triggers+=@('10:00','14:00','18:00','20:00' | ForEach-Object {
            New-ScheduledTaskTrigger -Weekly -DaysOfWeek Saturday,Sunday -At $_
        })
    }
    $settingsArgs=@{MultipleInstances='IgnoreNew';AllowStartIfOnBatteries=$true;DontStopIfGoingOnBatteries=$true;ExecutionTimeLimit=(New-TimeSpan -Minutes $spec.Limit)}
    # A missed morning trigger must not become a late-session opening-price fill.
    if($spec.Name -eq 'Xuntian-Trader-Evening'){$settingsArgs.StartWhenAvailable=$true}
    $settings=New-ScheduledTaskSettingsSet @settingsArgs
    Register-ScheduledTask -TaskName $spec.Name -Action $action -Trigger $triggers -Settings $settings -Principal $principal -Force | Select-Object TaskName,State
}
