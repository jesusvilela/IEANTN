"""A node-editing command must leave untouched parts of a node file byte for byte as they were.

Regression test: `edit_yaml` used ruamel's default layout, so `progress --write` on
ZetaZeroLocations.v11 -- whose lists are indented `  - id:` -- rewrote every list in the file, a
94+/86- diff of which two blocks were new.
"""

from __future__ import annotations

import importlib.util
import io
import pathlib
import unittest

from test_ieantn import FixtureRepo, LITERATURE, ieantn

HAVE_RUAMEL = importlib.util.find_spec("ruamel") is not None
REPO = pathlib.Path(__file__).resolve().parent.parent


def dumped(writer, data) -> str:
    out = io.StringIO()
    writer.dump(data, out)
    return out.getvalue()


@unittest.skipUnless(HAVE_RUAMEL, "ruamel.yaml not installed")
class TestNoOpRoundTrip(unittest.TestCase):
    def test_every_node_file_round_trips_byte_for_byte(self) -> None:
        files = sorted((REPO / "IEANTN" / "Nodes").glob("*/*/formalization.yaml"))
        self.assertTrue(files)
        for path in files:
            with self.subTest(path=str(path.relative_to(REPO))):
                self.assertEqual(dumped(*ieantn.edit_yaml(path)), path.read_text(encoding="utf-8"))

    def test_both_sequence_styles_and_comments_survive(self) -> None:
        long_line = "word " * 30 + "end"  # a hand-folded line past the width
        indented = (
            "# provenance\n"
            "conclusions:\n"
            "  - id: a  # why\n"
            "    imports:\n"
            "      - node: X.v1\n"
            "    note: >-\n"
            f"      {long_line}\n"
            "      and more\n"
        )
        flush = (
            "# provenance\n"
            "conclusions:\n"
            "- id: a  # why\n"
            "  imports:\n"
            "  - node: X.v1\n"
            "  note: >-\n"
            f"    {long_line}\n"
            "    and more\n"
        )
        for text in (indented, flush):
            with self.subTest(text=text):
                self.assertEqual(dumped(*ieantn._round_trip_writer(_yaml(), text)), text)

    def test_long_hand_written_plain_lines_are_not_rewrapped(self) -> None:
        text = "title: " + "word " * 40 + "end\nlist:\n- a\n"
        self.assertEqual(dumped(*ieantn._round_trip_writer(_yaml(), text)), text)

    def test_an_edit_changes_only_what_it_changes(self) -> None:
        text = "conclusions:\n  - id: a  # kept\n    tags:\n      - x\n  - id: b\n"
        writer, data = ieantn._round_trip_writer(_yaml(), text)
        data["conclusions"][1]["tags"] = ["y"]
        self.assertEqual(dumped(writer, data), text + "    tags:\n      - y\n")


@unittest.skipUnless(HAVE_RUAMEL, "ruamel.yaml not installed")
class TestNewFoldedText(FixtureRepo):
    def test_a_long_inactive_reason_is_folded_at_the_width(self) -> None:
        directory = self.write_node("A.v1", LITERATURE)
        reason = " ".join(f"word{n}" for n in range(60))
        self.assertTrue(ieantn.deactivate(["A.v1"], reason))
        text = (directory / "formalization.yaml").read_text(encoding="utf-8")
        block = text.split("inactive_reason: >-\n", 1)[1].split("\n  deactivated:", 1)[0]
        lines = block.splitlines()
        self.assertGreater(len(lines), 1)
        self.assertTrue(all(line.startswith("    ") and len(line) <= ieantn.YAML_WIDTH
                            for line in lines))
        meta = ieantn.load_nodes(include_inactive=True)["A.v1"]["node"]
        self.assertEqual(meta["inactive_reason"], reason)


def _yaml():
    from ruamel.yaml import YAML

    return YAML


if __name__ == "__main__":
    unittest.main()
