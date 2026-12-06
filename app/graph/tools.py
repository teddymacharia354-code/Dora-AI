"""Typed, read-only intelligence operations for the existing agent."""

from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .. import bindings
from .impact import report
from .queries import dependencies, inventory, shared_dependencies
from .store import GraphUnavailable


class InventoryInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    kind: str | None = Field(default=None, min_length=1, max_length=100)


class DependencyInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    resource_key: str = Field(pattern="^[a-f0-9]{64}$")
    direction: Literal["upstream", "downstream"] = "downstream"
    depth: int = Field(default=2, ge=1, le=4)


class SharedInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    first: str = Field(pattern="^[a-f0-9]{64}$")
    second: str = Field(pattern="^[a-f0-9]{64}$")


class ImpactInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    plan_id: int = Field(gt=0)


TOOL_SCHEMAS = [
    {"name": "search_infrastructure_graph", "description": "List observed resources on the account active in this chat.",
     "parameters": {"type": "object", "properties": {"kind": {"type": "string"}}}},
    {"name": "get_resource_dependencies", "description": "Trace observed upstream or downstream dependency paths. "
     "Use a resource key from inventory. Report evidence and observation times.",
     "parameters": {"type": "object", "required": ["resource_key"], "properties": {
         "resource_key": {"type": "string"}, "direction": {"type": "string", "enum": ["upstream", "downstream"]},
         "depth": {"type": "integer"},
     }}},
    {"name": "find_shared_dependencies",
     "description": "Compare the observed upstream dependency paths of two resources in this chat's account.",
     "parameters": {"type": "object", "required": ["first", "second"], "properties": {
         "first": {"type": "string"}, "second": {"type": "string"},
     }}},
    {"name": "analyze_change_impact", "description": "Read observed impact for a saved plan in the current account.",
     "parameters": {"type": "object", "required": ["plan_id"], "properties": {"plan_id": {"type": "integer"}}}},
]
NAMES = frozenset(tool["name"] for tool in TOOL_SCHEMAS)


def run(db, user, conversation, name, args):
    try:
        binding = bindings.resolve(db, user, conversation)
        account = binding["account"]
        if account is None:
            return {"error": "Choose an available account in this chat"}
        workspace = conversation.workspace_id
        if name == "search_infrastructure_graph":
            params = InventoryInput.model_validate(args)
            return inventory(db, user, account.id, workspace, kind=params.kind, limit=15)
        if name == "get_resource_dependencies":
            params = DependencyInput.model_validate(args)
            return dependencies(db, user, account.id, workspace, params.resource_key,
                                direction=params.direction, depth=params.depth, limit=15)
        if name == "find_shared_dependencies":
            params = SharedInput.model_validate(args)
            if params.first == params.second:
                return {"error": "Choose two different resources"}
            return shared_dependencies(db, user, account.id, workspace, params.first, params.second)
        params = ImpactInput.model_validate(args)
        return report(db, user, params.plan_id, workspace, account_id=account.id)
    except ValidationError:
        return {"error": "Invalid infrastructure intelligence tool arguments"}
    except (HTTPException, GraphUnavailable):
        return {"error": "Infrastructure intelligence is unavailable for this request"}
    except Exception:
        db.rollback()
        return {"error": "Infrastructure intelligence is temporarily unavailable"}
