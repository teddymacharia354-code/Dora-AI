"""Operation records and the three memory layers: real resource names, truthful statuses, dedupe, isolation."""
import os
import tempfile
os.environ.setdefault("JWT_SECRET", "x" * 40)
os.environ.setdefault("FERNET_KEY", "MDEyMzQ1Njc4OTAxMjM0NTY3ODkwMTIzNDU2Nzg5MDE=")
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "ops.db")
from datetime import timedelta
import pytest
from app.db import Base, engine, SessionLocal
from app import memory, models, opsrecord
from app.models import now
from app.security import encrypt_json


# ---------------------------------------------------------------- tofu JSON fixtures
def _rc(addr, typ, after, actions=("create",)):
    return {"address": addr, "type": typ, "mode": "managed", "change": {"actions": list(actions), "after": after}}


S3_PLAN = {
    "resource_changes": [
        _rc("aws_s3_bucket.demo", "aws_s3_bucket", {"bucket": "moses-demo-12", "tags": {}}),
        # child whose bucket is unknown at plan time (computed): grouped through the config reference
        _rc("aws_s3_bucket_public_access_block.demo", "aws_s3_bucket_public_access_block",
            {"block_public_acls": True, "block_public_policy": True, "ignore_public_acls": True,
             "restrict_public_buckets": True}),
        # child that already carries the parent's name: grouped by the same-name rule
        _rc("aws_s3_bucket_server_side_encryption_configuration.demo",
            "aws_s3_bucket_server_side_encryption_configuration",
            {"bucket": "moses-demo-12", "rule": [{"apply_server_side_encryption_by_default": [{"sse_algorithm": "AES256"}]}]}),
        _rc("random_id.suffix", "random_id", {"byte_length": 2}),
    ],
    "configuration": {"root_module": {"resources": [
        {"address": "aws_s3_bucket_public_access_block.demo",
         "expressions": {"bucket": {"references": ["aws_s3_bucket.demo.id", "aws_s3_bucket.demo"]}}},
    ]}},
}


def test_plan_resources_use_real_names_and_group_children():
    items = {r["address"]: r for r in opsrecord.plan_resources(S3_PLAN)}
    b = items["aws_s3_bucket.demo"]
    assert b["name"] == "moses-demo-12" and b["friendly_type"] == "S3 bucket"
    assert opsrecord.display_name(b) == 'S3 bucket "moses-demo-12"'
    pab = items["aws_s3_bucket_public_access_block.demo"]
    assert pab["parent"] == "aws_s3_bucket.demo" and pab["parent_name"] == "moses-demo-12"
    assert opsrecord.display_name(pab) == "Public access block for moses-demo-12"
    assert pab["security"] == ["public access blocked (all 4 settings on)"]
    enc = items["aws_s3_bucket_server_side_encryption_configuration.demo"]
    assert enc["parent"] == "aws_s3_bucket.demo" and enc["name"] is None  # not listed as a second "moses-demo-12"
    assert enc["security"] == ["default encryption AES256"]
    assert items["random_id.suffix"]["internal"] is True
    # the IaC label never becomes a name
    assert all("demo" != (r.get("name") or "") for r in items.values())
    assert opsrecord.iac_label('module.web.aws_s3_bucket.demo["a"]') == "demo"


def test_state_resources_azure_and_gcp():
    sj = {"values": {"root_module": {"resources": [
        {"address": "azurerm_resource_group.main", "type": "azurerm_resource_group", "mode": "managed",
         "values": {"name": "rg-shop-prod", "id": "/subscriptions/x/resourceGroups/rg-shop-prod"}},
        {"address": "azurerm_storage_account.sa", "type": "azurerm_storage_account", "mode": "managed",
         "values": {"name": "shopassets01", "min_tls_version": "TLS1_2", "https_traffic_only_enabled": True,
                    "allow_nested_items_to_be_public": False, "id": "/subscriptions/x/.../shopassets01"}},
    ], "child_modules": [{"resources": [
        {"address": "module.site.google_storage_bucket.site", "type": "google_storage_bucket", "mode": "managed",
         "values": {"name": "acme-site-eu", "public_access_prevention": "enforced", "uniform_bucket_level_access": True,
                    "self_link": "https://www.googleapis.com/storage/v1/b/acme-site-eu"}},
    ]}]}}}
    items = {r["address"]: r for r in opsrecord.state_resources(sj)}
    assert items["azurerm_storage_account.sa"]["name"] == "shopassets01"
    assert "minimum TLS TLS1_2" in items["azurerm_storage_account.sa"]["security"]
    assert "public blob access disabled" in items["azurerm_storage_account.sa"]["security"]
    g = items["module.site.google_storage_bucket.site"]
    assert g["name"] == "acme-site-eu" and g["identifier"].startswith("https://")
    assert "public access prevention enforced" in g["security"]
    assert opsrecord.resource_name(g) == "acme-site-eu"
    # a resource with no name attribute gets a friendly type, never the label
    assert opsrecord.display_name({"type": "aws_route_table_association", "friendly_type":
                                   opsrecord.friendly_type("aws_route_table_association")}) == "Route table association"


def test_security_facts_reports_weak_settings():
    f = opsrecord.security_facts("aws_s3_bucket_public_access_block",
                                 {"block_public_acls": True, "block_public_policy": False,
                                  "ignore_public_acls": True, "restrict_public_buckets": True})
    assert f and f[0].startswith("public access NOT fully blocked") and "block public policy" in f[0]
    assert opsrecord.security_facts("aws_db_instance", {"storage_encrypted": False, "publicly_accessible": False}) == \
        ["storage NOT encrypted", "not publicly accessible"]


def test_error_lines_find_tofu_diagnostics_logged_at_info():
    log = [{"level": "info", "msg": "aws_s3_bucket.demo: Creating..."},
           {"level": "info", "msg": "│ Error: creating S3 Bucket (moses-demo-12): BucketAlreadyExists"},
           {"level": "error", "msg": "apply failed"}]
    out = opsrecord.error_lines(log)
    assert any("BucketAlreadyExists" in x for x in out)


def test_error_lines_redact_secrets():
    log = [{"level": "info", "msg": "│ Error: bad key AKIAIOSFODNN7EXAMPLE rejected"}]
    assert "AKIAIOSFODNN7EXAMPLE" not in " ".join(opsrecord.error_lines(log))


def test_stage_is_truthful():
    mk = lambda m: [{"level": "stage", "msg": m}]
    assert opsrecord.stage("planning", "tf_plan", "queued", []) == "understanding"
    assert opsrecord.stage("planning", "tf_plan", "running", mk("access")) == "access"
    assert opsrecord.stage("planning", "tf_plan", "running", []) == "preparing"
    assert opsrecord.stage("proposed", "tf_plan", "completed", []) == "approval"
    # approved but the apply job has not started: NOT "building"
    assert opsrecord.stage("approved", "tf_plan", "completed", mk("preparing")) == "queued"
    assert opsrecord.stage("executing", "tf_apply", "running", mk("building")) == "building"
    # never "verifying" before the worker says so
    assert opsrecord.stage("executing", "tf_apply", "running", []) == "building"
    assert opsrecord.stage("executing", "tf_apply", "running", mk("verifying")) == "verifying"
    assert opsrecord.stage("completed", "tf_apply", "completed", []) == "ready"
    assert opsrecord.stage("completed", "tf_plan", "completed", [], no_changes=True) == "no_changes"
    assert opsrecord.stage("partial", "tf_apply", "failed", []) == "partial"
    assert opsrecord.technical_log(mk("building") + [{"level": "info", "msg": "tofu apply"}]) == ["tofu apply"]


def test_scrub_outputs_redacts_unmarked_secrets():
    out = opsrecord.scrub_outputs({"url": "https://x.example.com", "key": "AKIAIOSFODNN7EXAMPLE",
                                   "nested": {"k": ["AKIAIOSFODNN7EXAMPLE"]}})
    assert out["url"] == "https://x.example.com"
    assert "AKIAIOSFODNN7EXAMPLE" not in str(out)


# ---------------------------------------------------------------- DB-backed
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
    acct = models.CloudAccount(org_id=org.id, provider="aws", name="AWS test", region="us-east-1", owner_user_id=a.id,
                               shared=True, creds_enc=encrypt_json({"access_key_id": "k", "secret_access_key": "s"}))
    acct2 = models.CloudAccount(org_id=org2.id, provider="gcp", name="GCP", region="europe-west1", owner_user_id=c.id,
                                shared=True, creds_enc=encrypt_json({"x": "y"}))
    s.add_all([acct, acct2]); s.commit()
    yield s, a, b, c, acct, acct2
    s.close()


def _conv(s, u):
    c = models.Conversation(org_id=u.org_id, user_id=u.id)
    s.add(c); s.commit()
    return c


def _plan(s, u, acct, conv, status, tf=None, actions=None, title="Private S3 bucket", job=None, created=None):
    p = models.Plan(org_id=u.org_id, account_id=acct.id, created_by=u.id, conversation_id=conv.id if conv else None,
                    title=title, actions=actions or [], plan_hash="h", provider=acct.provider, region=acct.region,
                    kind="terraform", status=status, tf=tf or {})
    if created:
        p.created = created
    s.add(p); s.flush()
    if job:
        s.add(models.Job(plan_id=p.id, **job))
    s.commit()
    return p


def _actions():
    acts = []
    for r in opsrecord.plan_resources(S3_PLAN):
        acts.append({"address": r["address"], "type": r["type"], "actions": ["create"], **r})
    return acts


def _state_items():
    return [{**r, "action": "create", "identifier": "arn:aws:s3:::moses-demo-12" if r["type"] == "aws_s3_bucket" else ""}
            for r in opsrecord.plan_resources(S3_PLAN) if not r["internal"]]


def test_ledger_completed_and_verified(env):
    s, a, b, c, acct, acct2 = env
    cv = _conv(s, a)
    _plan(s, a, acct, cv, "completed", tf={"mode": "apply", "resources": _state_items(), "outputs": {"bucket": "moses-demo-12"}},
          actions=_actions(), job={"phase": "tf_apply", "status": "completed",
                                   "verification": [{"verified": True, "detail": "re-checked against the cloud API"}]})
    txt = memory.plan_ledger(s, cv)
    assert "SUCCESSFUL" in txt and 'S3 bucket "moses-demo-12"' in txt
    assert "Public access block for moses-demo-12" in txt and "public access blocked" in txt
    assert "verification: PASSED" in txt
    assert '"demo"' not in txt and "aws_s3_bucket.demo" not in txt  # the IaC label is not the bucket's name


def test_ledger_partial_lists_what_was_not_created(env):
    s, a, b, c, acct, acct2 = env
    cv = _conv(s, a)
    _plan(s, a, acct, cv, "partial",
          tf={"mode": "apply", "resources": _state_items()[:1],
              "not_created": ["Public access block for moses-demo-12"],
              "errors": ["creating S3 Bucket Public Access Block: AccessDenied"]},
          actions=_actions(), job={"phase": "tf_apply", "status": "failed",
                                   "verification": [{"verified": False, "detail": "apply exit code 1; state partially changed"}]})
    txt = memory.plan_ledger(s, cv)
    assert "PARTIALLY SUCCESSFUL" in txt and "SUCCESSFUL on" not in txt.replace("PARTIALLY SUCCESSFUL on", "")
    assert "NOT created: Public access block for moses-demo-12" in txt
    assert "failure reason:" in txt and "AccessDenied" in txt
    assert "verification: PASSED" not in txt


def test_ledger_no_changes_is_not_a_deploy(env):
    s, a, b, c, acct, acct2 = env
    cv = _conv(s, a)
    _plan(s, a, acct, cv, "completed", tf={"mode": "apply", "no_changes": True},
          job={"phase": "tf_plan", "status": "completed", "verification": [{"verified": True, "detail": "no changes"}]})
    txt = memory.plan_ledger(s, cv)
    assert "NO CHANGES NEEDED" in txt and "verification: PASSED" not in txt


def test_ledger_failed_shows_error_from_log(env):
    s, a, b, c, acct, acct2 = env
    cv = _conv(s, a)
    _plan(s, a, acct, cv, "failed", tf={"mode": "apply"}, actions=_actions(),
          job={"phase": "tf_apply", "status": "failed", "verification": [],
               "log": [{"level": "info", "msg": "│ Error: creating S3 Bucket (moses-demo-12): BucketAlreadyExists"}]})
    txt = memory.plan_ledger(s, cv)
    assert "FAILED" in txt and "BucketAlreadyExists" in txt and "SUCCESSFUL" not in txt


def test_ledger_newest_first(env):
    s, a, b, c, acct, acct2 = env
    cv = _conv(s, a)
    _plan(s, a, acct, cv, "failed", title="first")
    _plan(s, a, acct, cv, "completed", title="second", tf={"no_changes": True})
    txt = memory.plan_ledger(s, cv)
    assert txt.index('"second"') < txt.index('"first"')


def test_memories_text_separate_budgets_and_deploy_dedupe(env):
    s, a, b, c, acct, acct2 = env
    cv, other = _conv(s, a), _conv(s, a)
    ws = models.TfWorkspace(org_id=a.org_id, account_id=acct.id, name="site")
    s.add(ws); s.commit()
    memory.remember(s, a, None, "pref", "default region", "eu-west-1")
    for i in range(30):  # many deploy rows must not crowd the preference out
        p = _plan(s, a, acct, other, "completed", title=f"p{i}")
        p.workspace_id = ws.id
        s.add(models.Memory(org_id=a.org_id, user_id=a.id, kind="deploy", key=f"plan-{p.id}", plan_id=p.id,
                            conversation_id=other.id, value=f"Deployed version {i}"))
    s.commit()
    txt = memory.memories_text(s, a, conv=cv)
    assert "default region: eu-west-1" in txt
    assert txt.count("Deployed version") == 1  # legacy plan-N rows for one project collapse to the newest
    # the current chat's deploy records come from working memory, not repeated here
    assert "Deployed version" not in memory.memories_text(s, a, conv=other)


def test_remember_updates_case_insensitively(env):
    s, a, b, c, acct, acct2 = env
    r1 = memory.remember(s, a, None, "pref", "Default Region", "us-east-1")
    r2 = memory.remember(s, a, None, "pref", "default  region", "eu-west-1")
    assert r1["id"] == r2["id"] and r2["replaced_previous_value"] == "us-east-1"
    rows = s.query(models.Memory).filter_by(user_id=a.id, kind="pref").all()
    assert len(rows) == 1 and rows[0].value == "eu-west-1"
    with pytest.raises(ValueError):
        memory.remember(s, a, None, "pref", "key", "AKIAIOSFODNN7EXAMPLE")


def test_operation_history_scoping_and_filters(env):
    s, a, b, c, acct, acct2 = env
    cv = _conv(s, a)
    old = _plan(s, a, acct, cv, "completed", title="old one", created=now() - timedelta(days=40),
                tf={"resources": _state_items()})
    new = _plan(s, a, acct, cv, "failed", title="new one")
    cvc = _conv(s, c)
    theirs = _plan(s, c, acct2, cvc, "completed", title="other org")
    h = memory.operation_history(s, a, [acct.id], plan_id=old.id)
    assert h["operations"][0]["title"] == "old one"
    assert any(r["real_name"] == "moses-demo-12" for r in h["operations"][0]["resources"])
    assert [o["title"] for o in memory.operation_history(s, a, [acct.id], days=30)["operations"]] == ["new one"]
    assert [o["title"] for o in memory.operation_history(s, a, [acct.id], status="successful")["operations"]] == ["old one"]
    # same org, other user: cannot read a's plans
    assert memory.operation_history(s, b, [acct.id], plan_id=old.id)["operations"] == []
    assert memory.operation_history(s, b, [acct.id])["operations"] == []
    # other org: cannot read a's plans even by id
    assert memory.operation_history(s, c, [acct2.id], plan_id=old.id)["operations"] == []
    assert [o["title"] for o in memory.operation_history(s, c, [acct2.id])["operations"]] == ["other org"]
    # a's plan on an account a can no longer use is hidden
    assert memory.operation_history(s, a, [], plan_id=old.id)["operations"] == []
    assert theirs.id != old.id


def test_build_context_puts_operations_first(env):
    s, a, b, c, acct, acct2 = env
    cv = _conv(s, a)
    _plan(s, a, acct, cv, "completed", tf={"resources": _state_items()},
          job={"phase": "tf_apply", "status": "completed", "verification": [{"verified": True, "detail": "ok"}]})
    memory.remember(s, a, None, "pref", "naming", "kebab-case")
    extra, _ = memory.build_context(s, a, cv)
    assert extra.startswith("## Operations in this chat")
    assert "moses-demo-12" in extra and "naming: kebab-case" in extra


def test_operation_history_tool_is_wired():
    from app import agent, hybrid_api
    names = [t["name"] for t in agent.TOOLS]
    assert "operation_history" in names and names.index("operation_history") < names.index("search_memory")
    assert hybrid_api.normalize_args("operation_history", {"plan_id": 8.0, "days": 30.0}) == {"plan_id": 8, "days": 30}
    assert "Never use search_memory for this chat" in agent.SYSTEM


def test_channel_plan_text_uses_real_names():
    from types import SimpleNamespace
    from app import channels
    p = SimpleNamespace(id=8, title="Private bucket", status="proposed", account_id=1, provider="aws", region="us-east-1",
                        summary="", actions=_actions(), risks=[], est_monthly_cost=None, needs_confirm=False,
                        plan_hash="abcdef0123456789")
    txt = channels.format_plan(p, True)
    assert 'create S3 bucket "moses-demo-12"' in txt and "Public access block for moses-demo-12" in txt
    assert "aws_s3_bucket.demo" not in txt
