"""Power-loss bench for the node transaction journal. Cross-platform.

usage: plbench.py <repo> setup  <dir>
       plbench.py <repo> loop   <dir>       # run until the power goes
       plbench.py <repo> verify <dir>       # after reboot: recover, then check

Each generation is one transaction that rewrites five canonical files and
creates one new directory, so it exercises file data and directory entries.
`log.txt` (outside the edit surface, fsynced per line) records
"begin N" before and "done N" after each transaction. After a crash, recovery
must leave every file at one generation G with G == last done or G == last
begun. Anything else -- mixed generations, a missing file, recovery reporting
success over a torn tree -- is a FAIL. Recovery refusing is reported, not
counted as success.
"""
import contextlib
import io
import json
import os
import pathlib
import sys
import time

repo, command, root = pathlib.Path(sys.argv[1]), sys.argv[2], pathlib.Path(sys.argv[3]).resolve()
sys.path.insert(0, str(repo / "scripts"))
import ieantn  # noqa: E402

NODE = root / "IEANTN" / "Nodes" / "A" / "v1"
FILES = ["Conclusions.lean"] + [f"extra{i}.txt" for i in range(4)]
LOG = root / "log.txt"


def log(line: str) -> None:
    with open(LOG, "a", encoding="ascii") as handle:
        handle.write(line + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def generation_files(n: int) -> None:
    ieantn._node_mkdir(NODE)
    for name in FILES:
        ieantn._node_write(NODE / name, f"generation {n}\n" + "x" * 4096 * (1 + n % 3))
    ieantn._node_mkdir(NODE / f"gen{n}")


def setup() -> None:
    (root / "IEANTN" / "Nodes").mkdir(parents=True)
    ieantn._set_root(root)
    edit = ieantn.checked_node_edit(lambda: generation_files(0) or True)
    assert edit()
    log("begin 0"); log("done 0")


def loop() -> None:
    ieantn._set_root(root)
    n = last("done") + 1
    while True:
        log(f"begin {n}")
        with contextlib.redirect_stdout(io.StringIO()):
            ok = ieantn.checked_node_edit(lambda: generation_files(n) or True)()
        if not ok:
            sys.exit(f"transaction {n} failed without a crash")
        log(f"done {n}")
        n += 1


def last(kind: str) -> int:
    values = [int(l.split()[1]) for l in LOG.read_text(encoding="ascii", errors="replace").splitlines()
              if l.startswith(kind + " ") and l.split()[1].isdigit()]
    return max(values, default=-1)


def verify() -> None:
    ieantn._set_root(root)
    out = io.StringIO()
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            recovered = ieantn.recover_node_edit()
        status = "ok" if recovered else "refused"
    except (OSError, ValueError) as exc:
        status, out = "refused", io.StringIO(str(exc))
    seen = {}
    for name in FILES:
        path = NODE / name
        seen[name] = (path.read_text(encoding="utf-8").splitlines() or ["<empty>"])[0] \
            if path.exists() else "<missing>"
    gens = {v.split()[1] for v in seen.values() if v.startswith("generation ")}
    done, begun = last("done"), last("begin")
    if status != "ok":
        verdict = "REFUSED"
    elif len(gens) != 1 or any(v.startswith("<") for v in seen.values()):
        verdict = "FAIL-torn"
    else:
        g = int(gens.pop())
        verdict = "PASS" if g in (done, begun) else f"FAIL-generation {g} not in ({done},{begun})"
        if verdict == "PASS" and not (NODE / f"gen{g}").is_dir():
            verdict = f"FAIL-directory gen{g} missing"
    result = {"time": time.strftime("%Y-%m-%dT%H:%M:%S"), "verdict": verdict, "recovery": status,
              "message": out.getvalue().strip()[-200:], "done": done, "begun": begun, "files": seen}
    with open(root.parent / "plbench-results.jsonl", "a", encoding="utf-8") as handle:
        handle.write(json.dumps(result) + "\n")
    print(json.dumps(result))
    sys.exit(0 if verdict in ("PASS",) else 1)


{"setup": setup, "loop": loop, "verify": verify}[command]()
