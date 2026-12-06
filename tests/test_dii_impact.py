from app.graph.impact import change_targets, digest


def test_impact_targets_classify_actual_plan_without_sensitive_values():
    fixture = {"resource_changes": [
        {"mode": "managed", "address": "aws_db_instance.primary",
         "change": {"actions": ["delete", "create"], "before": {"id": "db-instance", "password": "secret"}}},
        {"mode": "managed", "address": "aws_instance.worker",
         "change": {"actions": ["update"], "before": {"id": "private value"}, "before_sensitive": {"id": True}}},
        {"mode": "managed", "address": "aws_vpc.new", "change": {"actions": ["create"]}},
        {"mode": "managed", "address": "aws_nat_gateway.old", "change": {"actions": ["delete"]}},
        {"mode": "data", "address": "data.aws_region.current", "change": {"actions": ["read"]}},
    ]}
    result = change_targets(fixture)
    assert [item["action"] for item in result["changes"]] == ["replace", "update", "create", "delete"]
    assert result["changes"][0]["identifiers"] == [digest("db-instance")]
    assert result["changes"][1]["identifiers"] == []
    assert "secret" not in str(result) and "private value" not in str(result)
