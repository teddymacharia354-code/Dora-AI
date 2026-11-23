import hashlib
import hmac
import time
from app.chanutil import (hash_code, new_code, parse_command, split_text, verify_slack, verify_telegram,
                          verify_whatsapp)


def test_slack_signature():
    body, ts, sec = b'{"a":1}', str(int(time.time())), "s3cret"
    sig = "v0=" + hmac.new(sec.encode(), f"v0:{ts}:".encode() + body, hashlib.sha256).hexdigest()
    assert verify_slack(sec, ts, body, sig)
    assert not verify_slack(sec, ts, body + b" ", sig)                       # tampered body
    assert not verify_slack("other", ts, body, sig)                           # wrong secret
    old = str(int(time.time()) - 1000)
    oldsig = "v0=" + hmac.new(sec.encode(), f"v0:{old}:".encode() + body, hashlib.sha256).hexdigest()
    assert not verify_slack(sec, old, body, oldsig)                           # replay
    assert not verify_slack(sec, "x", body, sig) and not verify_slack(sec, ts, body, None)


def test_whatsapp_and_telegram():
    body = b"{}"
    sig = "sha256=" + hmac.new(b"k", body, hashlib.sha256).hexdigest()
    assert verify_whatsapp("k", body, sig) and not verify_whatsapp("k", body, "sha256=00") and not verify_whatsapp("k", body, None)
    assert verify_telegram("abc", "abc") and not verify_telegram("abc", "abd") and not verify_telegram("abc", None)


def test_codes():
    c = new_code()
    assert len(c) == 10 and hash_code(c) == hash_code(c.lower()) == hash_code(c[:5] + "-" + c[5:])
    assert new_code() != new_code()


def test_split_text():
    assert split_text("a\nb", 100) == ["a\nb"]
    parts = split_text("x" * 250 + "\n" + "y" * 10, 100)
    assert all(len(p) <= 100 for p in parts) and "".join(parts).replace("\n", "") == "x" * 250 + "y" * 10


def test_parse_command():
    assert parse_command("/approve 12 abcd1234") == ("approve", ["12", "abcd1234"])
    assert parse_command("approve 12 abcd1234") == ("approve", ["12", "abcd1234"])
    assert parse_command("/start@dora_bot ABC") == ("start", ["ABC"])
    assert parse_command("help")[0] == "help" and parse_command("PLANS")[0] == "plans"
    assert parse_command("plans for next week's launch")[0] is None           # normal sentence goes to the AI
    assert parse_command("approve")[0] is None and parse_command("create a bucket")[0] is None
    assert parse_command("")[0] is None
