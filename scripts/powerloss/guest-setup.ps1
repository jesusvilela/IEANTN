# Run once in the GUEST, elevated, after copying plbench.py and guest-boot.cmd to C:\plbench
# and cloning IEANTN to C:\plbench\IEANTN (pip install -r requirements-dev.txt).
# Registers the bench to start at boot as SYSTEM, so no logon is needed.
$ErrorActionPreference = 'Stop'
$action = New-ScheduledTaskAction -Execute 'C:\plbench\guest-boot.cmd'
$trigger = New-ScheduledTaskTrigger -AtStartup
$principal = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -RunLevel Highest
Register-ScheduledTask -TaskName 'ieantn-plbench' -Action $action -Trigger $trigger `
    -Principal $principal -Force
# Keep Windows from batching our fsyncs differently than a real install would: leave the
# default disk write cache policy alone, and do not enable "turn off write-cache buffer flushing".
Write-Host 'registered ieantn-plbench; it runs at the next boot'
