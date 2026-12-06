import unittest

from demo import impact


class DemoReportTest(unittest.TestCase):
    def test_inferred_hop_preserves_uncertainty(self):
        class Connection:
            def execute(self, query, params):
                if params != {"resource_id": "database"} or "$resource_id" not in query:
                    raise AssertionError("Expected a parameterized dependency query")
                return self

            def fetchall(self):
                return [{"resource": "Synthetic worker", "hops": 2, "confidence": ["confirmed", "inferred"],
                         "evidence": ["Observed config", "Name correlation"]}]

        report = impact(Connection(), "database")
        self.assertEqual(report["affected"][0]["confidence"], "inferred")
        self.assertEqual(report["decision"], "Human approval required")
