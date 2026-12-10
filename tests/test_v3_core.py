"""v3 core on SQLite: hash v2, per-user/per-chat binding, memory windows, bound proposals, secret handling."""
import os
import tempfile
os.environ.setdefault("JWT_SECRET", "x" * 40)
os.environ.setdefault("FERNET_KEY", "MDEyMzQ1Njc4OTAxMjM0NTY3ODkwMTIzNDU2Nzg5MDE=")
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "v3.db")
import pytest
from app.db import Base, engine, SessionLocal
from app import bindings, memory, models, tfservice
from app.config import settings
from app.planning import compute_hash, plan_digest
from app.security import encrypt_json

GOOD = 'resource "aws_s3_bucket" "b" {\n  bucket = "my-test-bucket-123"\n}\n'


@pytest.fixture()
def env():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    s = SessionLocal()
    org, org2 = models.Org(name="o"), models.Org(name="o2")
    s.add_all([org, org2]); s.flush()
    a = models.User(email="a@x.com", password_hash="x", org_id=org.id, role="admin")
    b = models.User(email="b@x.com", password_hash="x", org_id=org.id, role="member")
    c = models.User(email="c@x.com", password_hash="x", org_id=org2.id, role="admin")
    s.add_all([a, b, c]); s.flush()
    mk = lambda org_id, prov, name, region, owner, shared: models.CloudAccount(
        org_id=org_id, provider=prov, name=name, region=region, owner_user_id=owner, shared=shared,
        creds_enc=encrypt_json({"access_key_id": "k", "secret_access_key": "s", "region": region}))
    test = mk(org.id, "aws", "AWS test", "us-east-1", a.id, True)
    prod = mk(org.id, "aws", "AWS prod", "us-east-1", a.id, False)   # private to a
    other = mk(org2.id, "aws", "Other org", "us-east-1", c.id, True)
    s.add_all([test, prod, other]); s.commit()
    yield s, a, b, c, test, prod, other
    s.close()


def conv(s, u):
    c = models.Conversation(org_id=u.org_id, user_id=u.id)
    s.add(c); s.commit()
    return c


def test_hash_v2_binds_user_account_region(env):
    s, a, b, c, test, prod, other = env
    def plan(**kw):
        d = dict(org_id=a.org_id, account_id=test.id, created_by=a.id, title="t", actions=[{"type": "x", "params": {}}],
                 plan_hash="h", provider="aws", region="us-east-1", hash_v=2, kind="actions")
        d.update(kw)
        return models.Plan(**d)
    base = plan_digest(plan())
    assert plan_digest(plan()) == base
    assert plan_digest(plan(created_by=b.id)) != base
    assert plan_digest(plan(account_id=prod.id)) != base
    assert plan_digest(plan(region="eu-west-1")) != base
    assert plan_digest(plan(provider="azure")) != base
    # v1 plans still verify exactly as before
    p1 = plan(hash_v=1, provider=None, region=None)
    assert plan_digest(p1) == compute_hash(test.id, p1.actions)


def test_private_accounts_are_not_usable_by_others(env):
    s, a, b, c, test, prod, other = env
    assert bindings.can_use(a, prod) and not bindings.can_use(b, prod)
    assert bindings.can_use(b, test)            # shared with the org
    assert not bindings.can_use(a, other) and not bindings.can_use(c, test)   # never another org
    assert {x.id for x in bindings.usable_accounts(s, b)} == {test.id}


def test_switch_is_per_chat_and_default_is_separate(env):
    s, a, b, c, test, prod, other = env
    c1, c2 = conv(s, a), conv(s, a)
    bindings.switch(s, a, c1, account_id=prod.id, region="eu-west-1")
    r1, r2 = bindings.resolve(s, a, c1), bindings.resolve(s, a, c2)
    assert (r1["account"].id, r1["region"]) == (prod.id, "eu-west-1")
    assert r2["account"] is None or r2["region"] != "eu-west-1"   # other chat unchanged
    bindings.switch(s, a, c2, account_id=test.id, make_default=True, region="ap-south-1")
    c3 = conv(s, a)
    r3 = bindings.resolve(s, a, c3)
    assert (r3["account"].id, r3["region"]) == (test.id, "ap-south-1")   # default applies to new chats
    assert bindings.resolve(s, a, c1)["region"] == "eu-west-1"            # explicit chat choice wins


def test_switch_rejects_unconnected_provider_unusable_account_and_bad_region(env):
    s, a, b, c, test, prod, other = env
    c1 = conv(s, b)
    with pytest.raises(bindings.BindingError, match="Connect Azure first in Cloud Accounts"):
        bindings.switch(s, b, c1, provider="azure")
    with pytest.raises(bindings.BindingError):
        bindings.switch(s, b, c1, account_id=prod.id)       # a's private account
    with pytest.raises(bindings.BindingError):
        bindings.switch(s, b, c1, account_id=other.id)      # another org's account
    with pytest.raises(bindings.BindingError):
        bindings.switch(s, b, c1, account_id=test.id, region="not-a-region")


def test_execution_recheck_rejects_wrong_user_account_region(env):
    s, a, b, c, test, prod, other = env
    cv = conv(s, a)
    bd = bindings.switch(s, a, cv, account_id=prod.id, region="eu-west-1")
    plan = tfservice.propose_bound(s, a, cv, bd, "site-prod", {"main.tf": GOOD}, title="t", summary="s")
    assert plan.hash_v == 2 and (plan.provider, plan.region, plan.account_id) == ("aws", "eu-west-1", prod.id)
    bindings.assert_plan_binding(s, plan, prod)                       # ok as proposed
    with pytest.raises(bindings.BindingError):
        bindings.assert_plan_binding(s, plan, test)                   # different account
    prod.shared = False; prod.owner_user_id = b.id; s.commit()        # creator lost access
    with pytest.raises(bindings.BindingError):
        bindings.assert_plan_binding(s, plan, prod)


def test_propose_rejects_wrong_provider_secret_and_region_override(env):
    s, a, b, c, test, prod, other = env
    cv = conv(s, a)
    bd = bindings.resolve(s, a, cv)
    bd = bindings.switch(s, a, cv, account_id=test.id, region="us-east-1")
    with pytest.raises(ValueError):   # azure resources on an AWS-bound chat
        tfservice.propose_bound(s, a, cv, bd, "x-proj", {"main.tf": 'resource "azurerm_resource_group" "r" {\n name="r"\n}\n'}, title="t", summary="s")
    with pytest.raises(ValueError, match="secret"):
        tfservice.propose_bound(s, a, cv, bd, "x-proj", {"main.tf": GOOD + '\nlocals {\n  k = "AKIAIOSFODNN7EXAMPLE"\n}\n'}, title="t", summary="s")
    with pytest.raises(ValueError, match="region"):
        tfservice.propose_bound(s, a, cv, bd, "x-proj", {"main.tf": 'provider "aws" {\n region = "eu-west-1"\n}\n' + GOOD}, title="t", summary="s")
    bd2 = {"account": None, "region": None, "source": None}
    with pytest.raises(ValueError, match="account"):
        tfservice.propose_bound(s, a, cv, bd2, "x-proj", {"main.tf": GOOD}, title="t", summary="s")


def test_memory_keeps_recent_in_full_and_summarizes_older_without_deleting(env):
    s, a, *_ = env
    cv = conv(s, a)
    for i in range(1, 26):
        s.add(models.Message(conversation_id=cv.id, role="user" if i % 2 else "assistant", content=f"message {i} full detail bucket-{i}"))
    s.commit()
    calls = []
    def fake(prev, msgs):
        calls.append(len(msgs))
        return (prev + f" | folded {len(msgs)}").strip()
    assert memory.maybe_summarize(s, cv, summarizer=fake)
    assert s.query(models.Message).filter_by(conversation_id=cv.id).count() == 25   # nothing deleted
    assert cv.summary_through > 0 and "folded" in cv.summary
    extra, msgs = memory.build_context(s, a, cv)
    last = [m["content"] for m in msgs[-settings.recent_messages:]]
    assert last == [f"message {i} full detail bucket-{i}" for i in range(26 - settings.recent_messages, 26)]  # FULL text
    assert msgs[0]["role"] == "user"
    assert "folded" in extra
    assert not memory.maybe_summarize(s, cv, summarizer=fake)                       # nothing new to fold


def test_memory_remember_refuses_secrets_and_search_is_scoped(env):
    s, a, b, c, *_ = env
    with pytest.raises(ValueError):
        memory.remember(s, a, None, "note", "key", "password = \"Zx9!kQ2mPw8sLd\"")
    memory.remember(s, a, None, "pref", "default region", "eu-west-1 is my favourite")
    assert memory.search(s, a, "favourite")["memories"]
    assert not memory.search(s, b, "favourite")["memories"]       # another user never sees it
    cv = conv(s, a)
    cv.title = "Static portfolio website"
    s.add(models.Message(conversation_id=cv.id, role="user", content="build a portfolio")); s.commit()
    assert memory.search(s, a, "portfolio")["chats"]
    assert not memory.search(s, b, "portfolio")["chats"]


def test_workspace_account_never_becomes_an_unscoped_chat_default(env):
    s, a, b, c, test, prod, other = env
    ws = models.Workspace(org_id=a.org_id, name="Scoped", slug="scoped")
    s.add(ws)
    s.flush()
    test.workspace_id = ws.id
    a.default_account_id = test.id
    chat = conv(s, a)
    assert not bindings.in_workspace(test, None)
    assert bindings.resolve(s, a, chat)["account"].id == prod.id
    chat.account_id = test.id
    assert bindings.resolve(s, a, chat)["source"] == "workspace_mismatch"
    chat.workspace_id = ws.id
    assert bindings.resolve(s, a, chat)["account"].id == test.id


def test_new_conversations_respect_workspace_membership(env):
    from fastapi import HTTPException

    from app import v3_api

    s, a, b, c, test, prod, other = env
    ws = models.Workspace(org_id=a.org_id, name="Restricted", slug="restricted")
    s.add(ws)
    s.flush()
    s.add(models.WorkspaceMember(workspace_id=ws.id, user_id=a.id, role="lead"))
    s.commit()
    body = v3_api.NewChatIn(workspace_id=ws.id, force_new=True)
    with pytest.raises(HTTPException) as exc:
        v3_api.new_chat(body, b, s)
    assert exc.value.status_code == 404
    created = v3_api.new_chat(body, a, s)
    assert created["workspace_id"] == ws.id
    assert v3_api.new_chat(v3_api.NewChatIn(force_new=True), a, s)["workspace_id"] is None
