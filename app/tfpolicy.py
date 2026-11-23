"""Static policy for customer/agent-supplied Terraform. Pure stdlib, fail-closed.
Terraform config is CODE: it can run local commands, read host files, pull arbitrary modules/providers
and point at other backends. We parse a real token stream (not regex-on-text) and allow only a small safe subset."""
import re

MAX_FILES, MAX_BYTES = 20, 200_000
FILENAME_RE = re.compile(r"^[A-Za-z0-9_-][A-Za-z0-9_.-]{0,60}\.(tf|tfvars)$")
ALLOWED_TOP = {"resource", "data", "variable", "output", "locals", "terraform", "provider", "moved"}
# v3: file-reading functions are allowed ONLY on literal paths inside the per-plan sandbox folder assets/.
FILE_FUNCS = ("file", "filebase64", "filebase64sha256", "filebase64sha512", "filemd5", "filesha1", "filesha256",
              "filesha512", "templatefile")
FILE_CALL = re.compile(r"(?<![\w.])(" + "|".join(FILE_FUNCS) + r")\s*\(")
DENY_FUNCS = re.compile(r"(?<![\w.])(fileset|fileexists|abspath|pathexpand)\s*\(")  # never allowed
DENY_PATH = re.compile(r"\bpath\.(cwd|root)\b")
LITERAL_ARG = re.compile(r'\s*"((?:[^"\\]|\\.)*)"\s*[,)]')
ASSET_REL = re.compile(r"^assets/[A-Za-z0-9_][A-Za-z0-9_.\-]*(?:/[A-Za-z0-9_][A-Za-z0-9_.\-]*)*$")
OUT_REL = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.\-]*(?:/[A-Za-z0-9_][A-Za-z0-9_.\-]*)*$")
MAX_ASSETS = 60


def _pol(names, prefixes):
    src = set()
    for n in names:
        src |= {f"hashicorp/{n}", f"registry.terraform.io/hashicorp/{n}"}
    return {"names": set(names), "prefixes": tuple(prefixes), "sources": src}


POLICY = {  # a provider's own resources (any of them: no service allowlist) + random + archive (builds zips from assets/)
    "aws": _pol({"aws", "random", "archive"}, ("aws_", "random_", "archive_")),
    "azure": _pol({"azurerm", "random", "archive"}, ("azurerm_", "random_", "archive_")),
    "gcp": _pol({"google", "random", "archive"}, ("google_", "random_", "archive_")),
}
PROVIDER_ATTRS = {
    "aws": {"region", "default_tags", "alias", "allowed_account_ids"},
    "azurerm": {"features", "alias", "resource_provider_registrations", "skip_provider_registration"},
    "google": {"region", "zone", "alias"},
    "random": {"alias"},
    "archive": {"alias"},
}


# ---------------- lexer ----------------
def _lex(text: str):
    toks, i, n = [], 0, len(text)

    def read_str(i):
        j, buf = i + 1, []
        while j < n:
            c = text[j]
            if c == "\\":
                buf.append(text[j:j + 2]); j += 2; continue
            if c == '"':
                return j + 1, "".join(buf)
            if c in "$%" and text[j + 1:j + 2] == "{":
                depth, k, start = 1, j + 2, j
                while k < n and depth:
                    ch = text[k]
                    if ch == '"':
                        k, _ = read_str(k); continue
                    depth += (ch == "{") - (ch == "}")
                    k += 1
                if depth:
                    raise ValueError("unterminated interpolation")
                buf.append(text[start:k]); j = k; continue
            if c == "\n":
                raise ValueError("newline inside string")
            buf.append(c); j += 1
        raise ValueError("unterminated string")

    heredoc = re.compile(r"<<-?([A-Za-z_]\w*)[ \t]*\r?\n")
    while i < n:
        c = text[i]
        if c == "\n":
            toks.append(("nl",)); i += 1
        elif c in " \t\r":
            i += 1
        elif c == "#" or text.startswith("//", i):
            while i < n and text[i] != "\n":
                i += 1
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            if j < 0:
                raise ValueError("unterminated comment")
            i = j + 2
        elif c == '"':
            i, raw = read_str(i); toks.append(("str", raw))
        elif text.startswith("<<", i):
            m = heredoc.match(text, i)
            if not m:
                raise ValueError("malformed heredoc")
            end = re.compile(rf"^[ \t]*{re.escape(m.group(1))}[ \t]*\r?$", re.M).search(text, m.end())
            if not end:
                raise ValueError("unterminated heredoc")
            toks.append(("str", text[m.end():end.start()])); toks.append(("nl",)); i = end.end()
        elif c.isalpha() or c == "_":
            m = re.compile(r"[A-Za-z_][\w-]*").match(text, i)
            toks.append(("id", m.group())); i = m.end()
        elif c.isdigit():
            m = re.compile(r"[0-9][\w.]*").match(text, i)
            toks.append(("num", m.group())); i = m.end()
        else:
            toks.append(("op", c)); i += 1
    return toks


class Block:
    def __init__(self, name, labels, items):
        self.name, self.labels, self.items = name, labels, items


class Attr:
    def __init__(self, name, value):
        self.name, self.value = name, value


def _read_value(toks, i):
    depth, out = 0, []
    while i < len(toks):
        t = toks[i]
        if t[0] == "nl" and depth == 0:
            break
        if t == ("op", "}") and depth == 0:
            break
        if t[0] == "op":
            if t[1] in "([{":
                depth += 1
            elif t[1] in ")]}":
                depth -= 1
                if depth < 0:
                    raise ValueError("unbalanced brackets")
        out.append(t); i += 1
    if depth:
        raise ValueError("unbalanced brackets")
    return i, out


def _parse_body(toks, i, closing):
    items = []
    while True:
        while i < len(toks) and toks[i][0] == "nl":
            i += 1
        if i >= len(toks):
            if closing:
                raise ValueError("missing closing brace")
            return items, i
        t = toks[i]
        if t == ("op", "}"):
            if not closing:
                raise ValueError("unexpected '}'")
            return items, i + 1
        if t[0] != "id":
            raise ValueError(f"unexpected token {t[1] if len(t) > 1 else t[0]!r}")
        name, i = t[1], i + 1
        j, labels = i, []
        while j < len(toks) and toks[j][0] in ("id", "str"):
            labels.append(toks[j][1]); j += 1
        if j < len(toks) and toks[j] == ("op", "{"):
            body, i = _parse_body(toks, j + 1, True)
            items.append(Block(name, labels, body))
        elif not labels and i < len(toks) and toks[i] == ("op", "="):
            i, val = _read_value(toks, i + 1)
            items.append(Attr(name, val))
        else:
            raise ValueError(f"cannot parse statement starting at '{name}'")


def _walk(items):
    for it in items:
        if isinstance(it, Block):
            yield it
            yield from _walk(it.items)


# ---------------- v3 helpers: sandboxed assets, archive blocks, region binding ----------------
def _norm_rel(raw: str) -> str:
    raw = raw.strip()
    for pre in ("${path.module}/", "./"):
        if raw.startswith(pre):
            raw = raw[len(pre):]
    return raw


def _bad_path(rel: str) -> bool:
    return (not rel or rel.startswith(("/", "~")) or "\\" in rel or ".." in rel.split("/") or "//" in rel
            or "${" in rel or "%{" in rel or "\x00" in rel)


def _check_file_calls(name: str, text: str, assets):
    """Every file()/templatefile()/filebase64()... call must take a LITERAL path inside assets/ that was provided."""
    refs = []
    if DENY_FUNCS.search(text):
        raise ValueError(f"{name}: fileset/fileexists/abspath/pathexpand are not allowed")
    if DENY_PATH.search(text):
        raise ValueError(f"{name}: path.cwd and path.root are not allowed")
    for m in FILE_CALL.finditer(text):
        lit = LITERAL_ARG.match(text, m.end())
        if not lit:
            raise ValueError(f"{name}: {m.group(1)}() must take a literal path inside assets/ (no variables or expressions)")
        rel = _norm_rel(lit.group(1))
        if _bad_path(rel) or not ASSET_REL.match(rel):
            raise ValueError(f"{name}: {m.group(1)}('{lit.group(1)}') is outside the sandboxed assets/ folder")
        if assets is not None and rel not in assets:
            raise ValueError(f"{name}: asset '{rel}' was not provided with this request")
        refs.append((m.group(1), rel))
    return refs


def _lit(value):
    return value[0][1] if len(value) == 1 and value[0][0] == "str" else None


def _check_archive(block, assets):
    for it in block.items:
        if isinstance(it, Attr):
            v = _lit(it.value)
            if it.name in ("source_file", "source_dir"):
                rel = _norm_rel(v) if v is not None else None
                ok = rel is not None and not _bad_path(rel) and (rel == "assets" or ASSET_REL.match(rel))
                if not ok:
                    raise ValueError(f"archive {it.name} must be a literal path inside assets/")
                if assets is not None and it.name == "source_file" and rel not in assets:
                    raise ValueError(f"archive source_file '{rel}' was not provided with this request")
                if assets is not None and it.name == "source_dir" and rel != "assets" and not any(a.startswith(rel + "/") for a in assets):
                    raise ValueError(f"archive source_dir '{rel}' contains no provided assets")
            elif it.name == "output_path":
                rel = _norm_rel(v) if v is not None else None
                if rel is None or _bad_path(rel) or not OUT_REL.match(rel) or rel.startswith((".terraform", "assets/")):
                    raise ValueError("archive output_path must be a literal relative path (for example build/app.zip)")
        else:
            if it.name == "source":
                for sub in it.items:
                    if isinstance(sub, Attr) and sub.name == "filename":
                        v = _lit(sub.value)
                        if v is None or _bad_path(v):
                            raise ValueError("archive source filename must be a literal relative path")


def _same_region(v, region) -> bool:
    return v is not None and v.strip().lower() == region.lower()


def _norm_loc(v: str) -> str:
    return "".join(ch for ch in v.lower() if ch.isalnum())


def _is_var_region(value) -> bool:
    return [t[1] for t in value] == ["var", ".", "dora_region"]


def _check_region(it, provider: str, region: str):
    """One plan = one region. Region attributes must be literal-equal to the bound region or var.dora_region
    (Dora injects it). The only exception: an aliased aws provider in us-east-1 (CloudFront/ACM global certificates)."""
    if it.name == "provider":
        label = it.labels[0] if it.labels else ""
        alias = any(isinstance(x, Attr) and x.name == "alias" for x in it.items)
        for sub in it.items:
            if not isinstance(sub, Attr):
                continue
            if label == "aws" and sub.name == "region":
                v = _lit(sub.value)
                if not (_same_region(v, region) or _is_var_region(sub.value) or (alias and _same_region(v, "us-east-1"))):
                    raise ValueError(f"provider region must be the bound region '{region}' (this plan is bound to one region)")
            if label == "google" and sub.name in ("region", "zone"):
                v = _lit(sub.value)
                if not (_is_var_region(sub.value) or (v and (v == region or v.startswith(region + "-")))):
                    raise ValueError(f"provider {sub.name} must be inside the bound region '{region}'")
        return
    if it.name not in ("resource", "data") or not it.labels:
        return
    typ = it.labels[0]
    for sub in it.items:
        if not isinstance(sub, Attr):
            continue
        v = _lit(sub.value)
        if typ.startswith("aws_") and sub.name == "region":
            if not (_same_region(v, region) or _is_var_region(sub.value)):
                raise ValueError(f"{typ}: region must be the bound region '{region}'")
        elif typ.startswith("google_") and sub.name in ("region", "zone"):
            if not (_is_var_region(sub.value) or (v and (v == region or v.startswith(region + "-")))):
                raise ValueError(f"{typ}: {sub.name} must be inside the bound region '{region}'")
        elif typ.startswith("azurerm_") and sub.name == "location":
            if v is not None and _norm_loc(v) != _norm_loc(region):
                raise ValueError(f"{typ}: location must be the bound region '{region}'")


# ---------------- policy ----------------
def _check_tf(text: str, provider: str, assets=None, region=None):
    pol = POLICY[provider]
    items, _ = _parse_body(_lex(text), 0, False)
    for it in items:
        if not isinstance(it, Block):
            raise ValueError("top-level attributes are not allowed")
        if it.name not in ALLOWED_TOP:
            raise ValueError(f"'{it.name}' blocks are not allowed (modules, imports and others are disabled)")
        if region:
            _check_region(it, provider, region)
        if it.name in ("resource", "data"):
            if len(it.labels) != 2:
                raise ValueError(f"{it.name} needs a type and a name")
            if it.labels[0] == "archive_file":
                _check_archive(it, assets)
            if not it.labels[0].startswith(pol["prefixes"]):
                raise ValueError(f"{it.name} type '{it.labels[0]}' is not allowed for a {provider} account "
                                 f"(allowed prefixes: {', '.join(pol['prefixes'])})")
        elif it.name == "provider":
            if len(it.labels) != 1 or it.labels[0] not in pol["names"]:
                raise ValueError(f"provider must be one of {sorted(pol['names'])}")
            ok = PROVIDER_ATTRS[it.labels[0]]
            for sub in it.items:
                if sub.name not in ok:
                    raise ValueError(f"provider setting '{sub.name}' is not allowed (credentials are injected by Dora)")
        elif it.name == "terraform":
            for sub in it.items:
                if isinstance(sub, Attr):
                    if sub.name != "required_version":
                        raise ValueError(f"terraform setting '{sub.name}' is not allowed")
                elif sub.name != "required_providers":
                    raise ValueError(f"terraform block '{sub.name}' is not allowed (no backend/cloud)")
                else:
                    for e in sub.items:
                        if isinstance(e, Block) or e.name not in pol["names"]:
                            raise ValueError(f"required provider must be one of {sorted(pol['names'])}")
                        v = e.value
                        for k in range(len(v) - 2):
                            if v[k] == ("id", "source") and v[k + 1] == ("op", "=") and v[k + 2][0] == "str":
                                if v[k + 2][1] not in pol["sources"]:
                                    raise ValueError(f"provider source '{v[k + 2][1]}' is not allowed")
        for b in _walk(it.items):
            if b.name in ("provisioner", "connection"):
                raise ValueError("provisioners and connection blocks are not allowed")
            if b.name == "dynamic" and b.labels and b.labels[0] in ("provisioner", "connection"):
                raise ValueError("dynamic provisioners are not allowed")


def _check_tfvars(text: str):
    items, _ = _parse_body(_lex(text), 0, False)
    if any(isinstance(i, Block) for i in items):
        raise ValueError("blocks are not allowed in .tfvars")


def validate_assets(assets) -> dict:
    """assets: {"assets/x": bytes}. Names are sandbox-relative; contents are opaque (never executed by Dora)."""
    if assets is None:
        return {}
    if not isinstance(assets, dict) or len(assets) > MAX_ASSETS:
        raise ValueError(f"at most {MAX_ASSETS} asset files per request")
    for n, b in assets.items():
        if not isinstance(n, str) or _bad_path(n) or not ASSET_REL.match(n) or len(n) > 160:
            raise ValueError(f"invalid asset path {n!r} (must be assets/<name>, letters/digits/_-. only, no '..')")
        if not isinstance(b, (bytes, bytearray)):
            raise ValueError(f"{n}: asset content must be bytes")
    return assets


def validate_files(files, provider: str, assets=None, region=None) -> dict:
    """Return the files if they pass policy, else raise ValueError with a human-readable reason.
    assets: provided asset files {"assets/x": bytes} (file()/archive may only reference these); region: bound region."""
    if provider not in POLICY:
        raise ValueError(f"unknown provider {provider!r}")
    if not isinstance(files, dict) or not 1 <= len(files) <= MAX_FILES:
        raise ValueError(f"provide 1-{MAX_FILES} files as {{filename: content}}")
    if sum(len(str(c)) for c in files.values()) > MAX_BYTES:
        raise ValueError(f"files exceed {MAX_BYTES} bytes")
    if not any(str(n).endswith(".tf") for n in files):
        raise ValueError("at least one .tf file is required")
    assets = validate_assets(assets) if assets is not None else None
    names = set(assets) if assets is not None else None
    templates = set()
    for name, content in files.items():
        if not isinstance(name, str) or not FILENAME_RE.match(name):
            raise ValueError(f"invalid file name {name!r} (only *.tf and *.tfvars, letters/digits/_-.)")
        if not isinstance(content, str) or "\x00" in content:
            raise ValueError(f"{name}: content must be text")
        for fn, rel in _check_file_calls(name, content, names):
            if fn == "templatefile":
                templates.add(rel)
        try:
            if name.endswith(".tf"):
                _check_tf(content, provider, names, region)
            else:
                _check_tfvars(content)
        except ValueError as e:
            raise ValueError(f"{name}: {e}")
    # a template can itself call file functions: apply the same sandbox rule to the templates we were given
    for rel in templates:
        if assets and rel in assets:
            try:
                _check_file_calls(rel, bytes(assets[rel]).decode("utf-8"), names)
            except UnicodeDecodeError:
                raise ValueError(f"{rel}: templates must be UTF-8 text")
    return files


# ---------------- plan summary (no values are kept, only addresses and actions) ----------------
PUBLIC_LITERALS = {"0.0.0.0/0", "::/0", "allUsers", "allAuthenticatedUsers", "public-read", "public-read-write"}


def _hits(obj, path=""):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from _hits(v, f"{path}.{k}" if path else k)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _hits(v, f"{path}[{i}]")
    elif isinstance(obj, str) and obj in PUBLIC_LITERALS:
        yield path, obj


def summarize_plan(pj: dict):
    """From `terraform show -json <plan>` -> (changes, counts, risks)."""
    changes, risks = [], []
    counts = {"create": 0, "update": 0, "delete": 0, "replace": 0}
    iam = False
    for rc in pj.get("resource_changes") or []:
        ch = rc.get("change") or {}
        acts = ch.get("actions") or []
        if "create" in acts and "delete" in acts:
            k = "replace"
        elif "create" in acts:
            k = "create"
        elif "delete" in acts:
            k = "delete"
        elif "update" in acts:
            k = "update"
        else:
            continue  # no-op / read
        counts[k] += 1
        addr, typ = rc.get("address", "?"), rc.get("type", "")
        changes.append({"address": addr, "type": typ, "actions": acts})
        if k != "delete":
            for path, val in list(_hits(ch.get("after") or {}))[:3]:
                risks.append(f"{addr}: '{val}' at {path} (publicly open / public access).")
        if not iam and any(s in typ for s in ("iam", "role_assignment", "_policy")):
            iam = True
            risks.append("Plan changes identity/permission resources. Review them carefully.")
    if counts["delete"] or counts["replace"]:
        risks.append(f"Plan DESTROYS {counts['delete']} and REPLACES {counts['replace']} resource(s); data may be lost.")
    return changes[:300], counts, risks
