"""Inspect simulated infrastructure with an embedded, persistent Relate graph."""

import argparse
import json
from pathlib import Path

import relate

DATASET = json.loads(Path(__file__).with_name("dataset.json").read_text(encoding="utf-8"))
MARKER = "MATCH (d:DemoDataset {id: $id}) RETURN d.id AS id"
INVENTORY = "MATCH (r:SimulatedResource) RETURN r.id AS id, r.name AS name, r.kind AS kind ORDER BY id"
PATH_PATTERN = {
    "downstream": "(other:SimulatedResource)-[:DEPENDS_ON*1..3]->(:SimulatedResource {id: $resource_id})",
    "upstream": "(:SimulatedResource {id: $resource_id})-[:DEPENDS_ON*1..3]->(other:SimulatedResource)",
}


def verify_dataset(connection):
    if connection.execute(MARKER, {"id": DATASET["id"]}).fetchall() != [{"id": DATASET["id"]}]:
        raise ValueError("The directory does not contain the Dora simulated demonstration dataset")


def seed(connection):
    connection.autocommit = False
    connection.execute("MERGE (:DemoDataset {id: $id})", {"id": DATASET["id"]})
    for resource in DATASET["resources"]:
        connection.execute(
            "MERGE (n:SimulatedResource {id: $id}) SET n.name = $name, n.kind = $kind", resource
        )
    for edge in DATASET["relationships"]:
        connection.execute(
            "MATCH (a:SimulatedResource {id: $source}), (b:SimulatedResource {id: $target}) "
            "MERGE (a)-[r:DEPENDS_ON]->(b) SET r.confidence = $confidence, r.method = $method, "
            "r.field = $field, r.observed_at = $observed_at",
            {**edge, "observed_at": DATASET["example_observed_at"]},
        )
    connection.commit()


def dependencies(connection, resource_id, direction):
    rows = connection.execute(
        f"MATCH p = {PATH_PATTERN[direction]} "
        "RETURN other.name AS resource, length(p) AS hops, [n IN nodes(p) | n.name] AS path, "
        "[r IN relationships(p) | r.confidence] AS confidence, [r IN relationships(p) | r.method] AS methods, "
        "[r IN relationships(p) | r.field] AS fields, [r IN relationships(p) | r.observed_at] AS times "
        "ORDER BY hops, resource LIMIT 20",
        {"resource_id": resource_id},
    ).fetchall()
    return [
        {"resource": row["resource"], "hops": row["hops"], "path": row["path"],
         "confidence": "inferred" if "inferred" in row["confidence"] else "confirmed",
         "evidence": [{"type": "DEPENDS_ON", "confidence": confidence, "method": method,
                       "field": field, "example_observed_at": timestamp}
                      for confidence, method, field, timestamp in
                      zip(row["confidence"], row["methods"], row["fields"], row["times"], strict=True)]}
        for row in rows
    ]


def report(connection, query, resource_id, direction):
    verify_dataset(connection)
    result = {"dataset": DATASET["id"], "data_source": DATASET["data_source"]}
    if query == "inventory":
        return {**result, "resources": connection.execute(INVENTORY).fetchall()}
    if query == "dependencies":
        return {**result, "resource_id": resource_id, "direction": direction,
                "paths": dependencies(connection, resource_id, direction)}
    return {**result, "proposed_change": {"action": "delete", "resource_id": resource_id, "hypothetical": True},
            "affected": dependencies(connection, resource_id, "downstream"),
            "decision": "Human approval required"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--graph", type=Path, default=Path("demo-graph"))
    parser.add_argument("--read-only", action="store_true", help="Query a previously seeded store entry")
    parser.add_argument("--query", choices=("inventory", "dependencies", "impact"), default="impact")
    parser.add_argument("--resource", choices=[r["id"] for r in DATASET["resources"]], default="database")
    parser.add_argument("--direction", choices=PATH_PATTERN, default="downstream", help="Used for dependency queries")
    args = parser.parse_args()
    if args.graph.is_symlink() or args.graph.suffix == ".rl" or (args.graph.exists() and not args.graph.is_dir()):
        parser.error("--graph must point to a regular directory for this demo")
    populated = args.graph.is_dir() and any(args.graph.iterdir())
    if args.read_only and not populated:
        parser.error("The graph is empty or missing. Seed it first or use the included judge-graph directory.")
    try:
        if not args.read_only:
            if populated:
                with relate.connect(str(args.graph), read_only=True) as connection:
                    verify_dataset(connection)
            with relate.connect(str(args.graph)) as connection:
                seed(connection)
        with relate.connect(str(args.graph), read_only=True) as connection:
            print(json.dumps(report(connection, args.query, args.resource, args.direction), indent=2))
    except ValueError as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
