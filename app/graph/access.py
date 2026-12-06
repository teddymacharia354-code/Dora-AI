"""DII authorization shared by the API and agent."""
from fastapi import HTTPException

from .. import bindings, contexts, models


def scoped_account(db, user, account_id, workspace_id):
    org = db.get(models.Org, user.org_id)
    account = bindings.get_account(db, user, account_id)
    if (org is None or org.deleted_at is not None or account is None or not account.provider_account_id
            or account.workspace_id != workspace_id):
        raise HTTPException(404, "Cloud account is unavailable in this scope")
    if workspace_id is not None:
        try:
            contexts.workspace(db, user, workspace_id, org=user.org_id)
        except contexts.ContextError as exc:
            raise HTTPException(404, "Workspace is unavailable") from exc
    if not contexts.provider_allowed(db, user.org_id, account.provider, workspace_id):
        raise HTTPException(404, "Cloud account is unavailable in this scope")
    return account
