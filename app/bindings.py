"""Per-user, per-chat provider + account + region binding.
Rules: one plan = one user + one org + one provider + one account + one region. Bound at proposal, re-checked at execution.
An account is usable by a user only if it is in their org AND (shared with the org OR owned by them OR legacy org-wide)."""
from . import contexts, models
from .regions import is_real_region, label, normalize_region


class BindingError(Exception):
    pass


def can_use(user, acct, workspace_id=None, *, org_id=None) -> bool:
    if not acct or acct.status != "active" or acct.org_id != (user.org_id if org_id is None else org_id):
        return False
    if (acct.connection_state or "connected") != "connected":
        return False  # connecting, needs attention, disconnected, revoked or error connections are never used
    if (acct.scope or {}).get("group_only"):
        return False  # an organization connection is a group; its per-account entries are the usable accounts
    if not in_workspace(acct, workspace_id):
        return False  # a workspace-scoped account is never used outside its workspace
    return bool(acct.shared or acct.owner_user_id is None or acct.owner_user_id == user.id)


def in_workspace(acct, workspace_id) -> bool:
    """A workspace-scoped account may only be used from that workspace; organization-wide accounts fit anywhere."""
    if workspace_id is None:
        return True
    return getattr(acct, "workspace_id", None) in (None, int(workspace_id))


def usable_accounts(db, user, workspace_id=None) -> list:
    rows = db.query(models.CloudAccount).filter_by(org_id=user.org_id, status="active").order_by(models.CloudAccount.id).all()
    return [a for a in rows if can_use(user, a, workspace_id) and _can_see_account_workspace(db, user, a)]


def get_account(db, user, account_id):
    a = db.get(models.CloudAccount, int(account_id)) if account_id else None
    return a if can_use(user, a) and _can_see_account_workspace(db, user, a) else None


def _can_see_account_workspace(db, user, account):
    if account.workspace_id is None:
        return True
    workspace = db.get(models.Workspace, account.workspace_id)
    return bool(workspace and workspace.org_id == account.org_id and contexts.can_see_workspace(db, user, workspace))


def resolve(db, user, conv) -> dict:
    """-> {"account": CloudAccount|None, "region": str|None, "source": str}. Never returns an unusable account.

    A chat that belongs to a workspace only ever resolves to an account of that workspace. If its bound account no
    longer fits, resolution stops honestly (source="workspace_mismatch") instead of silently switching to another
    account: the caller asks the customer to choose one.
    """
    ws_id = getattr(conv, "workspace_id", None) if conv is not None else None
    acct, source = None, None
    if conv is not None and conv.account_id:
        candidate = get_account(db, user, conv.account_id)
        if candidate is not None and not in_workspace(candidate, ws_id):
            return {"account": None, "region": None, "source": "workspace_mismatch"}
        acct, source = candidate, "chat"
    if acct is None and user.default_account_id:
        candidate = get_account(db, user, user.default_account_id)
        if candidate is not None and in_workspace(candidate, ws_id):
            acct, source = candidate, "default"
    if acct is None:
        acc = usable_accounts(db, user, ws_id)
        if len(acc) == 1:
            acct, source = acc[0], "only-account"
    if acct is None:
        return {"account": None, "region": None, "source": None}
    region = None
    if conv is not None and conv.region and conv.account_id in (None, acct.id):
        region = conv.region
    elif user.default_region and user.default_account_id == acct.id:
        region = user.default_region
    elif is_real_region(acct.region):
        region = acct.region
    return {"account": acct, "region": region, "source": source}


def describe(b: dict) -> dict:
    a = b["account"]
    if not a:
        return {"account_id": None, "provider": None, "name": None, "region": None, "label": "No account connected"}
    return {"account_id": a.id, "provider": a.provider, "name": a.name, "region": b["region"],
            "label": f"{a.name} \u2022 {b['region'] or 'region not set'}"}


def find_account(db, user, *, account_id=None, name=None, provider=None, workspace_id=None):
    """Pick an account the user may use. Raises BindingError with a plain message (never leaks other users' accounts)."""
    acc = usable_accounts(db, user, workspace_id)
    if account_id:
        a = next((x for x in acc if x.id == int(account_id)), None)
        if not a:
            raise BindingError("I can't find that cloud account among the ones you can use. Check Cloud Accounts in the website.")
        return a
    if name:
        m = [x for x in acc if x.name.strip().lower() == name.strip().lower()] or \
            [x for x in acc if name.strip().lower() in x.name.lower()]
        if provider:
            m = [x for x in m if x.provider == provider]
        if len(m) == 1:
            return m[0]
        if not m:
            raise BindingError(f"No cloud account named '{name}'. Connect it first in Cloud Accounts.")
        raise BindingError("More than one account matches that name; tell me which one (" + ", ".join(x.name for x in m) + ").")
    if provider:
        m = [x for x in acc if x.provider == provider]
        if not m:
            raise BindingError(f"Connect {label(provider)} first in Cloud Accounts.")
        if len(m) > 1:
            raise BindingError(f"You have several {label(provider)} accounts (" + ", ".join(x.name for x in m) +
                               "); tell me which one to use.")
        return m[0]
    raise BindingError("Tell me which account to use (name or provider).")


def switch(db, user, conv, *, account_id=None, name=None, provider=None, region=None, make_default=False) -> dict:
    """Change the binding for THIS chat only (and the user's default when make_default). Other chats are untouched."""
    cur = resolve(db, user, conv)
    ws_id = getattr(conv, "workspace_id", None) if conv is not None else None
    if account_id or name or provider:
        acct = find_account(db, user, account_id=account_id, name=name, provider=provider, workspace_id=ws_id)
    elif cur["account"]:
        acct = cur["account"]
    else:
        raise BindingError("No cloud account is selected. Connect one in Cloud Accounts, then tell me which to use.")
    if not in_workspace(acct, ws_id):
        raise BindingError(f"Account '{acct.name}' belongs to a different workspace. Choose an account from this "
                           "workspace (or move the chat) before switching.")
    if region:
        try:
            region = normalize_region(acct.provider, region)
        except ValueError as e:
            raise BindingError(str(e))
    else:  # keep the chat's region when the account changes only if it is valid for the new provider
        region = None
        for cand in (conv.region if conv is not None else None, cur["region"], acct.region):
            if cand and is_real_region(cand):
                try:
                    region = normalize_region(acct.provider, cand)
                    break
                except ValueError:
                    continue
    if conv is not None:
        conv.account_id, conv.region = acct.id, region
    if make_default:
        user.default_account_id, user.default_region = acct.id, region
        _remember_pref(db, user, acct, region)
    models.audit(db, user.org_id, user.id, "context.switched", conversation_id=getattr(conv, "id", None),
                 account_id=acct.id, provider=acct.provider, region=region, default=bool(make_default))
    db.commit()
    return {"account": acct, "region": region, "source": "chat"}


def _remember_pref(db, user, acct, region):
    key = "default_cloud"
    row = db.query(models.Memory).filter_by(org_id=user.org_id, user_id=user.id, kind="pref", key=key).first()
    val = f"Default: {label(acct.provider)} account '{acct.name}' (id {acct.id}), region {region or 'not set'}"
    if row:
        row.value, row.updated = val, models.now()
    else:
        db.add(models.Memory(org_id=user.org_id, user_id=user.id, kind="pref", key=key, value=val))


def assert_plan_binding(db, plan, acct):
    """Execution-time re-check (the proposal-time check is the policy + resolve). Raises BindingError."""
    if not acct or acct.org_id != plan.org_id or acct.status != "active" or not acct.creds_enc:
        raise BindingError("The cloud account for this plan is not active any more. Reconnect it in Cloud Accounts and ask me again.")
    if acct.id != plan.account_id or ((plan.hash_v or 1) >= 2 and acct.provider != plan.provider):
        raise BindingError(f"This plan was made for {label(plan.provider)} and a different account. I won't run it here.")
    if (plan.hash_v or 1) >= 2 and not is_real_region(plan.region):
        raise BindingError("This plan has no region. Ask me to prepare it again.")
    creator = db.get(models.User, plan.created_by)
    if not creator or contexts.role_of(db, creator, plan.org_id) is None:
        raise BindingError("The person who requested this plan is no longer in the organization.")
    scope = contexts.plan_workspace_id(db, plan)
    if acct.workspace_id not in (None, scope) or not can_use(creator, acct, scope, org_id=plan.org_id):
        raise BindingError(f"The person who requested this plan can't use account '{acct.name}' any more "
                           "(it is no longer shared with them, or it is not part of this plan's workspace). "
                           "Connect or switch accounts in the website and ask again.")
    if scope is not None:
        try:
            contexts.require(db, creator, "use_cloud", org=plan.org_id, workspace_id=scope)
        except contexts.ContextError as exc:
            raise BindingError("The person who requested this plan no longer has access to use this workspace.") from exc
