param([switch]$Collect)
$ErrorActionPreference='Stop'
$work='E:/XUNTIAN/workspace'
$python='E:/Xuntian-Compute/paperlab-rqalpha642-20261023/Scripts/python.exe'
$market="$work/private/research/market-patterns-20261105"
if ($Collect) {
    if ((Get-Date).Hour -lt 15) { return }
    Push-Location "$market/forward"
    try {
        # Use the original capture and observation layout without starting the paper ledger.
        & $python -B -X utf8 -c "import paper_daily as p, gzip, json, os; b=p.capture(); path=p.OBS/(b['day']+'T'+b['observed_at'][11:19].replace(':','')+'.json.gz'); p.OBS.mkdir(exist_ok=True); tmp=path.with_suffix('.part'); f=gzip.open(tmp,'wt',encoding='utf8'); json.dump(b,f,ensure_ascii=False); f.close(); os.replace(tmp,path)"
        $quoteExit=$LASTEXITCODE
    } finally { Pop-Location }
    & $python -B -X utf8 "$market/capture_j_daily.py"
    if ($quoteExit -or $LASTEXITCODE) {exit 1}
    return
}
$disabled=@('Xuntian-B-v31-supp11','Xuntian-J-Limit-Calls-Daily','Xuntian-Trader-Evening','Xuntian-Trader-Intraday','Xuntian-Trader-Opening','Xuntian-Trader-Publish-20261110','Xuntian-Trader-Sources-20261110')
foreach ($name in $disabled) {
    $task=Get-ScheduledTask -TaskName $name -TaskPath '\'
    Disable-ScheduledTask -InputObject $task | Out-Null
    if ($task.State -eq 'Running') {Stop-ScheduledTask -InputObject $task}
}
Get-CimInstance Win32_Process | Where-Object { $_.Name -match '^pythonw?\.exe$' -and $_.CommandLine -match 'XUNTIAN[\\/]workspace[\\/]trader[\\/]rule29[\\/]model_replay_(supervisor|worker)\.py' } | ForEach-Object { Stop-Process -Id $_.ProcessId -ErrorAction SilentlyContinue }
# Keep the two collection branches of the mixed daily task at its original time.
$old=Get-ScheduledTask -TaskName 'Xuntian-J-Limit-Calls-Daily'
$action=New-ScheduledTaskAction -Execute 'powershell.exe' -Argument ('-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "'+$PSCommandPath+'" -Collect')
$settings=$old.Settings
$settings.Enabled=$true
Register-ScheduledTask -TaskName 'Xuntian-Market-J-Collection' -Action $action -Trigger $old.Triggers -Settings $settings -Principal $old.Principal -Force | Out-Null
Get-ScheduledTask -TaskName 'Xuntian-*' | Sort-Object TaskName | Select-Object TaskName,State
