# Hyper-V hard power-off loop for plbench.py. Run on the HOST, elevated.
#
#   .\hyperv-powerloss.ps1 -VMName ieantn-pl -Rounds 50
#
# The guest must already have, at C:\plbench:
#   python (3.13) on PATH, a clone of IEANTN at C:\plbench\IEANTN with requirements-dev installed,
#   plbench.py, and guest-boot.cmd registered as a startup task (see guest-setup.ps1).
# Each round: start the VM, wait for the guest heartbeat, let the loop run for a random
# 20-90 s, then Stop-VM -TurnOff, which discards guest memory and its cache (a power cut for the
# guest; the host's own cache is not cut, so this approximates rather than equals pulling a plug).
# The guest verifies at the next boot, before looping again. Results are read at the end by
# mounting the guest disk read-only on the host.
param(
    [Parameter(Mandatory)] [string] $VMName,
    [int] $Rounds = 50,
    [int] $MinSeconds = 20,
    [int] $MaxSeconds = 90
)
$ErrorActionPreference = 'Stop'

function Wait-Heartbeat([string] $Name, [int] $TimeoutSeconds = 600) {
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        $hb = (Get-VMIntegrationService -VMName $Name -Name 'Heartbeat').PrimaryStatusDescription
        if ($hb -eq 'OK') { return }
        Start-Sleep -Seconds 2
    }
    throw "guest $Name did not report a heartbeat within $TimeoutSeconds s"
}

for ($i = 1; $i -le $Rounds; $i++) {
    if ((Get-VM -Name $VMName).State -ne 'Off') { Stop-VM -Name $VMName -TurnOff -Force }
    Start-VM -Name $VMName
    Wait-Heartbeat $VMName
    # Boot, logon task start, verify and the first transactions all happen in this window.
    $wait = Get-Random -Minimum $MinSeconds -Maximum ($MaxSeconds + 1)
    Start-Sleep -Seconds $wait
    Stop-VM -Name $VMName -TurnOff -Force
    Write-Host ("round {0}/{1}: power cut after {2} s" -f $i, $Rounds, $wait)
}

# One last boot so the final cut is verified too, then stop cleanly to read the results.
Start-VM -Name $VMName
Wait-Heartbeat $VMName
Start-Sleep -Seconds 60
Stop-VM -Name $VMName -Force   # graceful shutdown

$vhd = (Get-VMHardDiskDrive -VMName $VMName | Select-Object -First 1).Path
$mounted = Mount-VHD -Path $vhd -ReadOnly -Passthru
try {
    $letter = ($mounted | Get-Disk | Get-Partition | Get-Volume |
               Where-Object { Test-Path "$($_.DriveLetter):\plbench" } | Select-Object -First 1).DriveLetter
    if (-not $letter) { throw "no volume with \plbench found on $vhd" }
    Copy-Item "$($letter):\plbench\plbench-results.jsonl" -Destination "$PSScriptRoot\plbench-results.jsonl" -Force
} finally {
    Dismount-VHD -Path $vhd
}
$results = Get-Content "$PSScriptRoot\plbench-results.jsonl" | ForEach-Object { $_ | ConvertFrom-Json }
$results | Group-Object verdict | Format-Table Count, Name -AutoSize
Write-Host "results copied to $PSScriptRoot\plbench-results.jsonl"
