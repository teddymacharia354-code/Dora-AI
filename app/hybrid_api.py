"""Hybrid AI endpoints (#BuildHybridAI).

The model loop runs in the browser through Firebase AI Logic:
  * online  -> cloud Gemini (function calling) drives Dora's tools through /api/hybrid/tool
  * offline -> Gemini Nano on the device answers from the last encrypted cloud snapshot and saves drafts

The server keeps every guarantee it had before: tools run here with the same per-user/per-org checks, the model
never executes anything (deploy only proposes a plan) and a human still approves every plan.
"""
from datetime import datetime, timedelta, timezone
import uuid
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import delete, update
from sqlalchemy.orm import Session
from . import agent, aws, azure_cloud, bindings, gcp_cloud, memory, models, secretscan
from .config import settings
from .db import get_db
from .security import current_user, decrypt_json

router = APIRouter(prefix="/api/hybrid")

# Read-only inspect targets collected into the offline snapshot, per provider.
SNAPSHOT_TARGETS = {
    "aws": ["ec2", "s3", "security_groups"],
    "azure": ["resource_groups", "vms", "storage_accounts", "nsgs"],
    "gcp": ["instances", "buckets", "firewalls"],
}
_PROVIDERS = {"aws": aws, "azure": azure_cloud, "gcp": gcp_cloud}
MAX_TOOL_CALLS_PER_TURN = 24


# ---------- public config for the Firebase web SDK ----------
@router.get("/config")
def config():
    s = settings
    # Debug tokens are supplied by localhost browsers only; never expose server-side token material.
    appcheck = {"enterprise_key": s.appcheck_recaptcha_enterprise_key, "v3_key": s.appcheck_recaptcha_v3_key}
    return {
        "firebase": {"apiKey": s.firebase_api_key, "authDomain": s.firebase_auth_domain,
                     "projectId": s.firebase_project_id, "storageBucket": s.firebase_storage_bucket,
                     "messagingSenderId": s.firebase_messaging_sender_id, "appId": s.firebase_app_id,
                     "measurementId": s.firebase_measurement_id},
        "appcheck": appcheck,
        "cloud_model": s.cloud_model,
        "snapshot_minutes": s.snapshot_minutes,
        "tools": gemini_tools(),
    }


# ---------- tool schema adapted for Gemini function calling ----------
def gemini_tools() -> list[dict]:
    """Gemini's schema has no free-form maps, so deploy's files/assets become lists of {path, content...}.
    normalize_args() converts them back before the tool runs."""
    out = []
    for t in agent.TOOLS:
        params = _clean_schema(t["parameters"])
        if t["name"] == "deploy":
            props = params["properties"]
            props["files"] = {"type": "array", "description": "Every OpenTofu file of the project (*.tf / *.tfvars only)",
                              "items": {"type": "object", "properties": {
                                  "name": {"type": "string"}, "content": {"type": "string"}},
                                  "required": ["name", "content"]}}
            props["assets"] = {"type": "array", "description": "Files under assets/ (code, html, user-data). Give content, "
                               "or attachment_id for an uploaded file, or base64 for binary",
                               "items": {"type": "object", "properties": {
                                   "path": {"type": "string", "description": "assets/<name>"},
                                   "content": {"type": "string"}, "attachment_id": {"type": "integer"},
                                   "base64": {"type": "string"}}, "required": ["path"]}}
        decl = {"name": t["name"], "description": t["description"]}
        if params.get("properties"):
            decl["parameters"] = params
        out.append(decl)
    return out


def _clean_schema(s: dict) -> dict:
    s = dict(s)
    if s.get("type") == "object":
        s["properties"] = {k: _clean_schema(v) for k, v in (s.get("properties") or {}).items()}
        if "required" in s:
            s["required"] = [r for r in s["required"] if r in s["properties"]]
    if s.get("type") == "array" and "items" in s:
        s["items"] = _clean_schema(s["items"])
    return s


def normalize_args(name: str, args: dict) -> dict:
    args = dict(args or {})
    if name == "deploy":
        files = args.get("files")
        if isinstance(files, list):
            args["files"] = {f["name"]: f.get("content", "") for f in files if isinstance(f, dict) and f.get("name")}
        assets = args.get("assets")
        if isinstance(assets, list):
            conv = {}
            for a in assets:
                if not isinstance(a, dict) or not a.get("path"):
                    continue
                path = a["path"] if a["path"].startswith("assets/") else "assets/" + a["path"].lstrip("/")
                if a.get("attachment_id") is not None:
                    conv[path] = {"attachment_id": int(a["attachment_id"])}
                elif a.get("base64"):
                    conv[path] = {"base64": a["base64"]}
                else:
                    conv[path] = {"content": a.get("content", "")}
            args["assets"] = conv
    for k in ("account_id", "attachment_id"):
        if k in args and isinstance(args[k], float) and args[k].is_integer():
            args[k] = int(args[k])  # JSON numbers from the model
    return args


# ---------- one chat turn = start -> (tool)* -> finish ----------
def _conv(db, u, cid) -> models.Conversation:
    conv = db.get(models.Conversation, cid) if cid else None
    if not conv or conv.user_id != u.id:
        raise HTTPException(404, "conversation not found")
    return conv


class StartIn(BaseModel):
    message: str = Field(min_length=1, max_length=20000)
    conversation_id: int | None = None
    attachment_ids: list[int] = []


@router.post("/turn/start")
def turn_start(b: StartIn, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    if b.conversation_id:
        conv = _conv(db, u, b.conversation_id)
    else:
        conv = models.Conversation(org_id=u.org_id, user_id=u.id)
        db.add(conv)
        db.commit()
    text, found = secretscan.redact(b.message)  # secrets never reach the model or the database
    atts = []
    for aid in b.attachment_ids[:10]:
        att = db.get(models.Attachment, aid)
        if att and att.org_id == u.org_id and att.user_id == u.id:
            att.conversation_id = conv.id
            atts.append(att)
    db.commit()
    system, history, turn = agent.prepare_turn(db, u, conv, text, atts)
    db.execute(delete(models.HybridTurnUsage).where(models.HybridTurnUsage.created < datetime.now(timezone.utc) - timedelta(days=1)))
    turn_id = str(uuid.uuid4())
    db.add(models.HybridTurnUsage(id=turn_id, user_id=u.id, conversation_id=conv.id, calls=0))
    db.commit()
    notice = ("Heads up: your message contained " + secretscan.describe(found) +
              ". I removed it before saving or using it, and I won't deploy secrets. Rotate it if it was real.") if found else ""
    return {"conversation_id": conv.id, "system": system, "history": history, "turn": turn, "user_text": text,
            "notice": notice, "max_tool_calls": MAX_TOOL_CALLS_PER_TURN, "turn_id": turn_id}


class ToolIn(BaseModel):
    conversation_id: int
    turn_id: str = Field(min_length=36, max_length=36)
    name: str = Field(min_length=1, max_length=64)
    args: dict = {}


@router.post("/tool")
def tool(b: ToolIn, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    conv = _conv(db, u, b.conversation_id)
    if b.name not in {t["name"] for t in agent.TOOLS}:
        return {"result": {"error": f"unknown tool {b.name}"}, "plan_ids": []}
    # A conditional UPDATE is atomic across workers: exactly 24 requests can claim a slot.
    claimed = db.execute(
        update(models.HybridTurnUsage)
        .where(models.HybridTurnUsage.id == b.turn_id,
               models.HybridTurnUsage.user_id == u.id,
               models.HybridTurnUsage.conversation_id == conv.id,
               models.HybridTurnUsage.calls < MAX_TOOL_CALLS_PER_TURN)
        .values(calls=models.HybridTurnUsage.calls + 1)
        .returning(models.HybridTurnUsage.calls)
    ).scalar_one_or_none()
    if claimed is None:
        db.rollback()
        raise HTTPException(429, "Maximum of 24 tool calls reached for this turn. Start a new message to continue.")
    db.commit()
    plan_ids: list[int] = []
    result = agent.run_tool(db, u, conv, b.name, normalize_args(b.name, b.args), plan_ids)
    return {"result": result, "plan_ids": plan_ids}


class FinishIn(BaseModel):
    conversation_id: int
    turn_id: str = Field(min_length=36, max_length=36)
    user_text: str = Field(min_length=1, max_length=20000)
    reply: str = Field(default="", max_length=60000)
    plan_ids: list[int] = []
    attachment_ids: list[int] = []
    inference_source: str = Field(default="in_cloud", pattern="^(in_cloud|on_device)$")
    notice: str = ""


@router.post("/turn/finish")
def turn_finish(b: FinishIn, u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    conv = _conv(db, u, b.conversation_id)
    text, _ = secretscan.redact(b.user_text)
    reply, _ = secretscan.redact(b.reply or "(no response)")
    # Only plans that really belong to this chat and user can be attached to the message.
    plan_ids = [p.id for p in db.query(models.Plan).filter(models.Plan.id.in_(b.plan_ids or [-1])).all()
                if p.conversation_id == conv.id and p.org_id == u.org_id]
    if b.notice:
        reply = b.notice + "\n\n" + reply
    memory.save_turn(db, u, conv, text, reply, plan_ids, b.attachment_ids[:10])
    models.audit(db, u.org_id, u.id, "ai.turn", conversation_id=conv.id, inference_source=b.inference_source,
                 plans=plan_ids)
    db.execute(delete(models.HybridTurnUsage).where(
        models.HybridTurnUsage.id == b.turn_id,
        models.HybridTurnUsage.user_id == u.id,
        models.HybridTurnUsage.conversation_id == conv.id))
    db.commit()
    return {"conversation_id": conv.id, "reply": reply, "plan_ids": plan_ids, "title": conv.title,
            "context": bindings.describe(bindings.resolve(db, u, conv))}


# ---------- cloud snapshot for offline mode ----------
def compact(provider: str, target: str, data) -> list[dict]:
    """Turn an inspect() result into short, uniform rows that fit Gemini Nano's context window."""
    rows = []
    if not isinstance(data, dict):
        return rows
    for key, items in data.items():
        if not isinstance(items, list):
            continue
        for it in items:
            if not isinstance(it, dict):
                continue
            name = it.get("name") or it.get("bucket") or it.get("id") or it.get("group") or it.get("rule") or it.get("nsg")
            status = it.get("state") or it.get("status") or it.get("power_state")
            if isinstance(status, str):
                status = status.replace("PowerState/", "")
            row = {"kind": _KIND.get((provider, target), target), "name": str(name or "?")}
            if it.get("id") and it.get("id") != name:
                row["id"] = it["id"]
            loc = it.get("location") or it.get("zone")
            if loc:
                row["location"] = loc
            if status:
                row["status"] = str(status)
            size = it.get("type") or it.get("size") or it.get("machine_type") or it.get("sku")
            if size:
                row["size"] = str(size)
            if it.get("public_ip"):
                row["public_ip"] = it["public_ip"]
            if it.get("managed_by_dora"):
                row["dora"] = True
            if target in ("security_groups", "nsgs", "firewalls"):
                row["warning"] = "open to the internet"
                ports = it.get("ports") or ([it.get("from"), it.get("to")] if it.get("from") is not None else None)
                if ports:
                    row["ports"] = str(ports)
            if target == "s3" and it.get("public_access_block") not in (None, "all_blocked"):
                row["warning"] = "public access not fully blocked"
            rows.append(row)
    return rows


_KIND = {("aws", "ec2"): "EC2 instance", ("aws", "s3"): "S3 bucket", ("aws", "security_groups"): "Security group rule",
         ("azure", "resource_groups"): "Resource group", ("azure", "vms"): "Virtual machine",
         ("azure", "storage_accounts"): "Storage account", ("azure", "nsgs"): "NSG rule",
         ("gcp", "instances"): "VM instance", ("gcp", "buckets"): "Storage bucket", ("gcp", "firewalls"): "Firewall rule"}


@router.get("/snapshot")
def snapshot(u: models.User = Depends(current_user), db: Session = Depends(get_db)):
    """Read-only inventory of every account the user may use. The browser encrypts it and keeps only the latest
    (plus one previous copy to show what changed)."""
    accounts = []
    for a in bindings.usable_accounts(db, u):
        mod, creds = _PROVIDERS.get(a.provider), None
        entry = {"account_id": a.id, "name": a.name, "provider": a.provider, "region": a.region or "",
                 "resources": [], "errors": []}
        try:
            creds = decrypt_json(a.creds_enc)
        except Exception:
            entry["errors"].append("credentials unreadable")
        for target in SNAPSHOT_TARGETS.get(a.provider, []) if creds and mod else []:
            try:
                entry["resources"] += compact(a.provider, target, mod.inspect(creds, target))
            except Exception as e:  # one failing API must not lose the rest of the snapshot
                entry["errors"].append(f"{target}: {type(e).__name__}")
        accounts.append(entry)
    models.audit(db, u.org_id, u.id, "snapshot", accounts=len(accounts))
    db.commit()
    return {"taken_at": datetime.now(timezone.utc).isoformat(), "accounts": accounts}
