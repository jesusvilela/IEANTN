@echo off
rem Runs in the GUEST at every boot: verify the previous power cut, then loop until the next one.
cd /d C:\plbench
if exist C:\plbench\bench (
    python -I plbench.py C:\plbench\IEANTN verify C:\plbench\bench >> C:\plbench\boot.log 2>&1
) else (
    python -I plbench.py C:\plbench\IEANTN setup C:\plbench\bench >> C:\plbench\boot.log 2>&1
)
python -I plbench.py C:\plbench\IEANTN loop C:\plbench\bench >> C:\plbench\boot.log 2>&1
