from types import SimpleNamespace

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app import models
from app.graph import aws_discovery
from app.graph.discovery import ingest


def test_aws_discovery_records_confirmed_relationship_and_stable_observations(monkeypatch):
    sources = [source for source in aws_discovery.SOURCES if source[1] in {"describe_vpcs", "describe_subnets"}]
    monkeypatch.setattr(aws_discovery, "SOURCES", sources)
    payloads = {
        "describe_vpcs": {"Vpcs": [{"VpcId": "vpc-test"}]},
        "describe_subnets": {"Subnets": [{"SubnetId": "subnet-test", "VpcId": "vpc-test",
                                          "Tags": [{"Value": "omit from graph"}]}]},
    }
    client = SimpleNamespace(get_caller_identity=lambda: {"Account": "123"}, can_paginate=lambda _: True,
                             get_paginator=lambda name: SimpleNamespace(paginate=lambda **_: [payloads[name]]))
    monkeypatch.setattr(aws_discovery.aws, "session", lambda _: SimpleNamespace(client=lambda *a, **k: client))
    observation = aws_discovery.discover({}, "us-east-1", "123")
    assert observation.coverage == {"vpc": "bounded_observation", "subnet": "bounded_observation"}
    engine = create_engine("sqlite://")
    models.Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add(models.Org(id=1, name="Synthetic tenant"))
        account = models.CloudAccount(id=1, org_id=1, provider="aws", name="Test", region="us-east-1")
        db.add(account)
        db.flush()
        ingest(db, account, observation)
        first = {row.graph_key for row in db.scalars(select(models.GraphObservedResource))}
        ingest(db, account, observation)
        assert len(first) == 2
        assert first == {row.graph_key for row in db.scalars(select(models.GraphObservedResource))}
        edge = db.scalars(select(models.GraphRelationship)).one()
        assert {edge.source_key, edge.target_key} == first
        assert edge.evidence["field"] == "VpcId"
        assert edge.evidence["confidence"] == "confirmed"
        assert all(event.payload == {"version": 1} for event in db.scalars(select(models.GraphOutbox)))


def test_azure_only_claims_observed_coverage(monkeypatch):
    from app.graph import multicloud

    cloud = multicloud.azure_cloud
    group_id = "/subscriptions/sub/resourceGroups/demo"
    group = SimpleNamespace(location="eastus", id=group_id)
    vm = SimpleNamespace(location="eastus", id=group_id + "/providers/Microsoft.Compute/virtualMachines/one")
    monkeypatch.setattr(cloud, "validate", lambda _: {"id": "sub"})
    monkeypatch.setattr(cloud, "_rm", lambda _: SimpleNamespace(resource_groups=SimpleNamespace(list=lambda: [group])))
    monkeypatch.setattr(cloud, "_cm", lambda _: SimpleNamespace(virtual_machines=SimpleNamespace(list_all=lambda: [vm])))
    def unavailable(_):
        raise RuntimeError("provider denied")
    monkeypatch.setattr(cloud, "_st", unavailable)
    observation = multicloud.azure({}, "eastus", "SUB")
    assert {resource.kind for resource in observation.resources} == {"resource-group", "instance"}
    assert observation.coverage["storage-account"] == "unavailable_or_partial"
    assert next(iter(observation.relationships)).target.native_id == group_id


def test_gcp_empty_zone_page_keeps_bounded_coverage(monkeypatch):
    from app.graph import multicloud

    cloud = multicloud.gcp_cloud
    monkeypatch.setattr(cloud, "_pid", lambda _: "project-a")
    empty = SimpleNamespace(instances=None)
    monkeypatch.setattr(cloud, "_ic", lambda _: SimpleNamespace(aggregated_list=lambda **kw: [("zones/us-central1-a", empty)]))
    monkeypatch.setattr(cloud, "_storage", lambda _: SimpleNamespace(list_buckets=lambda **kw: []))
    observation = multicloud.gcp({}, "us-central1", "project-a")
    assert observation.resources == set()
    assert observation.coverage == {"instance": "bounded_observation", "bucket": "bounded_observation"}


def test_gcp_reports_only_inventory_from_connected_project(monkeypatch):
    from app.graph import multicloud

    cloud = multicloud.gcp_cloud
    monkeypatch.setattr(cloud, "_pid", lambda _: "project-a")
    scoped = SimpleNamespace(instances=[SimpleNamespace(id=42)])
    monkeypatch.setattr(cloud, "_ic", lambda _: SimpleNamespace(aggregated_list=lambda **kw: [("zones/us-central1-a", scoped)]))
    monkeypatch.setattr(cloud, "_storage", lambda _: SimpleNamespace(list_buckets=lambda **kw: []))
    observation = multicloud.gcp({}, "us-central1", "project-a")
    assert {resource.kind for resource in observation.resources} == {"project", "instance"}
    assert observation.coverage == {"instance": "bounded_observation", "bucket": "bounded_observation"}
