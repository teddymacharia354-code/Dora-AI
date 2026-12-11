import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import relate

PACKAGE = Path(__file__).resolve().parent


class DemoReportTest(unittest.TestCase):
    def command(self, graph, *args):
        return subprocess.run(
            [sys.executable, str(PACKAGE / "demo.py"), "--graph", str(graph), *args],
            capture_output=True, text=True, timeout=20,
        )

    def query(self, graph, *args):
        result = self.command(graph, *args)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_fresh_seed_reopen_and_shipped_store_agree(self):
        with tempfile.TemporaryDirectory() as directory:
            graph = Path(directory) / "fresh-graph"
            impact = self.query(graph)
            self.assertEqual(self.query(graph, "--read-only"), impact)
            self.assertEqual(self.query(PACKAGE / "judge-graph", "--read-only"), impact)
            self.assertEqual(self.query(graph), impact)
        self.assertEqual(impact["data_source"], "simulated inventory")
        by_resource = {path["resource"]: path for path in impact["affected"]}
        self.assertEqual(len(by_resource), 3)
        self.assertEqual(by_resource["Order service"]["hops"], 1)
        self.assertEqual(by_resource["Order service"]["confidence"], "confirmed")
        self.assertEqual(by_resource["Fulfilment worker"]["confidence"], "inferred")
        storefront = by_resource["Storefront"]
        self.assertEqual(storefront["hops"], 2)
        self.assertEqual(storefront["path"], ["Storefront", "Order service", "Orders database"])
        self.assertEqual([edge["field"] for edge in storefront["evidence"]],
                         ["storefront.upstream_service", "service.database_reference"])
        self.assertTrue(impact["proposed_change"]["hypothetical"])
        self.assertEqual(impact["decision"], "Human approval required")

    def test_inventory_and_upstream_dependencies_from_shipped_store(self):
        graph = PACKAGE / "judge-graph"
        inventory = self.query(graph, "--read-only", "--query", "inventory")
        self.assertEqual([row["id"] for row in inventory["resources"]],
                         ["database", "portal", "service", "worker"])
        paths = self.query(graph, "--read-only", "--query", "dependencies",
                           "--resource", "portal", "--direction", "upstream")["paths"]
        self.assertEqual([(path["resource"], path["hops"]) for path in paths],
                         [("Order service", 1), ("Orders database", 2)])

    def test_seed_refuses_an_unrelated_graph(self):
        with tempfile.TemporaryDirectory() as directory:
            graph = Path(directory) / "unrelated"
            with relate.connect(str(graph)) as connection:
                connection.execute("CREATE (:Unrelated {id: 'kept'})")
            result = self.command(graph)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("does not contain the Dora simulated demonstration dataset", result.stderr)
            with relate.connect(str(graph), read_only=True) as connection:
                rows = connection.execute("MATCH (n:Unrelated) RETURN n.id AS id").fetchall()
            self.assertEqual(rows, [{"id": "kept"}])


if __name__ == "__main__":
    unittest.main()
