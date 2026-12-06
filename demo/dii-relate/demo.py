"""A standalone synthetic database-deletion impact demonstration."""

import argparse
import json
from pathlib import Path

RESOURCES = (
    ("database", "Orders database"),
    ("service", "Order service"),
    ("worker", "Fulfilment worker"),
    ("portal", "Storefront"),
)

RELATIONSHIPS = (
    ("service", "database", "confirmed", "Synthetic service-to-database configuration"),
    ("worker", "database", "inferred", "Synthetic workload name correlation"),
    ("portal", "service", "confirmed", "Synthetic storefront API configuration"),
)

QUERY = """
MATCH p = (dependent:Resource)-[:DEPENDS_ON*1..3]->(:Resource {id: $resource_id})
RETURN dependent.name AS resource, length(p) AS hops,
       [edge IN relationships(p) | edge.confidence] AS confidence,
       [edge IN relationships(p) | edge.evidence] AS evidence
ORDER BY hops, resource
LIMIT 20
"""


def seed(connection):
    connection.autocommit = False
    for key, name in RESOURCES:
        connection.execute("MERGE (n:Resource {id: $id}) SET n.name = $name", {"id": key, "name": name})
    for source, target, confidence, evidence in RELATIONSHIPS:
        connection.execute(
            "MATCH (a:Resource {id: $source}), (b:Resource {id: $target}) "
            "MERGE (a)-[r:DEPENDS_ON]->(b) SET r.confidence = $confidence, r.evidence = $evidence",
            {"source": source, "target": target, "confidence": confidence, "evidence": evidence},
        )
    connection.commit()


def impact(connection, resource_id):
    rows = connection.execute(QUERY, {"resource_id": resource_id}).fetchall()
    return {
        "question": "What happens if I delete this database?",
        "data_source": "synthetic inventory",
        "proposed_change": {"action": "delete", "resource_id": resource_id},
        "affected": [
            {"resource": row["resource"], "hops": row["hops"], "confidence": (
                "inferred" if "inferred" in row["confidence"] else "confirmed"
            ), "evidence": row["evidence"]}
            for row in rows
        ],
        "decision": "Human approval required",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--graph", type=Path, default=Path("demo-graph"))
    parser.add_argument("--read-only", action="store_true", help="Read a previously seeded graph")
    args = parser.parse_args()
    if args.graph.suffix == ".rl":
        parser.error("--graph must be a directory")
    import relate

    if not args.read_only:
        connection = relate.connect(str(args.graph))
        try:
            seed(connection)
        finally:
            connection.close()
    connection = relate.connect(str(args.graph), read_only=True)
    try:
        print(json.dumps(impact(connection, "database"), indent=2))
    finally:
        connection.close()


if __name__ == "__main__":
    main()
