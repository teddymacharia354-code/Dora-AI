from types import SimpleNamespace

from app import agent, hybrid_api
from app.graph import tools


def test_graph_tools_are_registered_and_reject_raw_query_arguments(monkeypatch):
    names = {tool["name"] for tool in hybrid_api.gemini_tools()}
    assert tools.NAMES <= names
    monkeypatch.setattr(tools.bindings, "resolve", lambda *a: {"account": SimpleNamespace(id=8)})
    conversation = SimpleNamespace(workspace_id=2)
    assert "Invalid" in agent.run_tool(None, None, conversation, "get_resource_dependencies",
                                      {"resource_key": "a" * 64, "cypher": "MATCH (n) RETURN n"}, [])["error"]
    assert "Invalid" in agent.run_tool(None, None, conversation, "get_resource_dependencies",
                                      {"resource_key": "a" * 64, "depth": 100}, [])["error"]
