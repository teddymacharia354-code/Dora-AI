from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app import automation_spec, memory, models


def test_resource_notes_are_excluded_from_general_memory():
    engine = create_engine("sqlite://")
    models.Base.metadata.create_all(engine)
    user = SimpleNamespace(org_id=1, id=1)
    with Session(engine) as db:
        memory.remember(db, user, None, "resource_note", "resource:key", "Private infrastructure context", resource=True)
        assert not memory.memories_text(db, user)
        assert memory.search(db, user, "infrastructure")["memories"] == []
        with pytest.raises(ValueError):
            memory.remember(db, user, None, "resource_note", "resource:key", "No scoped entry point")


def test_automation_cache_target_requires_explicit_scope():
    definition = {"name": "Cached investigation", "provider": "aws", "permission_level": 1,
                  "steps": [{"type": "inspect", "target": "dii_observations"}, {"type": "report"}]}
    _, errors = automation_spec.validate_definition(definition)
    assert any("declares no scope" in error for error in errors)
    definition["scope"] = {"targets": ["dii_observations"]}
    normalized, errors = automation_spec.validate_definition(definition)
    assert not errors
    assert normalized["steps"][0]["target"] == "dii_observations"
