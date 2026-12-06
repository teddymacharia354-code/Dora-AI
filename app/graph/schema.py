"""Versioned property graph vocabulary and schema marker."""

from enum import Enum

VERSION = 1


class Node(str, Enum):
    ORGANIZATION = "Organization"
    WORKSPACE = "Workspace"
    ACCOUNT = "CloudAccount"
    RESOURCE = "CloudResource"
    PLAN = "InfrastructurePlan"
    CHANGE = "Change"
    APPROVAL = "Approval"
    EXECUTION = "Execution"
    FINDING = "Finding"
    AUTOMATION = "Automation"
    AUTOMATION_RUN = "AutomationRun"
    MEMORY = "MemoryFact"
    INCIDENT = "Incident"


class Edge(str, Enum):
    CONTAINS = "CONTAINS"
    DEPENDS_ON = "DEPENDS_ON"
    HOSTS = "HOSTS"
    ATTACHED_TO = "ATTACHED_TO"
    ROUTES_TO = "ROUTES_TO"
    AUTHORIZED_BY = "AUTHORIZED_BY"
    READS_FROM = "READS_FROM"
    WRITES_TO = "WRITES_TO"
    AFFECTS = "AFFECTS"
    PROPOSED_BY = "PROPOSED_BY"
    APPROVED_BY = "APPROVED_BY"
    EXECUTED_AS = "EXECUTED_AS"
    OBSERVED_IN = "OBSERVED_IN"
    MONITORED_BY = "MONITORED_BY"
    DERIVED_FROM = "DERIVED_FROM"


READ_VERSION = "MATCH (s:DoraSchema {id: 'schema'}) RETURN s.version AS version LIMIT 2"
CREATE_VERSION = "CREATE (:DoraSchema {id: 'schema', version: $version})"
