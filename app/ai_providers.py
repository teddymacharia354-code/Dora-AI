"""AI provider layer (spec PART 15).

Dora's core does not depend on one vendor. Every configured provider is reachable through one interface, and a
failure (rate limit, outage, timeout, bad model) moves to the next configured provider. Fallback never changes the
cloud context, permissions or approvals: those are decided by the backend, not by the model.

Providers: Google Gemini (REST), Groq, OpenRouter and any OpenAI-compatible endpoint. When none is configured the
caller gets ``provider=None`` and must say so honestly.
"""
import json
import logging
from dataclasses import dataclass, field

import requests

from .config import settings

log = logging.getLogger("dora.ai")

GEMINI_MODELS = {"fast": "gemini-2.5-flash", "deep": "gemini-2.5-pro"}
DEFAULTS = {
    "gemini": {"url": "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
               "model": "gemini-2.5-flash"},
    "groq": {"url": "https://api.groq.com/openai/v1/chat/completions", "model": "llama-3.3-70b-versatile"},
    "openrouter": {"url": "https://openrouter.ai/api/v1/chat/completions", "model": "google/gemini-2.5-flash"},
    "openai": {"url": "", "model": "gpt-4o-mini"},
}

RETRYABLE = {429, 500, 502, 503, 504}


@dataclass
class AIResult:
    text: str = ""
    tool_calls: list = field(default_factory=list)   # [{"id","name","args"}]
    provider: str | None = None
    model: str = ""
    error: str | None = None
    attempts: list = field(default_factory=list)
    usage: dict = field(default_factory=dict)


def _key(provider: str) -> str:
    return {"gemini": settings.gemini_api_key, "groq": settings.groq_api_key,
            "openrouter": settings.openrouter_api_key, "openai": settings.openai_api_key}.get(provider, "")


def order() -> list[str]:
    names = [p.strip() for p in (settings.ai_provider_order or "").split(",") if p.strip()]
    known = [p for p in names if p in DEFAULTS]
    return known or ["gemini", "groq", "openrouter", "openai"]


def configured() -> list[str]:
    return [p for p in order() if _key(p)]


def status() -> dict:
    return {"available": bool(configured()), "configured": configured(), "order": order(),
            "providers": [{"id": p, "configured": bool(_key(p)), "model": DEFAULTS[p]["model"]} for p in order()]}


def _openai_tools(tools) -> list:
    return [{"type": "function", "function": {"name": t["name"], "description": t.get("description", ""),
                                              "parameters": t.get("parameters") or {"type": "object", "properties": {}}}}
            for t in (tools or [])]


def _gemini_tools(tools) -> list:
    decls = []
    for t in tools or []:
        d = {"name": t["name"], "description": t.get("description", "")}
        params = t.get("parameters") or {}
        if params.get("properties"):
            d["parameters"] = params
        decls.append(d)
    return [{"functionDeclarations": decls}] if decls else []


def _post(url: str, *, headers=None, params=None, payload=None, timeout=None):
    return requests.post(url, headers=headers, params=params, json=payload,
                         timeout=timeout or settings.ai_timeout_seconds)


def _call_gemini(system: str, messages: list, tools) -> AIResult:
    model = DEFAULTS["gemini"]["model"]
    body = {"systemInstruction": {"parts": [{"text": system}]} if system else None,
            "contents": [{"role": "model" if m["role"] == "assistant" else "user",
                          "parts": ([{"text": m.get("content") or ""}] if m.get("content")
                                    else []) + ([{"functionCall": {"name": c["name"], "args": c.get("args") or {}}}
                                                 for c in m.get("tool_calls") or []])
                          } for m in messages],
            "generationConfig": {"temperature": 0.3}}
    if tools:
        body["tools"] = _gemini_tools(tools)
    r = _post(DEFAULTS["gemini"]["url"].format(model=model), params={"key": _key("gemini")}, payload=body)
    if r.status_code != 200:
        return AIResult(error=f"http_{r.status_code}", provider="gemini", model=model,
                        attempts=[{"provider": "gemini", "status": r.status_code}])
    data = r.json()
    cands = data.get("candidates") or []
    parts = ((cands[0].get("content") or {}).get("parts") or []) if cands else []
    text, calls = "", []
    for p in parts:
        if p.get("text"):
            text += p["text"]
        if p.get("functionCall"):
            calls.append({"id": f"call_{len(calls)}", "name": p["functionCall"]["name"],
                          "args": p["functionCall"].get("args") or {}})
    blocked = (data.get("promptFeedback") or {}).get("blockReason")
    return AIResult(text=text, tool_calls=calls, provider="gemini", model=model,
                    error=("safety_blocked" if blocked and not parts else None),
                    usage=data.get("usageMetadata") or {})


def _call_openai_like(provider: str, system: str, messages: list, tools) -> AIResult:
    url = DEFAULTS[provider]["url"] or (settings.openai_base_url.rstrip("/") + "/chat/completions")
    msgs = ([{"role": "system", "content": system}] if system else [])
    for m in messages:
        if m["role"] == "tool":
            msgs.append({"role": "tool", "tool_call_id": m.get("tool_call_id", "call_0"),
                         "content": m.get("content") or ""})
        elif m["role"] == "assistant" and m.get("tool_calls"):
            msgs.append({"role": "assistant", "content": m.get("content") or None,
                         "tool_calls": [{"id": c["id"], "type": "function",
                                         "function": {"name": c["name"], "arguments": json.dumps(c.get("args") or {})}}
                                        for c in m["tool_calls"]]})
        else:
            msgs.append({"role": m["role"], "content": m.get("content") or ""})
    body = {"model": DEFAULTS[provider]["model"], "messages": msgs, "temperature": 0.3}
    if tools:
        body["tools"] = _openai_tools(tools)
        body["tool_choice"] = "auto"
    r = _post(url, headers={"Authorization": f"Bearer {_key(provider)}"}, payload=body)
    if r.status_code != 200:
        return AIResult(error=f"http_{r.status_code}", provider=provider, model=body["model"],
                        attempts=[{"provider": provider, "status": r.status_code}])
    data = r.json()
    msg = ((data.get("choices") or [{}])[0].get("message") or {})
    calls = []
    for c in msg.get("tool_calls") or []:
        fn = c.get("function") or {}
        try:
            args = json.loads(fn.get("arguments") or "{}")
        except ValueError:
            args = {}
        calls.append({"id": c.get("id") or f"call_{len(calls)}", "name": fn.get("name", ""), "args": args})
    return AIResult(text=msg.get("content") or "", tool_calls=calls, provider=provider, model=body["model"],
                    usage=data.get("usage") or {})


def complete(system: str, messages: list, tools=None) -> AIResult:
    """Try every configured provider in order. Returns the first success, or a final error result."""
    attempts = []
    for provider in configured():
        try:
            res = (_call_gemini(system, messages, tools) if provider == "gemini"
                   else _call_openai_like(provider, system, messages, tools))
        except requests.Timeout:
            attempts.append({"provider": provider, "error": "timeout"})
            continue
        except requests.RequestException as e:
            attempts.append({"provider": provider, "error": type(e).__name__})
            continue
        if res.error is None:
            res.attempts = attempts
            if attempts:
                log.info("ai.fallback served=%s after=%s", provider, attempts)
            return res
        attempts.append({"provider": provider, "error": res.error})
        log.warning("ai.provider_failed provider=%s error=%s", provider, res.error)
        if res.error not in ("http_429", "http_500", "http_502", "http_503", "http_504", "timeout"):
            # A bad key/model or a safety block will not be fixed by another provider's credentials only if the
            # failure was a safety block; other failures are tried on the next provider.
            if res.error == "safety_blocked":
                return res
    return AIResult(error="ai_unavailable", attempts=attempts)
