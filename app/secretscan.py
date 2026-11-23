"""Secret scanner for anything the user pastes/uploads and anything the AI wants to deploy.
Findings never contain the secret itself (only kind + line). Used to (a) warn at upload, (b) redact chat text
before it is stored or sent to the model, (c) BLOCK deployment if a secret is present in config or assets."""
import math
import re

_P = [
    ("AWS access key id", re.compile(r"\b(?:AKIA|ASIA|AGPA|AIDA|AROA)[0-9A-Z]{16}\b")),
    ("private key", re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP |ENCRYPTED )?PRIVATE KEY(?: BLOCK)?-----")),
    ("GitHub token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,})\b")),
    ("Slack token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b")),
    ("Google API key", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b")),
    ("Stripe key", re.compile(r"\b(?:sk|rk)_live_[0-9A-Za-z]{16,}\b")),
    ("Anthropic/OpenAI key", re.compile(r"\bsk-(?:ant-)?[A-Za-z0-9_\-]{32,}\b")),
    ("JSON web token", re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\b")),
    ("Azure storage key", re.compile(r"AccountKey=[A-Za-z0-9+/=]{40,}")),
    ("URL with embedded password", re.compile(r"\b[a-z][a-z0-9+.\-]{1,15}://[^/\s:@\"']{1,64}:(?!\$\{|\{\{|<|x{3,}|\*{3,})[^/\s:@\"']{3,}@[^\s\"']+")),
    ("cloud credential assignment", re.compile(
        r"(?i)\b(aws_secret_access_key|secret_access_key|client_secret|private_key_id|session_token)\b\s*[=:]\s*[\"']?"
        r"(?!var\.|local\.|\$\{|<|x{3,})([A-Za-z0-9/+=~._\-]{16,})")),
]
_GENERIC = re.compile(r"(?i)\b([a-z_\-]*(?:password|passwd|secret|token|api[_-]?key|apikey)[a-z_\-]*)\b\s*[=:]\s*[\"']([^\"'\s]{8,})[\"']")
_PLACEHOLDER = re.compile(r"(?i)(changeme|change-me|example|placeholder|your[_-]|<.*>|\$\{|\{\{|x{4,}|\*{4,}|dummy|sample|todo|replace)")


def _entropy(s: str) -> float:
    if not s:
        return 0.0
    return -sum(c / len(s) * math.log2(c / len(s)) for c in (s.count(ch) for ch in set(s)))


def _spans(text: str):
    for kind, rx in _P:
        for m in rx.finditer(text):
            yield kind, (m.start(), m.end()), m
    for m in _GENERIC.finditer(text):
        val = m.group(2)
        if _PLACEHOLDER.search(val) or _entropy(val) < 2.6:
            continue
        yield "hard-coded secret", (m.start(2), m.end(2)), m


def scan(text: str) -> list[dict]:
    """-> [{"kind", "line"}] (deduplicated). Never includes the matched value."""
    out, seen = [], set()
    for kind, (a, _), _m in _spans(text or ""):
        line = text.count("\n", 0, a) + 1
        if (kind, line) not in seen:
            seen.add((kind, line))
            out.append({"kind": kind, "line": line})
    return sorted(out, key=lambda f: f["line"])[:50]


def redact(text: str) -> tuple[str, list[dict]]:
    """Replace secrets with [REDACTED:kind]. Returns (clean_text, findings)."""
    findings = scan(text)
    if not findings:
        return text, []
    spans = sorted({(a, b, k) for k, (a, b), _ in _spans(text)})
    out, pos = [], 0
    for a, b, k in spans:
        if a < pos:
            continue
        out.append(text[pos:a]); out.append(f"[REDACTED:{k}]"); pos = b
    out.append(text[pos:])
    return "".join(out), findings


def describe(findings: list[dict]) -> str:
    kinds = sorted({f["kind"] for f in findings})
    lines = sorted({f["line"] for f in findings})[:8]
    return f"{', '.join(kinds)} (line {', '.join(map(str, lines))})"
