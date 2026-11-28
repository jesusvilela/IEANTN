"""The optimistic probe must detect transient directory entries, not just file edits."""
import os
import time
from unittest import mock

from test_ieantn import FixtureRepo, LITERATURE, ieantn


class DirectoryABATests(FixtureRepo):
    def setUp(self):
        super().setUp()
        self.node = self.write_node("A.v1", LITERATURE)
        self.solution = self.root / "Solutions/A.v1"
        self.write_comparator_config("A.v1")
        (self.solution / "lakefile.toml").write_text('name = "fixture"\n')
        (self.solution / "Solution.lean").write_text("-- fixture\n")
        self.metadata = self.node / "formalization.yaml"

    def transient_entry(self, directory):
        # Cross ordinary filesystem clock ticks; never fake the digest or clock.
        time.sleep(0.05)
        path = directory / "Transient.lean"
        path.write_text("theorem transient : True := by sorry\n")
        path.unlink()

    def test_fingerprint_rejects_transient_core_file(self):
        before = set(self.node.iterdir())
        def compute():
            self.transient_entry(self.node)
            return {"A.v1.main": "aa"}
        with mock.patch.object(ieantn, "compute_fingerprints", side_effect=compute):
            self.assertFalse(ieantn.fingerprint(False))
        self.assertEqual(set(self.node.iterdir()), before)

    def probe(self, *, change=None, transient_proof=False):
        """Use the real solution_holes control flow; mock only Lake/Lean."""
        def run(args, **kwargs):
            if args == ["lake", "build"]:
                if change is not None:
                    change()
                if transient_proof:
                    time.sleep(0.05)
                    (self.solution / "Transient.lean").write_text(
                        "theorem temporary : True := by sorry\n")
                return ieantn.subprocess.CompletedProcess(args, 0, "", "")
            if args == ["lake", "env", "lean", "--stdin"]:
                self.assertIn("#print axioms A.v1.challenge_main", kwargs["input"])
                self.assertTrue(kwargs["input"].startswith("import Solution\n"))
                output = "'A.v1.challenge_main' does not depend on any axioms\n"
            elif args[-1].startswith("_ieantn_axioms_"):
                # Baseline's temporary-file probe must also complete normally.
                output = "'A.v1.challenge_main' does not depend on any axioms\n"
            elif transient_proof and args[-1] == "Transient.lean":
                (self.solution / "Transient.lean").unlink()
                output = "Transient.lean:1:0: warning: declaration uses 'sorry'\n"
            else:
                self.assertEqual(args[-1], "Solution.lean")
                output = ""
            return ieantn.subprocess.CompletedProcess(args, 0, output, "")
        with mock.patch.object(ieantn.subprocess, "run", side_effect=run):
            return ieantn.progress("A.v1", True)

    def test_progress_rejects_transient_solution_file(self):
        before = self.metadata.read_bytes()
        self.assertFalse(self.probe(change=lambda: self.transient_entry(self.solution)))
        self.assertEqual(self.metadata.read_bytes(), before)

    def test_transient_proof_seen_by_elaboration_is_not_published(self):
        before = self.metadata.read_bytes()
        self.assertFalse(self.probe(transient_proof=True))
        self.assertFalse((self.solution / "Transient.lean").exists())
        self.assertEqual(self.metadata.read_bytes(), before)

    def test_normal_progress_does_not_invalidate_its_own_stamp(self):
        before = set(self.solution.iterdir())
        self.assertTrue(self.probe())
        self.assertEqual(set(self.solution.iterdir()), before)
        c = ieantn.conclusions_of(ieantn.load_nodes()["A.v1"])[0]
        self.assertEqual(c["progress"]["remaining_holes"], 0)

    def test_existing_cache_changes_do_not_invalidate_progress(self):
        cache = self.solution / ".lake"
        cache.mkdir()
        def build_cache():
            self.transient_entry(cache)
            (cache / "build").mkdir()
        self.assertTrue(self.probe(change=build_cache))

    def test_first_cache_creation_requires_one_retry(self):
        before = self.metadata.read_bytes()
        cache = self.solution / ".lake"
        def cold_build():
            time.sleep(0.05)
            cache.mkdir()
        self.assertFalse(self.probe(change=cold_build))
        self.assertEqual(self.metadata.read_bytes(), before)
        self.assertTrue(self.probe())

    def test_directory_mtime_restored_still_refused_on_posix(self):
        if os.name == "nt":
            self.skipTest("Windows ctime is creation time")
        before = self.node.stat()
        def compute():
            self.transient_entry(self.node)
            os.utime(self.node, ns=(before.st_atime_ns, before.st_mtime_ns))
            return {"A.v1.main": "aa"}
        with mock.patch.object(ieantn, "compute_fingerprints", side_effect=compute):
            self.assertFalse(ieantn.fingerprint(False))
        self.assertFalse((self.node / "fingerprints.json").exists())
