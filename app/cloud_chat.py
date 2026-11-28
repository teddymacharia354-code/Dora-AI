"""Cloud chat worlds (spec PART 7-10).

A cloud chat belongs to exactly one provider, one account and (optionally) one workspace. The agent can inspect
read-only and propose plans; it can never execute. When no AI provider is configured Dora answers with a local,
deterministic helper that is honest about not being a model: it uses only facts from the active context and never
claims that anything was created.
"""
import json
import re
import time

from . import agent, ai_providers, bindings, memory, models, secretscan
from .config import settings

PROVIDER_WORDS = {"aws": ("aws", "amazon"), "gcp": ("gcp", "google cloud", "gcloud"), "azure": ("azure", "microsoft")}
CROSS = re.compile(r"\b(also|too|same (thing|again)|equivalent)\b", re.I)


class ChatError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def mentioned_providers(text: str) -> list[str]:
    t = (text or "").lower()
    return [p for p, words in PROVIDER_WORDS.items() if any(w in t for w in words)]


def cross_cloud(text: str, current: str | None) -> str | None:
    """A request that asks for the same work in another cloud must not silently change context (PART 10.C)."""
    if not current:
        return None
    others = [p for p in mentioned_providers(text) if p != current]
    if others and CROSS.search(text):
        return others[0]
    return None


def world(db, user, conv) -> dict:
    b = bindings.resolve(db, user, conv)
    a = b["account"]
    ws = db.get(models.Workspace, conv.workspace_id) if conv.workspace_id else None
    return {"conversation_id": conv.id, "provider": conv.provider, "account_id": a.id if a else None,
            "account_name": a.name if a else None, "account_identifier": a.provider_account_id if a else None,
            "region": b["region"], "workspace": None if not ws else {"id": ws.id, "name": ws.name,
                                                                    "is_production": bool(ws.is_production)},
            "permissions": a.permission_meta if a else None,
            "permission_summary": a.permission_summary if a else "", "source": b["source"]}


def _local_reply(text: str, ctx: dict, note: str) -> str:
    t = (text or "").strip().lower()
    provider = (ctx.get("provider") or "").upper()
    acct = ctx.get("account_name") or "no connected account"
    where = (f"{ctx.get('provider')} account **{acct}**"
             + (f" (region {ctx['region']})" if ctx.get("region") else "")) if ctx.get("account_id") else \
        "no connected cloud account in this chat"
    if re.match(r"^(hi|hello|hey|habari|jambo|salut|hola|bonjour)\b", t):
        return (f"Hi — you're in the {provider or 'cloud'} environment, working with {where}.\n\n"
                f"{note}\n\nTell me what you want to build, inspect or fix, and I'll ask the few questions needed "
                "to prepare a plan for your approval.")
    if any(w in t for w in ("help", "what can you do", "capabilities")):
        return ("I'm Dora, your cloud engineer. I can inspect the connected account (read-only), explain what "
                "exists, prepare infrastructure changes for your approval, and run them through OpenTofu only after "
                "you approve the exact plan.\n\n"
                f"Active context: {where}.\n\n{note}")
    if any(w in t for w in ("create", "build", "deploy", "bucket", "instance", "database", "vpc", "cluster")):
        return ("I can prepare that, but I need a model to design the configuration. " + note + "\n\n"
                "To prepare a correct plan I need: the resource name, the region, whether it must be private, and "
                "anything it must connect to. Nothing is created without your approval, and the plan is bound to "
                f"{where}.")
    return (f"I'm in the {provider or 'cloud'} environment with {where}. {note}\n\n"
            "Ask me to inspect something read-only, or describe the change you want and I'll prepare a plan for "
            "your approval.")


def send(db, user, conv, text: str, attachments=None) -> dict:
    if conv.provider is None:
        raise ChatError(422, "not_a_cloud_chat", "This is a personal chat. Open a cloud chat to work on infrastructure.")
    b = bindings.resolve(db, user, conv)
    if b["source"] == "workspace_mismatch":
        raise ChatError(409, "account_not_in_workspace",
                        "This chat's cloud account is not part of its workspace any more. Switch to an account "
                        "from this workspace to continue.")
    if not b["account"]:
        raise ChatError(409, "no_connection",
                        f"No verified {conv.provider.upper()} connection is active for this chat. Connect or "
                        "reconnect one in Connected Cloud Accounts.")
    text, found = secretscan.redact(text)
    plan_ids: list[int] = []
    ctx = world(db, user, conv)
    cross = cross_cloud(text, conv.provider)
    if cross:
        reply = (f"You're currently working in {conv.provider.upper()}. I can carry out the equivalent deployment "
                 f"in your connected {cross.upper()} environment by switching to that context and preparing the "
                 f"deployment there. Confirm the switch and I'll continue — the {cross.upper()} account's "
                 "permissions and approvals will apply.")
        memory.save_turn(db, user, conv, text, reply, [])
        return {"reply": reply, "plan_ids": [], "provider": "local", "context": ctx, "switch_required": cross,
                "notice": "Cross-cloud requests never change the active account silently."}
    t_ctx = time.monotonic()
    system, history, turn = agent.prepare_turn(db, user, conv, text, attachments or [])
    timings = {"context_ms": int((time.monotonic() - t_ctx) * 1000), "provider_ms": [], "tool_ms": [],
               "steps": 0, "tool_calls": 0}
    messages = history + [{"role": "user", "content": turn}]
    reply, used, error = "", None, None
    max_calls = max(1, settings.ai_max_tool_calls)
    # One turn budget for the model chain, so several slow steps cannot hold the request open indefinitely.
    deadline = time.monotonic() + max(5.0, settings.ai_timeout_seconds)
    seen: dict[str, int] = {}
    exhausted = False
    for step in range(max_calls):
        res = ai_providers.complete(system, messages, agent.TOOLS, deadline=deadline)
        timings["steps"] = step + 1
        if res.latency_ms is not None:
            timings["provider_ms"].append(res.latency_ms)
        if res.error:
            error = res.error
            break
        used = res
        if res.tool_calls:
            messages.append({"role": "assistant", "content": res.text, "tool_calls": res.tool_calls})
            for c in res.tool_calls:
                timings["tool_calls"] += 1
                if c.get("args_error"):
                    # Never execute a tool whose arguments the model could not produce; tell it why instead.
                    messages.append({"role": "tool", "tool_call_id": c["id"], "content": json.dumps({
                        "error": f"invalid tool arguments ({c['args_error']}); nothing was executed. "
                                 "Call the tool again with valid JSON arguments."})})
                    continue
                signature = f"{c['name']}:{json.dumps(c.get('args') or {}, sort_keys=True, default=str)}"
                seen[signature] = seen.get(signature, 0) + 1
                if seen[signature] > 2:
                    messages.append({"role": "tool", "tool_call_id": c["id"], "content": json.dumps({
                        "error": "this exact tool call already ran twice; do not repeat it. Use the previous result "
                                 "or answer the customer."})})
                    continue
                t_tool = time.monotonic()
                result = agent.run_tool(db, user, conv, c["name"], c["args"] or {}, plan_ids)
                timings["tool_ms"].append(int((time.monotonic() - t_tool) * 1000))
                messages.append({"role": "tool", "tool_call_id": c["id"],
                                 "content": json.dumps(result, default=str)[:12000]})
            if step == max_calls - 1:
                exhausted = True
            continue
        reply = res.text
        break
    provider_name = used.provider if used else "local"
    if not reply:
        if exhausted:
            error = error or "tool_limit"
            note = (f"I stopped after {max_calls} steps without a final answer, so I'm not going to keep looping. "
                    "Nothing was created or changed. Ask me to continue and I'll pick up from the plan shown below.")
        else:
            note = ("No AI model is configured on this server, so I can't design infrastructure right now. Ask the "
                    "administrator to set GEMINI_API_KEY or GROQ_API_KEY (Settings → AI providers)."
                    if error in ("ai_unavailable", None, "empty_response")
                    else "The model could not finish this answer. Try again, or make the request more specific.")
        reply = _local_reply(text, ctx, note)
        provider_name = "local"
    timings["total_ms"] = int((time.monotonic() - t_ctx) * 1000)
    reply, _ = secretscan.redact(reply)
    memory.save_turn(db, user, conv, text, reply, plan_ids)
    models.audit(db, user.org_id, user.id, "cloud.chat.turn", conversation_id=conv.id, provider=conv.provider,
                 account_id=b["account"].id, ai_provider=provider_name, plans=plan_ids,
                 timings=_public_timings(timings))
    return {"reply": reply, "plan_ids": plan_ids, "provider": provider_name, "error": error,
            "context": ctx, "fallback": bool(error), "timings": _public_timings(timings),
            "notice": ("Your message contained a secret; I removed it "
                       "before using or storing it." if found else "")}


def _public_timings(t: dict) -> dict:
    """Latency numbers only: never prompts, tool results, resource names or credentials."""
    p, tool = t.get("provider_ms") or [], t.get("tool_ms") or []
    return {"context_ms": t.get("context_ms"), "provider_ms": p, "ai_ms": sum(p), "tool_ms": tool,
            "tool_total_ms": sum(tool), "steps": t.get("steps"), "tool_calls": t.get("tool_calls"),
            "total_ms": t.get("total_ms")}
