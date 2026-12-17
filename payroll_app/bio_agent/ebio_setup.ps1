# Run ONCE on the office server (PowerShell as Administrator), from the folder that holds ebio_agent.py:
#   powershell -ExecutionPolicy Bypass -File .\ebio_setup.ps1
$ErrorActionPreference = 'Stop'
$dir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $dir
$py = (Get-Command python -ErrorAction SilentlyContinue).Source
if (-not $py) { Write-Host 'Python is not installed. Install Python 3.8+ (tick "Add to PATH") and run this again.' -ForegroundColor Red; return }
& $py -m pip install pyodbc
if (-not (Test-Path 'config.json')) {
  Copy-Item 'config.ebio.example.json' 'config.json'
  Write-Host 'config.json created. Open it in Notepad, paste the device key in "api_key", save, then run this script again.' -ForegroundColor Yellow
  notepad config.json
  return
}
Write-Host 'Testing the database and the website (nothing is sent)...' -ForegroundColor Cyan
& $py .\ebio_agent.py --config .\config.json --test
if ($LASTEXITCODE -ne 0) { Write-Host 'TEST FAILED - fix the message above, then run this again. Task not created.' -ForegroundColor Red; return }
$action = New-ScheduledTaskAction -Execute $py -Argument ('"' + (Join-Path $dir 'ebio_agent.py') + '" --config "' + (Join-Path $dir 'config.json') + '"') -WorkingDirectory $dir
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 2)
Register-ScheduledTask -TaskName 'NammaPayroll-eBio-Sync' -Action $action -Trigger $trigger -User 'SYSTEM' -RunLevel Highest -Force | Out-Null
Start-ScheduledTask -TaskName 'NammaPayroll-eBio-Sync'
Start-Sleep -Seconds 20
if (Test-Path 'agent.log') { Write-Host 'Last lines of agent.log:' -ForegroundColor Cyan; Get-Content 'agent.log' -Tail 4 }
Write-Host 'If the lines above show a database error, put sql_user and sql_password in config.json (the task runs as SYSTEM, which may not have Windows access to SQL Server).' -ForegroundColor Yellow
Write-Host 'DONE - punches will be sent every 2 minutes. Log file: agent.log in this folder.' -ForegroundColor Green
