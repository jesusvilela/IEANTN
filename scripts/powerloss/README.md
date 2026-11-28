# Power-loss and crash-state benches for the node transaction journal

Tools for `docs/TRANSACTIONS.md`. None of them run in CI, and none of them write receipts.

| File | What it does | Where |
|---|---|---|
| `workload.py`, `crashstates.py` | Model, not a power cut: strace one transaction, replay it into the crash images POSIX (worst case) or ext4-style ordered metadata allow, then recover each one | Linux, needs `strace` |
| `plbench.py` | Endless transactions plus a post-crash verifier (`setup` / `loop` / `verify`) | any OS |
| `guest-setup.ps1`, `guest-boot.cmd` | Run `plbench.py` at every boot of a Windows Hyper-V guest | guest |
| `hyperv-powerloss.ps1` | Start, wait, `Stop-VM -TurnOff`, repeat, then collect the results from the VHDX | host, elevated |

## Crash-state model (Linux)

```bash
python3 scripts/powerloss/workload.py setup /tmp/fx
tar -C /tmp/fx -cf /tmp/snap.tar .
strace -f -y -xx -s 100000000 -o /tmp/trace.txt \
  -e trace=openat,open,creat,write,pwrite64,writev,ftruncate,truncate,fsync,fdatasync,rename,renameat,renameat2,unlink,unlinkat,mkdir,mkdirat,rmdir,fchmod,chmod,fchmodat,lseek,close \
  python3 scripts/powerloss/workload.py run /tmp/fx deprecate
python3 scripts/powerloss/crashstates.py /tmp/trace.txt /tmp/snap.tar /tmp/fx
```

Exit status 1 means some image was recovered to neither the before nor the after tree. For a negative
control, point `IEANTN_SCRIPTS` at a copy of `scripts/` with the fsyncs in `_atomic_bytes`
removed. It should fail.

## Hyper-V hard power-off (Windows)

1. Create a Windows guest named `ieantn-pl` with Python 3.13. In it, clone this repository to
   `C:\plbench\IEANTN`, run `pip install -r requirements-dev.txt`, copy `plbench.py` and
   `guest-boot.cmd` to `C:\plbench`, then run `guest-setup.ps1` elevated.
2. On the host, elevated: `.\hyperv-powerloss.ps1 -VMName ieantn-pl -Rounds 50`.
3. Every verdict should be `PASS`. A `FAIL-*` verdict is a durability bug, and so is a `REFUSED`
   whose message is not a conflict. A missing `gen<N>` directory points at the skipped directory
   fsync on Windows.

`Stop-VM -TurnOff` discards the guest's memory and cache, but not the host's, so this
approximates pulling the plug rather than reproducing it.
