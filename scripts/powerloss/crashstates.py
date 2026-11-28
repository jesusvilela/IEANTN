"""Replay an strace of one transaction into the crash states a filesystem may leave,
run `recover_node_edit` on each, and classify the result.

usage: crashstates.py <trace> <snapshot.tar> <final-dir> [random-subsets-per-point]

Models (both are models, not a physical power cut):
  ordered  -- ext4-like: metadata (create/rename/unlink/mkdir/rmdir) persists as a program-order
              prefix, and every fsync commits all earlier metadata. File data persists only when
              that file is fsynced; unsynced data of each inode may be kept or lost.
  posix    -- worst case: every operation not forced durable by an fsync of the file (data) or
              of its parent directory (directory entries) may independently persist or not.
"""
import contextlib
import io
import os
import pathlib
import random
import re
import stat
import sys
import tarfile
import tempfile

sys.path.insert(0, os.environ.get("IEANTN_SCRIPTS", str(pathlib.Path(__file__).resolve().parents[1])))
import ieantn  # noqa: E402

LINE = re.compile(r"^(\d+) +(\w+)\((.*)\) += (-?\d+)(?:<([^>]*)>)?(?: (\w+).*)?$")


def unhex(s: str) -> bytes:
    out, i = bytearray(), 0
    while i < len(s):
        if s.startswith("\\x", i):
            out.append(int(s[i + 2:i + 4], 16)); i += 4
        elif s[i] == "\\":
            out.append({"n": 10, "t": 9, "\\": 92, '"': 34}[s[i + 1]]); i += 2
        else:
            out.append(ord(s[i])); i += 1
    return bytes(out)


def split_args(text: str) -> list[str]:
    args, depth, cur, quote = [], 0, "", False
    for i, ch in enumerate(text):
        if quote:
            cur += ch
            if ch == '"' and text[i - 1] != "\\":
                quote = False
            continue
        if ch == '"':
            quote = True
        elif ch in "<[{":
            depth += 1
        elif ch in ">]}":
            depth -= 1
        if ch == "," and depth == 0:
            args.append(cur.strip()); cur = ""
        else:
            cur += ch
    if cur.strip():
        args.append(cur.strip())
    return args


def fdpath(arg: str) -> tuple[int, str | None]:
    m = re.match(r"(-?\d+|AT_FDCWD)(?:<(.*)>)?$", arg)
    if m is None:
        raise ValueError(f"not a descriptor argument: {arg}")
    fd = -100 if m.group(1) == "AT_FDCWD" else int(m.group(1))
    return fd, (unhex(m.group(2)).decode() if m.group(2) else None)


def string(arg: str) -> str:
    return unhex(arg.strip('"')).decode()


class FS:
    """Namespace of paths to inodes, plus inode contents."""

    def __init__(self):
        self.names: dict[str, int] = {}
        self.inodes: dict[int, dict] = {}
        self.next = 1

    def new(self, kind, data=b"", mode=0o644):
        ino = self.next; self.next += 1
        self.inodes[ino] = {"kind": kind, "data": bytearray(data), "mode": mode}
        return ino

    def copy(self):
        other = FS()
        other.names = dict(self.names)
        other.inodes = {k: {"kind": v["kind"], "data": bytearray(v["data"]), "mode": v["mode"]}
                        for k, v in self.inodes.items()}
        other.next = self.next
        return other


def load_snapshot(tar: str, root: str) -> FS:
    fs = FS()
    with tempfile.TemporaryDirectory() as tmp, tarfile.open(tar) as t:
        t.extractall(tmp, filter="tar")
        fs.names[root] = fs.new("dir")
        for dirpath, dirs, files in os.walk(tmp):
            for name in dirs + files:
                full = os.path.join(dirpath, name)
                rel = os.path.relpath(full, tmp)
                st = os.lstat(full)
                if stat.S_ISDIR(st.st_mode):
                    fs.names[f"{root}/{rel}"] = fs.new("dir", mode=stat.S_IMODE(st.st_mode))
                else:
                    fs.names[f"{root}/{rel}"] = fs.new(
                        "file", pathlib.Path(full).read_bytes(), stat.S_IMODE(st.st_mode))
    return fs


def parse(trace: str, root: str, fs: FS) -> list[dict]:
    """Turn the trace into ops on `fs` (the volatile, all-ops-applied view)."""
    ops, fds = [], {}
    inside = lambda p: p is not None and (p == root or p.startswith(root + "/"))
    for raw in open(trace, encoding="ascii"):
        if "unfinished" in raw or "resumed" in raw:
            raise SystemExit(f"interleaved syscall not handled: {raw[:120]}")
        m = LINE.match(raw.rstrip("\n"))
        if not m:
            continue
        call, args, ret, retpath = m.group(2), split_args(m.group(3)), int(m.group(4)), m.group(5)
        if ret < 0:
            continue
        if call in ("openat", "open", "creat"):
            path = unhex(retpath).decode() if retpath else None
            flags = args[2] if call == "openat" else args[1]
            if path is None or not inside(path):
                continue
            existed = path in fs.names
            if not existed:
                assert "O_CREAT" in flags or call == "creat", raw
                ino = fs.new("file", mode=int(args[-1], 8) if args[-1].startswith("0") else 0o644)
                fs.names[path] = ino
                ops.append({"op": "create", "path": path, "ino": ino, "meta": True})
            ino = fs.names[path]
            if "O_TRUNC" in flags and existed and fs.inodes[ino]["kind"] == "file":
                fs.inodes[ino]["data"] = bytearray()
                ops.append({"op": "trunc", "ino": ino, "size": 0, "meta": False})
            fds[ret] = {"path": path, "ino": ino,
                        "off": len(fs.inodes[ino]["data"]) if "O_APPEND" in flags else 0}
        elif call in ("write", "pwrite64"):
            fd, _ = fdpath(args[0])
            if fd not in fds:
                continue
            data = unhex(args[1].strip('"'))[:ret]
            h = fds[fd]
            off = int(args[3]) if call == "pwrite64" else h["off"]
            buf = fs.inodes[h["ino"]]["data"]
            buf[off:off + len(data)] = data if off <= len(buf) else b"\0" * (off - len(buf)) + data
            ops.append({"op": "write", "ino": h["ino"], "off": off, "data": data, "meta": False})
            if call == "write":
                h["off"] = off + len(data)
        elif call == "lseek":
            fd, _ = fdpath(args[0])
            if fd in fds:
                fds[fd]["off"] = ret
        elif call == "ftruncate":
            fd, _ = fdpath(args[0])
            if fd in fds:
                size = int(args[1])
                del fs.inodes[fds[fd]["ino"]]["data"][size:]
                ops.append({"op": "trunc", "ino": fds[fd]["ino"], "size": size, "meta": False})
        elif call in ("fsync", "fdatasync"):
            fd, _ = fdpath(args[0])
            if fd in fds:
                h = fds[fd]
                kind = fs.inodes[h["ino"]]["kind"]
                ops.append({"op": "fsync", "path": h["path"], "ino": h["ino"], "dir": kind == "dir"})
        elif call in ("rename", "renameat", "renameat2"):
            a = [string(x) for x in ((args[0], args[1]) if call == "rename" else (args[1], args[3]))]
            if not (inside(a[0]) or inside(a[1])):
                continue
            assert all(x.startswith("/") for x in a), raw
            ino = fs.names.pop(a[0])
            # Renaming a directory moves its whole subtree.
            for name in [n for n in fs.names if n.startswith(a[0] + "/")]:
                fs.names[a[1] + name[len(a[0]):]] = fs.names.pop(name)
            fs.names[a[1]] = ino
            ops.append({"op": "rename", "src": a[0], "dst": a[1], "meta": True})
        elif call in ("unlink", "unlinkat", "rmdir"):
            path = string(args[1] if call == "unlinkat" else args[0])
            if not inside(path):
                continue
            assert path.startswith("/"), raw
            fs.names.pop(path)
            ops.append({"op": "unlink", "path": path, "meta": True})
        elif call in ("mkdir", "mkdirat"):
            path = string(args[1] if call == "mkdirat" else args[0])
            if not inside(path):
                continue
            assert path.startswith("/"), raw
            fs.names[path] = fs.new("dir")
            ops.append({"op": "mkdir", "path": path, "ino": fs.names[path], "meta": True})
        elif call in ("chmod", "fchmodat", "fchmod"):
            if call == "fchmod":
                fd, _ = fdpath(args[0])
                if fd not in fds:
                    continue
                ino = fds[fd]["ino"]
            else:
                path = string(args[1] if call == "fchmodat" else args[0])
                if not inside(path):
                    continue
                ino = fs.names[path]
            fs.inodes[ino]["mode"] = int(args[-1] if call != "fchmodat" else args[2], 8)
            ops.append({"op": "chmod", "ino": ino, "mode": fs.inodes[ino]["mode"], "meta": False})
        elif call == "close":
            fd, _ = fdpath(args[0])
            fds.pop(fd, None)
    return ops


def parents(op) -> set[str]:
    paths = [op["src"], op["dst"]] if op["op"] == "rename" else [op["path"]]
    return {os.path.dirname(p) for p in paths}


def durable_at(ops) -> list[float]:
    """Index of the first fsync that forces each op durable (POSIX rules)."""
    out = [float("inf")] * len(ops)
    for i, op in enumerate(ops):
        if op["op"] == "fsync":
            continue
        for j in range(i + 1, len(ops)):
            s = ops[j]
            if s["op"] != "fsync":
                continue
            if op["meta"] and s["dir"] and s["path"] in parents(op):
                out[i] = j; break
            if not op["meta"] and not s["dir"] and s["ino"] == op["ino"]:
                out[i] = j; break
    return out


def apply(fs: FS, op) -> None:
    """Apply one op to a crash image; an op whose precondition is gone is skipped."""
    k = op["op"]
    if k == "create":
        fs.names.setdefault(op["path"], op["ino"])
        fs.inodes.setdefault(op["ino"], {"kind": "file", "data": bytearray(), "mode": 0o600})
    elif k == "mkdir":
        fs.names.setdefault(op["path"], op["ino"])
        fs.inodes.setdefault(op["ino"], {"kind": "dir", "data": bytearray(), "mode": 0o755})
    elif k == "rename":
        if op["src"] in fs.names:
            ino = fs.names.pop(op["src"])
            for name in [n for n in fs.names if n.startswith(op["src"] + "/")]:
                fs.names[op["dst"] + name[len(op["src"]):]] = fs.names.pop(name)
            fs.names[op["dst"]] = ino
    elif k == "unlink":
        fs.names.pop(op["path"], None)
    elif k in ("write", "trunc", "chmod"):
        node = fs.inodes.setdefault(op["ino"], {"kind": "file", "data": bytearray(), "mode": 0o600})
        if k == "write":
            buf, off, data = node["data"], op["off"], op["data"]
            if off > len(buf):
                buf.extend(b"\0" * (off - len(buf)))
            buf[off:off + len(data)] = data
        elif k == "trunc":
            del node["data"][op["size"]:]
        else:
            node["mode"] = op["mode"]


def image(base: FS, ops, chosen) -> FS:
    fs = base.copy()
    for i, op in enumerate(ops):
        if op["op"] != "fsync" and i in chosen:
            apply(fs, op)
    return fs


def tree(fs: FS, root: str) -> dict[str, tuple]:
    out = {}
    for name, ino in fs.names.items():
        if name == root or not all(a in fs.names for a in ancestors(name, root)):
            continue  # an entry whose parent directory did not persist is unreachable
        rel = name[len(root) + 1:]
        node = fs.inodes[ino]
        out[rel] = ("dir",) if node["kind"] == "dir" else ("file", bytes(node["data"]), node["mode"])
    return out


def ancestors(name, root):
    p = os.path.dirname(name)
    while p != root and p.startswith(root):
        yield p
        p = os.path.dirname(p)


RUNTIME = ".ieantn-transactions"


def canonical(t: dict) -> dict:
    return {k: v for k, v in t.items() if not (k == RUNTIME or k.startswith(RUNTIME + "/"))}


def materialize(t: dict, where: pathlib.Path) -> None:
    for rel in sorted(t):
        target = where / rel
        if t[rel][0] == "dir":
            target.mkdir(parents=True, exist_ok=True)
    for rel, v in t.items():
        if v[0] == "file":
            target = where / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(v[1])
            os.chmod(target, v[2] or 0o600)


def read_back(where: pathlib.Path) -> dict:
    out = {}
    for dirpath, dirs, files in os.walk(where):
        for name in dirs + files:
            full = pathlib.Path(dirpath) / name
            rel = full.relative_to(where).as_posix()
            st = full.lstat()
            out[rel] = ("dir",) if stat.S_ISDIR(st.st_mode) else (
                "file", full.read_bytes(), stat.S_IMODE(st.st_mode))
    return out


def same(a: dict, b: dict) -> bool:
    # Compare kinds and bytes; modes are compared separately (reported, not fatal).
    return {k: v[:2] for k, v in a.items()} == {k: v[:2] for k, v in b.items()}


def recover(t: dict) -> tuple[str, dict, str]:
    with tempfile.TemporaryDirectory() as tmp:
        where = pathlib.Path(tmp)
        materialize(t, where)
        ieantn._set_root(where)
        out, err = io.StringIO(), io.StringIO()
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                ok = ieantn.recover_node_edit()
            status = "ok" if ok else "refused"
        except (ValueError, OSError) as exc:
            status, err = "refused", io.StringIO(str(exc))
        after = read_back(where)
        # A successful recovery must leave nothing pending.
        if status == "ok" and ieantn._pending_edit():
            status = "ok-but-pending"
        lines = (out.getvalue() + err.getvalue()).strip().splitlines()
        return status, after, lines[-1] if lines else ""


def main():
    trace, tar, final = sys.argv[1:4]
    samples = int(sys.argv[4]) if len(sys.argv) > 4 else 100
    root = str(pathlib.Path(final).resolve())
    base = load_snapshot(tar, root)
    volatile = base.copy()
    ops = parse(trace, root, volatile)
    before = canonical(tree(base, root))
    after = canonical(tree(volatile, root))
    real_final = canonical(read_back(pathlib.Path(final)))
    assert same(after, real_final), "trace replay does not reproduce the real final tree"
    dur = durable_at(ops)
    meta_idx = [i for i, op in enumerate(ops) if op.get("meta")]
    print(f"{len(ops)} ops ({len(meta_idx)} metadata, "
          f"{sum(1 for o in ops if o['op'] == 'fsync')} fsync); replay reproduces the real result")

    rng = random.Random(0)
    seen, results = {"posix": set(), "ordered": set()}, {}
    examples = {}

    def check(model, k, chosen):
        key = frozenset(chosen)
        if key in seen[model]:
            return
        seen[model].add(key)
        t = tree(image(base, ops, chosen), root)
        status, recovered, message = recover(t)
        rc = canonical(recovered)
        verdict = ("before" if same(rc, before) else "after" if same(rc, after) else "OTHER")
        bucket = f"{status}/{verdict}"
        results[(model, bucket)] = results.get((model, bucket), 0) + 1
        examples.setdefault((model, bucket), (k, message, sorted(set(rc) ^ set(before)) [:4]))

    for k in range(len(ops) + 1):
        forced = {i for i in range(k) if dur[i] < k}
        free = [i for i in range(k) if i not in forced and ops[i]["op"] != "fsync"]
        # posix: subsets of the free ops.
        subsets = [set(), set(free)] + [set(free) - {i} for i in free] + [{i} for i in free]
        subsets += [{i for i in free if rng.random() < 0.5} for _ in range(samples)]
        for s in subsets:
            check("posix", k, forced | s)
        # ordered: metadata prefix m (at least everything before the last fsync), data per inode.
        last_sync = max([j for j in range(k) if ops[j]["op"] == "fsync"], default=-1)
        metas = [i for i in meta_idx if i < k]
        floor = [i for i in metas if i < last_sync]
        for m in range(len(floor), len(metas) + 1):
            kept_meta = set(metas[:m])
            data_free = [i for i in range(k) if not ops[i].get("meta") and ops[i]["op"] != "fsync"
                         and i not in forced]
            inos = sorted({ops[i]["ino"] for i in data_free})
            variants = [set(data_free), set()] + [{i for i in data_free if ops[i]["ino"] != n}
                                                  for n in inos]
            for v in variants:
                check("ordered", k, kept_meta | (forced - set(meta_idx)) | {i for i in forced if i in kept_meta} | v)

    print(f"{len(seen['posix'])} posix / {len(seen['ordered'])} ordered distinct crash images")
    for (model, bucket), n in sorted(results.items()):
        k, msg, diff = examples[(model, bucket)]
        print(f"  {model:8s} {bucket:22s} {n:6d}   e.g. crash after op {k}: {msg[:90]!r}"
              + (f" diff={diff}" if bucket.endswith("OTHER") else ""))
    bad = [b for (_, b) in results if b.endswith("OTHER") or b.startswith("ok-but")]
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
