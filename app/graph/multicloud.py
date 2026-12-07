"""Bounded provider inventory using existing Azure and Google Cloud credentials."""

from itertools import islice

from .. import azure_cloud, gcp_cloud
from .discovery import Observation, Relationship, Resource
from .schema import Edge

MAX_ROWS = 100


def _rows(result, kind, fetch):
    try:
        yield from islice(fetch(), MAX_ROWS)
    except Exception:
        result.coverage[kind] = "unavailable_or_partial"
    else:
        result.coverage[kind] = "bounded_observation"


def azure(credentials, region, expected_account):
    subscription = azure_cloud.validate(credentials)["id"]
    if subscription.lower() != expected_account.lower():
        raise ValueError("Cloud account identity changed")
    result = Observation(subscription)
    groups = {}
    for group in _rows(result, "resource-group", lambda: azure_cloud._rm(credentials).resource_groups.list()):
        resource = Resource(group.location or "global", "resource-group", group.id)
        groups[group.id.lower()] = resource
        result.resources.add(resource)
    services = {
        "storage-account": lambda: azure_cloud._st(credentials).storage_accounts.list(),
        "instance": lambda: azure_cloud._cm(credentials).virtual_machines.list_all(),
    }
    for kind, fetch in services.items():
        for row in _rows(result, kind, fetch):
            resource = Resource(row.location or "global", kind, row.id)
            result.resources.add(resource)
            group_id = row.id.lower().split("/providers/", 1)[0]
            if group_id in groups:
                result.relationships.add(Relationship(resource, groups[group_id], Edge.ATTACHED_TO, "id"))
    return result


def _gcp_instances(credentials, project):
    pages = gcp_cloud._ic(credentials).aggregated_list(project=project, timeout=10, retry=None)
    for zone, scoped in islice(pages, MAX_ROWS):
        for row in scoped.instances or []:
            yield zone.rsplit("/", 1)[-1], row


def gcp(credentials, region, expected_account):
    project = gcp_cloud._pid(credentials)
    if project != expected_account:
        raise ValueError("Cloud account identity changed")
    result = Observation(project)
    parent = Resource("global", "project", project)
    for zone, row in _rows(result, "instance", lambda: _gcp_instances(credentials, project)):
        resource = Resource(zone, "instance", str(row.id))
        result.resources.update((resource, parent))
        result.relationships.add(Relationship(resource, parent, Edge.ATTACHED_TO, "project"))
    buckets = lambda: gcp_cloud._storage(credentials).list_buckets(max_results=MAX_ROWS, timeout=10, retry=None)
    for bucket in _rows(result, "bucket", buckets):
        resource = Resource((bucket.location or "global").lower(), "bucket", bucket.name)
        result.resources.update((resource, parent))
        result.relationships.add(Relationship(resource, parent, Edge.ATTACHED_TO, "project"))
    return result
