"""AI provider layer (spec PART 15).

Dora's core does not depend on one vendor. Every configured provider is reachable through one interface, and a
failure (rate limit, outage, timeout, bad model, malformed or empty answer) moves to the next configured provider.
Fallback never changes the cloud context, permissions or approvals: those are decided by the backend, not by the
model.

Time budget: each attempt gets ``ai_attempt_timeout`` seconds, and the whole chain is bounded by
``ai_timeout_seconds``. A hung provider therefore cannot hold the user for the full turn budget while another
configured provider is healthy. There are no automatic retries inside one provider: the next provider is the
retry, which keeps cost and latency predictable.

Providers: Google Gemini (REST), Groq, OpenRouter and any OpenAI-compatible endpoint. When none is configured the
caller gets ``provider=None`` and must say so honestly.
"""
import json
import logging
import time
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

# Errors that mean "try the next provider". A safety block is final: another provider would only repeat it.
FALLBACK_ERRORS = {"http_429", "http_500", "http_502", "http_503", "http_504", "timeout", "network_error",
                   "malformed_response", "empty_response", "http_401", "http_403", "http_400", "http_404"}


@dataclass
class AIResult:
    text: str = ""
    tool_calls: list = field(default_factory=list)   # [{"id","name","args","args_error"?}]
    provider: str | None = None
    model: str = ""
    error: str | None = None
    attempts: list = field(default_factory=list)
    usage: dict = field(default_factory=dict)
    latency_ms: int | None = None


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


def _json(resp) -> dict | None:
    """Callers must never raise on a non-JSON body (a proxy error page is not an answer)."""
    try:
        data = resp.json()
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _call_gemini(system: str, messages: list, tools, timeout=None) -> AIResult:
    model = DEFAULTS["gemini"]["model"]
    body = {"systemInstruction": {"parts": [{"text": system}]} if system else None,
            "contents": [{"role": "model" if m["role"] == "assistant" else "user",
                          "parts": ([{"text": m.get("content") or ""}] if m.get("content")
                                    else []) + ([{"functionCall": {"name": c["name"], "args": c.get("args") or {}}}
                                                 for c in m.get("tool_calls") or [] if c.get("name")])
                          } for m in messages],
            "generationConfig": {"temperature": 0.3}}
    if tools:
        body["tools"] = _gemini_tools(tools)
    r = _post(DEFAULTS["gemini"]["url"].format(model=model), params={"key": _key("gemini")}, payload=body,
              timeout=timeout)
    if r.status_code != 200:
        return AIResult(error=f"http_{r.status_code}", provider="gemini", model=model,
                        attempts=[{"provider": "gemini", "status": r.status_code}])
    data = _json(r)
    if data is None:
        return AIResult(error="malformed_response", provider="gemini", model=model)
    cands = data.get("candidates") or []
    if not isinstance(cands, list):
        return AIResult(error="malformed_response", provider="gemini", model=model)
    parts = ((cands[0].get("content") or {}).get("parts") or []) if cands else []
    if not isinstance(parts, list):
        return AIResult(error="malformed_response", provider="gemini", model=model)
    text, calls = "", []
    for p in parts:
        if not isinstance(p, dict):
            continue
        if isinstance(p.get("text"), str):
            text += p["text"]
        fc = p.get("functionCall")
        if isinstance(fc, dict) and isinstance(fc.get("name"), str) and fc["name"]:
            args = fc.get("args")
            calls.append({"id": f"call_{len(calls)}", "name": fc["name"],
                          "args": args if isinstance(args, dict) else {}})
    blocked = (data.get("promptFeedback") or {}).get("blockReason")
    error = "safety_blocked" if blocked and not parts else None
    if not error and not text.strip() and not calls:
        error = "empty_response"
    usage = data.get("usageMetadata")
    return AIResult(text=text, tool_calls=calls, provider="gemini", model=model, error=error,
                    usage=usage if isinstance(usage, dict) else {})


def _openai_args(raw) -> tuple[dict, str | None]:
    """Tool arguments arrive as a JSON string. Invalid or non-object JSON is reported, never silently replaced
    with {} and executed."""
    if isinstance(raw, dict):
        return raw, None
    if raw in (None, ""):
        return {}, None
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return {}, "invalid_json"
    if not isinstance(parsed, dict):
        return {}, "not_an_object"
    return parsed, None


def _call_openai_like(provider: str, system: str, messages: list, tools, timeout=None) -> AIResult:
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
                                        for c in m["tool_calls"] if c.get("name")]})
        else:
            msgs.append({"role": m["role"], "content": m.get("content") or ""})
    body = {"model": DEFAULTS[provider]["model"], "messages": msgs, "temperature": 0.3}
    if tools:
        body["tools"] = _openai_tools(tools)
        body["tool_choice"] = "auto"
    r = _post(url, headers={"Authorization": f"Bearer {_key(provider)}"}, payload=body, timeout=timeout)
    if r.status_code != 200:
        return AIResult(error=f"http_{r.status_code}", provider=provider, model=body["model"],
                        attempts=[{"provider": provider, "status": r.status_code}])
    data = _json(r)
    if data is None:
        return AIResult(error="malformed_response", provider=provider, model=body["model"])
    choices = data.get("choices")
    if not isinstance(choices, list):
        return AIResult(error="malformed_response", provider=provider, model=body["model"])
    msg = (choices[0].get("message") or {}) if choices and isinstance(choices[0], dict) else {}
    if not isinstance(msg, dict):
        return AIResult(error="malformed_response", provider=provider, model=body["model"])
    calls = []
    raw_calls = msg.get("tool_calls")
    for c in raw_calls if isinstance(raw_calls, list) else []:
        if not isinstance(c, dict):
            continue
        fn = c.get("function") or {}
        if not isinstance(fn, dict) or not isinstance(fn.get("name"), str) or not fn["name"]:
            continue
        args, args_error = _openai_args(fn.get("arguments"))
        call = {"id": c.get("id") or f"call_{len(calls)}", "name": fn["name"], "args": args}
        if args_error:
            call["args_error"] = args_error
        calls.append(call)
    text = msg.get("content") if isinstance(msg.get("content"), str) else ""
    error = None if text.strip() or calls else "empty_response"
    usage = data.get("usage")
    return AIResult(text=text or "", tool_calls=calls, provider=provider, model=body["model"], error=error,
                    usage=usage if isinstance(usage, dict) else {})


def complete(system: str, messages: list, tools=None, deadline: float | None = None) -> AIResult:
    """Try every configured provider in order. Returns the first usable answer, or a final error result.

    ``deadline`` is an optional ``time.monotonic()`` value for the whole chain (used by the chat loop to bound a
    multi-step turn). Each attempt is additionally capped by ``ai_attempt_timeout``.
    """
    attempts: list[dict] = []
    chain_start = time.monotonic()
    chain_deadline = deadline if deadline is not None else chain_start + max(1.0, settings.ai_timeout_seconds)
    for provider in configured():
        remaining = chain_deadline - time.monotonic()
        if remaining <= 0.5:
            attempts.append({"provider": provider, "error": "deadline_exceeded"})
            break
        timeout = max(1.0, min(settings.ai_attempt_timeout, remaining))
        t0 = time.monotonic()
        try:
            res = (_call_gemini(system, messages, tools, timeout=timeout) if provider == "gemini"
                   else _call_openai_like(provider, system, messages, tools, timeout=timeout))
        except requests.Timeout:
            attempts.append({"provider": provider, "error": "timeout",
                             "ms": _ms(t0)})
            log.warning("ai.provider_timeout provider=%s limit=%.1fs", provider, timeout)
            continue
        except requests.RequestException as e:
            attempts.append({"provider": provider, "error": "network_error", "detail": type(e).__name__,
                             "ms": _ms(t0)})
            log.warning("ai.provider_network_error provider=%s error=%s", provider, type(e).__name__)
            continue
        except ValueError:  # e.g. a provider SDK/JSON edge case; never crash the turn
            attempts.append({"provider": provider, "error": "malformed_response", "ms": _ms(t0)})
            continue
        res.latency_ms = _ms(t0)
        if res.error is None:
            res.attempts = attempts
            if attempts:
                log.info("ai.fallback served=%s after=%s ms=%s", provider, attempts, res.latency_ms)
            return res
        attempts.append({"provider": provider, "error": res.error, "ms": res.latency_ms})
        log.warning("ai.provider_failed provider=%s error=%s ms=%s", provider, res.error, res.latency_ms)
        if res.error not in FALLBACK_ERRORS:
            return res
    return AIResult(error="ai_unavailable", attempts=attempts, latency_ms=_ms(chain_start))


def _ms(t0: float) -> int:
    return int((time.monotonic() - t0) * 1000)
