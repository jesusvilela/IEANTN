"""Build a fixture repository, or run one lifecycle transaction against it.

usage: workload.py setup <dir>
       workload.py run <dir> <deprecate|new-version>
"""
import contextlib
import io
import json
import os
import pathlib
import sys

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tests"))
sys.path.insert(0, os.environ.get("IEANTN_SCRIPTS", str(REPO / "scripts")))
from test_ieantn import LITERATURE, node_yaml  # type: ignore[import-not-found]  # noqa: E402
import ieantn  # noqa: E402


def write_node(root: pathlib.Path, node_id: str) -> None:
    family, version = node_id.rsplit(".", 1)
    directory = root / "IEANTN" / "Nodes" / family / version
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "formalization.yaml").write_text(
        node_yaml(node_id, LITERATURE.format(node=node_id)), encoding="utf-8")
    (directory / "Conclusions.lean").write_text(
        f"import IEANTN.Vocabulary\n\nnamespace {node_id}\n\ndef main : Prop := True\n\n"
        f"end {node_id}\n", encoding="utf-8")


def setup(root: pathlib.Path) -> None:
    (root / "IEANTN" / "Vocabulary").mkdir(parents=True)
    (root / "IEANTN" / "Nodes").mkdir(parents=True)
    (root / "lean-toolchain").write_text("leanprover/lean4:v4.34.0-rc2\n", encoding="utf-8")
    (root / "lake-manifest.json").write_text(
        json.dumps({"packages": [{"name": "mathlib", "rev": "a" * 40}]}), encoding="utf-8")
    (root / "IEANTN" / "Nodes.lean").write_text("", encoding="utf-8")
    write_node(root, "A.v1")
    write_node(root, "A.v2")
    ieantn._set_root(root)
    with contextlib.redirect_stdout(io.StringIO()):
        assert ieantn.gen_challenges(False) is not False


def run(root: pathlib.Path, workload: str) -> None:
    ieantn._set_root(root)
    with contextlib.redirect_stdout(io.StringIO()):
        ok = ieantn.deprecate("A.v1", "A.v2") if workload == "deprecate" else ieantn.new_version("A")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    command, root = sys.argv[1], pathlib.Path(sys.argv[2])
    setup(root) if command == "setup" else run(root, sys.argv[3])
