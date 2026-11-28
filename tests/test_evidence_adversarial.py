"""Bounded, deterministic adversarial checks of the evidence-query contract.

Run without Lean or network access:
    python -m unittest discover -s tests -p test_evidence_adversarial.py
"""
import contextlib
import copy
import io
import itertools
import random
import unittest

from test_evidence_queries import document, entry, query
from test_ieantn import FixtureRepo, LITERATURE, REFUTED, bridged, ieantn, importing


# Deliberately independent of the implementation's topological traversal:
# a boolean transitive closure computed by repeated relational composition.
def closure(doc):
    records = {row["key"]: row for row in doc["conclusions"]}
    reach = {key: {key} | {r["conclusion"] for r in row["requirements"]}
             for key, row in records.items()}
    while True:
        expanded = {key: set().union(*(reach[v] for v in targets))
                    for key, targets in reach.items()}
        if expanded == reach:
            break
        reach = expanded
    unproved = {key for key, row in records.items()
                if row["evidence"] not in {"bridged", "lean-comparator", "lean-comparator-stale"}}
    return reach, {key: targets & unproved for key, targets in reach.items()}


def generated(seed, n, density):
    rng = random.Random(seed)
    keys = [f"N{i}.v1.main" for i in range(n)]
    rng.shuffle(keys)  # labels do not encode the topological order
    rows = []
    for i, key in enumerate(keys):
        targets = [k for k in keys[:i] if rng.random() < density]
        kind = rng.choice(["literature", "numerical", "refuted", "lean-comparator",
                           "lean-comparator-stale", "lean-comparator-drifted", "bridged"])
        if kind == "bridged" and not targets:
            kind = "none-yet"
        state = {"lean-comparator": "green", "lean-comparator-stale": "yellow",
                 "lean-comparator-drifted": "BROKEN"}.get(kind)
        requirements = [(k, "bridge" if kind == "bridged" else "import") for k in targets]
        rows.append(entry(key, kind, requirements, {"state": state} if state else None))
    rng.shuffle(rows)
    return document(*rows)


class AdversarialEvidenceTests(unittest.TestCase):
    def assert_contract(self, doc):
        before = copy.deepcopy(doc)
        graph = query.EvidenceGraph(doc)
        reach, leaves = closure(doc)
        for key in reach:
            explanation = graph.explain(key)
            self.assertEqual(set(explanation["unproved_leaves"]), leaves[key])
            self.assertEqual(graph.downstream(key), {k for k in reach if key in reach[k]})
            witnesses = explanation["witness_paths"]
            self.assertEqual({w["leaf"] for w in witnesses}, leaves[key])
            self.assertEqual(len(witnesses), len(leaves[key]))
            for witness in witnesses:
                path = witness["path"]
                self.assertEqual(path[0]["conclusion"], key)
                self.assertEqual(path[-1]["conclusion"], witness["leaf"])
                self.assertIsNone(path[0]["via"])
                for a, b in zip(path, path[1:]):
                    self.assertIn({"conclusion": b["conclusion"], "relation": b["via"]},
                                  graph.records[a["conclusion"]]["requirements"])
                # Independently find the shortest length by layering reachability.
                frontier = {key}
                distance = 0
                while witness["leaf"] not in frontier:
                    frontier = {r["conclusion"] for k in frontier
                                for r in graph.records[k]["requirements"]}
                    distance += 1
                    self.assertLess(distance, len(reach))
                self.assertEqual(len(path) - 1, distance)
        self.assertEqual(doc, before)
        return graph

    def test_seeded_graphs_and_order_perturbations(self):
        for seed, n, density in itertools.product(range(8), (3, 10, 25), (0.0, 0.3, 1.0)):
            with self.subTest(seed=seed, n=n, density=density):
                doc = generated(seed, n, density)
                graph = self.assert_contract(doc)
                permuted = copy.deepcopy(doc)
                permuted["conclusions"].reverse()
                for row in permuted["conclusions"]:
                    row["requirements"].reverse()
                other = query.EvidenceGraph(permuted)
                for key in graph.records:
                    self.assertEqual(graph.explain(key), other.explain(key))

    def test_cycles_and_unknown_premises_are_not_silently_removed(self):
        for seed in range(8):
            with self.subTest(seed=seed):
                doc = generated(seed, 10, 0.3)
                row = doc["conclusions"][0]
                for target, error in [(row["key"], "cycle"), ("Missing.v1.main", "unknown requirement")]:
                    bad = copy.deepcopy(doc)
                    bad["conclusions"][0]["requirements"].append(
                        {"conclusion": target, "relation": "import"})
                    with self.assertRaisesRegex(ValueError, error):
                        query.EvidenceGraph(bad)

    def test_refutation_survives_every_spare_route(self):
        for kind in ("bridged", "literature", "lean-comparator"):
            with self.subTest(kind=kind):
                spare = {"id": "spare", "kind": kind}
                if kind == "bridged":
                    spare["from"] = "A.v1.main"
                doc = document(entry("A.v1.main", "lean-comparator", receipt={"state": "green"}),
                               entry("B.v1.main", "refuted", spares=[spare]),
                               entry("C.v1.main", "bridged", [("B.v1.main", "bridge")]))
                before = copy.deepcopy(doc)
                result = query.EvidenceGraph(doc).alternative("B.v1.main", "spare")
                changed = {row["conclusion"]: row for row in result["changes"]}
                self.assertIn("B.v1.main", changed["B.v1.main"]["after"])
                self.assertNotIn("C.v1.main", changed)
                self.assertTrue(any("refuted" in warning for warning in result["warnings"]))
                self.assertEqual(doc, before)

    def test_refutation_is_an_impact_even_when_leaf_sets_do_not_change(self):
        doc = document(entry("A.v1.main"),
                       entry("B.v1.main", "bridged", [("A.v1.main", "bridge")]))
        revised = copy.deepcopy(doc)
        revised["conclusions"][0]["evidence"] = "refuted"
        before, after = query.EvidenceGraph(doc), query.EvidenceGraph(revised)
        self.assertEqual(before.leaves, after.leaves)
        findings = {row["conclusion"]: row for row in query.impact(before, after)["changes"]}
        self.assertIn("A.v1.main", findings)
        self.assertIn("evidence", findings["A.v1.main"]["reasons"])
        self.assertEqual(findings["A.v1.main"]["downstream"], ["B.v1.main"])
        self.assertTrue(any("refuted" in advice for advice in findings["A.v1.main"]["repair_advice"]))
        self.assertEqual(query.impact(before, before)["changes"], [])


class RefutationProjectionTests(FixtureRepo):
    def test_refuted_bridge_is_visible_in_export_and_report(self):
        self.write_node("A.v1", LITERATURE)
        self.write_bridge()
        self.write_node("B.v1", bridged("A.v1.main") +
                        "  refuted:\n    issue: 1\n    counterexample: fixture\n")
        self.write_node("C.v1", importing("B.v1"))
        self.generate()
        self.assertTrue(ieantn.check_graph())
        snapshot = ieantn.evidence_snapshot()
        graph = query.EvidenceGraph(snapshot)
        for row in snapshot["conclusions"]:
            self.assertEqual(set(row["unproved_leaves"]), graph.leaves[row["key"]])
        self.assertEqual(graph.leaves["C.v1.main"], {"A.v1.main", "B.v1.main", "C.v1.main"})
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertTrue(ieantn.report())
        self.assertIn("B.v1.main  [refuted]", output.getvalue())

    def test_report_labels_refuted_claims_not_their_old_justification(self):
        self.write_node("A.v1", REFUTED)
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertTrue(ieantn.report())
        self.assertIn("A.v1.main  [refuted]", output.getvalue())
        self.assertNotIn("A.v1.main  [literature]", output.getvalue())
