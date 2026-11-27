"""Chat latency benchmark (run: python benchmarks/bench_chat.py).

Measures Dora's REAL server-side chat pipeline: context building, the provider loop, tool execution, database
writes and the HTTP layer. The model itself is replaced by a deterministic fake with a configurable delay, because
this environment has no provider API keys - so these are simulated model latencies, not vendor latencies. The tool
and server timings are real.

Every scenario is repeated and reported as p50/p95. Results are informational; this script is not part of CI.
"""
import json
import os
import statistics
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

TMP = tempfile.mkdtemp()
os.environ["DATABASE_URL"] = f"sqlite:///{TMP}/bench.db"
os.environ["JWT_SECRET"] = "x" * 48
os.environ["FERNET_KEY"] = "MDEyMzQ1Njc4OTAxMjM0NTY3ODkwMTIzNDU2Nzg5MDE="
os.environ.pop("S3_BUCKET", None)

from fastapi.testclient import TestClient  # noqa: E402

from app import ai_providers, cloud_chat, models  # noqa: E402
from app.db import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.security import encrypt_json  # noqa: E402

REPEATS = int(os.getenv("BENCH_REPEATS", "5"))
PASSWORD = "correct-horse-battery"


def percentile(values, p):
    values = sorted(values)
    if not values:
        return None
    return values[min(len(values) - 1, max(0, int(round(p * len(values) + 0.5)) - 1))]


def summarize(name, samples):
    if not samples:
        print(f"{name:38s} n/a")
        return
    print(f"{name:38s} n={len(samples):3d}  p50={percentile(samples, .5):7.1f} ms  "
          f"p95={percentile(samples, .95):7.1f} ms  min={min(samples):7.1f}")


def seed(client):
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    r = client.post("/api/auth/register", json={"email": "bench@example.com", "password": PASSWORD,
                                                "password_confirm": PASSWORD})
    token = r.json()["token"]
    client.post("/api/orgs", headers={"Authorization": f"Bearer {token}"},
                json={"name": "Bench Co", "accept_terms": True})
    with SessionLocal() as s:
        u = s.query(models.User).filter_by(email="bench@example.com").one()
        u.email_verified = True
        acct = models.CloudAccount(org_id=u.org_id, provider="aws", name="Bench AWS", region="us-east-1",
                                   provider_account_id="111111111111", creds_enc=encrypt_json({"a": "b"}),
                                   owner_user_id=None, shared=True, connection_state="connected",
                                   permissions=["ReadOnlyAccess"])
        s.add(acct)
        s.flush()
        conv = models.Conversation(org_id=u.org_id, user_id=u.id, provider="aws", account_id=acct.id,
                                   region="us-east-1", title="Bench chat")
        s.add(conv)
        s.commit()
        return u.id, u.org_id, conv.id


def fake_provider(delay_ms: float, text="Here is what I found.", tool=None, calls=None):
    def complete(system, messages, tools=None, deadline=None):
        t0 = time.monotonic()
        if calls is not None:
            calls.append(1)
        time.sleep(delay_ms / 1000.0)
        if tool is not None and not any(m.get("role") == "tool" for m in messages):
            return ai_providers.AIResult(text="", provider="fake", model="fake",
                                         tool_calls=[{"id": "c1", "name": tool[0], "args": tool[1]}],
                                         latency_ms=int((time.monotonic() - t0) * 1000))
        return ai_providers.AIResult(text=text, provider="fake", model="fake",
                                     latency_ms=int((time.monotonic() - t0) * 1000))
    return complete


def run(client, uid, org_id, conv_id, text):
    with SessionLocal() as s:
        u = s.get(models.User, uid)
        u.org_id = org_id
        conv = s.get(models.Conversation, conv_id)
        t0 = time.monotonic()
        out = cloud_chat.send(s, u, conv, text)
        return (time.monotonic() - t0) * 1000, out


def main():
    rows = []
    real_complete = ai_providers.complete
    # No lifespan: this benchmark builds its own schema and never wants the app's migration gate.
    client = TestClient(app, base_url="https://testserver")
    if True:
        uid, org_id, conv_id = seed(client)

        scenarios = [
            ("1. greeting (no model configured)", 0, None, "hi"),
            ("2. cloud question (150ms model)", 150, None, "what buckets do I have?"),
            ("3. read-only inspection (350ms + tool)", 350, ("get_context", {}), "inspect my account"),
            ("4. simple infra proposal (700ms + tool)", 700, ("get_context", {}), "create one bucket"),
        ]
        for label, delay, tool, text in scenarios:
            cloud_chat.ai_providers.complete = (fake_provider(delay, tool=tool) if delay
                                               else (lambda *a, **k: ai_providers.AIResult()))
            samples = []
            for _ in range(REPEATS):
                ms, out = run(client, uid, org_id, conv_id, text)
                samples.append(ms)
                rows.append({"scenario": label, "ms": round(ms, 1), "timings": out.get("timings")})
            summarize(label, samples)

        # 5. substantial history: 200 prior messages, still bounded context
        with SessionLocal() as s:
            conv = s.get(models.Conversation, conv_id)
            for i in range(200):
                s.add(models.Message(conversation_id=conv.id, role="user" if i % 2 else "assistant",
                                     content=f"message {i} about buckets and regions"))
            s.commit()
        cloud_chat.ai_providers.complete = fake_provider(150)
        samples = []
        for _ in range(REPEATS):
            ms, out = run(client, uid, org_id, conv_id, "and what did we decide?")
            samples.append(ms)
            rows.append({"scenario": "5. 200-message history (150ms)", "ms": round(ms, 1),
                         "timings": out.get("timings")})
        summarize("5. 200-message history (150ms)", samples)

        # 6. provider fallback through the real chain: primary answers empty, the next provider serves
        from app.config import settings
        settings.gemini_api_key, settings.groq_api_key = "bench", "bench"
        settings.openrouter_api_key, settings.openai_api_key = "", ""
        settings.ai_provider_order = "gemini,groq"
        cloud_chat.ai_providers.complete = real_complete

        def slow_empty(*a, **k):
            time.sleep(0.06)
            return ai_providers.AIResult(error="empty_response", provider="gemini")

        def slow_ok(provider, system, messages, tools=None, timeout=None):
            time.sleep(0.12)
            return ai_providers.AIResult(text="served by the fallback provider", provider=provider)

        cloud_chat.ai_providers._call_gemini = slow_empty
        cloud_chat.ai_providers._call_openai_like = slow_ok
        samples = []
        for _ in range(REPEATS):
            ms, out = run(client, uid, org_id, conv_id, "hello again")
            assert out["provider"] == "groq", out
            samples.append(ms)
            rows.append({"scenario": "6. provider fallback (60ms + 120ms)", "ms": round(ms, 1),
                         "timings": out.get("timings")})
        summarize("6. provider fallback (60+120ms)", samples)

        # 7. malformed tool arguments: the tool is refused, the loop still answers
        def bad_args(system, messages, tools=None, deadline=None):
            if not any(m.get("role") == "tool" for m in messages):
                return ai_providers.AIResult(provider="fake", tool_calls=[
                    {"id": "c1", "name": "deploy", "args": {}, "args_error": "invalid_json"}])
            return ai_providers.AIResult(text="I could not build that, please rephrase.", provider="fake")

        cloud_chat.ai_providers.complete = bad_args
        samples = []
        for _ in range(REPEATS):
            ms, out = run(client, uid, org_id, conv_id, "deploy something")
            assert "deploy" not in (out.get("timings") or {}).get("tool_ms", [])
            samples.append(ms)
            rows.append({"scenario": "7. malformed tool args", "ms": round(ms, 1), "timings": out.get("timings")})
        summarize("7. malformed tool args", samples)

        # 8. pure HTTP overhead: health endpoint
        samples = []
        for _ in range(10):
            t0 = time.monotonic()
            client.get("/health")
            samples.append((time.monotonic() - t0) * 1000)
        summarize("8. HTTP /health overhead", samples)

    Path(TMP, "results.json").write_text(json.dumps(rows, indent=2))
    print(f"\nRaw samples: {Path(TMP, 'results.json')}")
    print("Simulated model latency; server, tool and database timings are real.")


if __name__ == "__main__":
    main()
