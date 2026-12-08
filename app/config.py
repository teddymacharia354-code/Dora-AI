import logging
import os
import re
from urllib.parse import urlsplit
from cryptography.fernet import Fernet
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError


# Current, stable, general-use Gemini text models supported by Firebase AI Logic (Gemini Developer API), from
# https://firebase.google.com/docs/ai-logic/models. Preview, image/audio/Live and auto-routed or soon-to-shut-down
# models are deliberately excluded. The demo runs on the no-cost Spark plan, so models that require the Blaze
# (billing) plan are not allowed either: gemini-4-neon, gemini-4-carbon and gemini-4-argon can't be selected through
# env vars or Remote Config.
SUPPORTED_CLOUD_MODELS = (
    "gemini-3.5-flash-lite", "gemini-3.8-flash", "gemini-4-hydrogen",
)
BILLING_REQUIRED_MODELS = ("gemini-4-neon", "gemini-4-carbon", "gemini-4-argon")
DEFAULT_CLOUD_MODEL = "gemini-3.5-flash-lite"
DEFAULT_CLOUD_MODEL_DEEP = "gemini-3.8-flash"


def _model(env: str, default: str) -> str:
    v = (os.getenv(env) or "").strip()
    if not v:
        return default
    if v not in SUPPORTED_CLOUD_MODELS:
        log.warning("%s is not a supported Firebase AI Logic model; using %s", env, default)
        return default
    return v


def _enforcement(v: str) -> str:
    v = (v or "").strip().lower()
    return v if v in ("enforced", "unenforced") else "unknown"


log = logging.getLogger("dora.config")


_LOCAL_HOSTS = ("localhost", "127.0.0.1")
_HOST_RE = re.compile(r"^(?=.{1,253}$)[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*$")


def _secure_origin(o: str) -> bool:
    """True only for an exact browser origin: https://host[:port], or http://localhost|127.0.0.1[:port].

    Parsed with urlsplit, so look-alikes such as http://localhost.attacker.com, credentials (https://user@host),
    paths, query strings, fragments, wildcards and malformed values are all rejected.
    """
    if not isinstance(o, str) or not o or o != o.strip() or any(c in o for c in "*\\ \t\r\n"):
        return False
    try:
        u = urlsplit(o)
        port = u.port  # raises ValueError for a non-numeric or out-of-range port
    except ValueError:
        return False
    if u.scheme not in ("https", "http") or u.username is not None or u.password is not None \
            or u.path or u.query or u.fragment:
        return False
    host = u.hostname or ""
    # Exactly scheme://host[:port], lower-case as browsers send it in the Origin header (CORS compares strings).
    if not _HOST_RE.match(host) or port == 0 or o != f"{u.scheme}://{host}" + (f":{port}" if port is not None else ""):
        return False
    return u.scheme == "https" or host in _LOCAL_HOSTS


class Settings:
    production = os.getenv("DORA_PRODUCTION", "").lower() == "true"
    infra_execution_paused = os.getenv("DORA_INFRA_EXECUTION_PAUSED", "").lower() == "true"
    existing_database_role = os.getenv("DORA_EXISTING_DATABASE_ROLE", "")
    database_url = os.getenv("DATABASE_URL", "sqlite:///./dora.db")
    jwt_secret = os.getenv("JWT_SECRET", "")
    fernet_key = os.getenv("FERNET_KEY", "")
    token_ttl = int(os.getenv("TOKEN_TTL_SECONDS", "28800"))
    plan_ttl_hours = int(os.getenv("PLAN_TTL_HOURS", "24"))
    allow_terminate_unmanaged = os.getenv("ALLOW_TERMINATE_UNMANAGED", "false").lower() == "true"

    public_url = os.getenv("PUBLIC_URL", "http://localhost:8000").rstrip("/")
    # Where the browser app lives. Defaults to PUBLIC_URL (the backend serves the app itself). When the frontend is
    # served by Firebase Hosting set FRONTEND_URL=https://dora-ai-6ccc9.web.app so Google sign-in returns there.
    frontend_url = (os.getenv("FRONTEND_URL") or "").strip().rstrip("/") or public_url
    # Extra browser origins allowed to call the API (comma separated, exact origins, no wildcards). FRONTEND_URL is
    # always allowed when it differs from PUBLIC_URL. Bearer tokens are used, not cookies, so credentials are off.
    cors_allowed_origins = tuple(o.strip().rstrip("/") for o in os.getenv("CORS_ALLOWED_ORIGINS", "").split(",")
                                 if o.strip())
    telegram_bot_token = os.getenv("TELEGRAM_BOT_TOKEN", "")
    telegram_webhook_secret = os.getenv("TELEGRAM_WEBHOOK_SECRET", "")
    telegram_bot_username = os.getenv("TELEGRAM_BOT_USERNAME", "")
    slack_bot_token = os.getenv("SLACK_BOT_TOKEN", "")
    slack_signing_secret = os.getenv("SLACK_SIGNING_SECRET", "")
    whatsapp_token = os.getenv("WHATSAPP_TOKEN", "")
    whatsapp_phone_number_id = os.getenv("WHATSAPP_PHONE_NUMBER_ID", "")
    whatsapp_app_secret = os.getenv("WHATSAPP_APP_SECRET", "")
    whatsapp_verify_token = os.getenv("WHATSAPP_VERIFY_TOKEN", "")

    # ---- v3: object storage (S3 + KMS). S3_ENDPOINT_URL overrides the endpoint (any S3-compatible service). ----
    s3_bucket = os.getenv("S3_BUCKET", "")
    s3_region = os.getenv("S3_REGION", "us-east-1")
    s3_kms_key_id = os.getenv("S3_KMS_KEY_ID", "")
    s3_endpoint_url = os.getenv("S3_ENDPOINT_URL", "")
    s3_sse = os.getenv("S3_SSE", "")  # "" = auto (kms if S3_KMS_KEY_ID else s3), or kms | s3 | none (S3-compatible endpoints without SSE)
    s3_access_key_id = os.getenv("S3_ACCESS_KEY_ID", "")
    s3_secret_access_key = os.getenv("S3_SECRET_ACCESS_KEY", "")
    max_upload_bytes = int(os.getenv("MAX_UPLOAD_BYTES", str(5 * 1024 * 1024)))
    # ---- v3: agent ----
    recent_messages = int(os.getenv("MEMORY_RECENT_MESSAGES", "10"))  # kept in FULL detail per chat
    summary_batch = int(os.getenv("MEMORY_SUMMARY_BATCH", "4"))        # fold older messages in batches of this size
    # ---- v3: social login (buttons appear only when configured) ----
    google_client_id = os.getenv("GOOGLE_CLIENT_ID", "")
    google_client_secret = os.getenv("GOOGLE_CLIENT_SECRET", "")
    github_client_id = os.getenv("GITHUB_CLIENT_ID", "")
    github_client_secret = os.getenv("GITHUB_CLIENT_SECRET", "")

    # ---- Firebase AI Logic (hybrid on-device + cloud). Web config values are public identifiers, not secrets. ----
    firebase_api_key = (os.getenv("FIREBASE_API_KEY") or "AIzaSyCr_n5nSwD2w7iiKRhCZ_2hEyhPhVlwXds")
    firebase_auth_domain = (os.getenv("FIREBASE_AUTH_DOMAIN") or "dora-ai-6ccc9.firebaseapp.com")
    firebase_project_id = (os.getenv("FIREBASE_PROJECT_ID") or "dora-ai-6ccc9")
    firebase_storage_bucket = (os.getenv("FIREBASE_STORAGE_BUCKET") or "dora-ai-6ccc9.firebasestorage.app")
    firebase_messaging_sender_id = (os.getenv("FIREBASE_MESSAGING_SENDER_ID") or "522506758567")
    firebase_app_id = (os.getenv("FIREBASE_APP_ID") or "1:522506758567:web:88c62ea4a4b255ed7a6e82")
    firebase_measurement_id = (os.getenv("FIREBASE_MEASUREMENT_ID") or "G-D6E325PBNZ")
    # App Check (required by Firebase AI Logic). Production: reCAPTCHA Enterprise site key.
    # Local development: a debug token registered in the Firebase console. NEVER set the debug token on a public host.
    appcheck_recaptcha_enterprise_key = os.getenv("APPCHECK_RECAPTCHA_ENTERPRISE_KEY", "")
    appcheck_recaptcha_v3_key = os.getenv("APPCHECK_RECAPTCHA_V3_KEY", "")
    # All of Dora's AI inference runs through Firebase AI Logic in the browser (cloud Gemini or on-device Gemini Nano).
    # Fast model for ordinary conversation; a more capable one only for build/deploy turns. Remote Config overrides both.
    # Only IDs listed as current, stable, general-use text models at https://firebase.google.com/docs/ai-logic/models
    # (checked 24 Nov 2026) are accepted; anything else falls back to the default with a warning at startup.
    cloud_model = _model("FIREBASE_CLOUD_MODEL", DEFAULT_CLOUD_MODEL)
    cloud_model_deep = _model("FIREBASE_CLOUD_MODEL_DEEP", DEFAULT_CLOUD_MODEL_DEEP)
    # Whether App Check enforcement is switched on for the Firebase AI Logic API in the Firebase console. The server
    # cannot read that console setting, so it is declared here and shown on the diagnostics page:
    #   enforced   - enforcement on; a missing provider is a configuration error
    #   unenforced - enforcement intentionally off (development / judging); not an error
    #   unknown    - not declared (default)
    appcheck_enforcement = _enforcement(os.getenv("APPCHECK_ENFORCEMENT", ""))
    snapshot_minutes = int(os.getenv("SNAPSHOT_MINUTES") or "5")

    # ---- Email delivery (verification and organization invitations). Optional: without SMTP the server records
    # the request and reports email_configured=false instead of pretending a message was sent. ----
    smtp_host = os.getenv("SMTP_HOST", "")
    smtp_port = int(os.getenv("SMTP_PORT", "587") or 587)
    smtp_user = os.getenv("SMTP_USER", "")
    smtp_password = os.getenv("SMTP_PASSWORD", "")
    smtp_from = os.getenv("SMTP_FROM", "Dora <no-reply@dora.ai>")
    smtp_tls = os.getenv("SMTP_TLS", "starttls").lower()  # starttls | ssl | none
    # Development only: return verification/invitation links in the API response so a local build can be tested
    # without a mail server. NEVER enable this on a public deployment.
    dev_email_links = os.getenv("DORA_DEV_EMAIL_LINKS", "false").lower() == "true"

    # ---- Cloud connection setup (spec PART 4-6): Dora's own identity towards customer clouds. ----
    dora_aws_account_id = os.getenv("DORA_AWS_ACCOUNT_ID", "")
    dora_aws_principal_arn = os.getenv("DORA_AWS_PRINCIPAL_ARN", "")
    dora_aws_access_key_id = os.getenv("DORA_AWS_ACCESS_KEY_ID", "")   # verification probe only
    dora_aws_secret_access_key = os.getenv("DORA_AWS_SECRET_ACCESS_KEY", "")
    dora_oidc_issuer = os.getenv("DORA_OIDC_ISSUER", "")
    dora_oidc_audience = os.getenv("DORA_OIDC_AUDIENCE", "dora-cloud")
    dora_gcp_service_account = os.getenv("DORA_GCP_SERVICE_ACCOUNT", "")
    dora_azure_tenant_id = os.getenv("DORA_AZURE_TENANT_ID", "")
    dora_azure_client_id = os.getenv("DORA_AZURE_CLIENT_ID", "")

    # ---- AI providers (spec PART 15). Any configured provider can serve; the order is the fallback order. ----
    gemini_api_key = os.getenv("GEMINI_API_KEY", "")
    groq_api_key = os.getenv("GROQ_API_KEY", "")
    openrouter_api_key = os.getenv("OPENROUTER_API_KEY", "")
    openai_api_key = os.getenv("OPENAI_API_KEY", "")
    openai_base_url = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
    ai_provider_order = os.getenv("DORA_AI_ORDER", "gemini,groq,openrouter,openai")
    ai_timeout_seconds = float(os.getenv("DORA_AI_TIMEOUT", "60") or 60)
    # A single provider attempt gets a shorter budget than the whole turn, so a slow or hung provider does not
    # consume the fallback's time. The overall turn still respects ai_timeout_seconds.
    ai_attempt_timeout = float(os.getenv("DORA_AI_ATTEMPT_TIMEOUT", "20") or 20)
    ai_max_tool_calls = int(os.getenv("DORA_AI_MAX_TOOL_CALLS", "12") or 12)

    def allowed_origins(self) -> list[str]:
        out = list(self.cors_allowed_origins)
        if self.frontend_url and self.frontend_url != self.public_url:
            out.append(self.frontend_url)
        return list(dict.fromkeys(out))

    def validate_database(self):
        if not self.production:
            return
        try:
            url = make_url(self.database_url)
        except (ArgumentError, TypeError, ValueError):
            raise RuntimeError("DATABASE_URL is invalid") from None
        if url.drivername not in ("postgresql", "postgresql+psycopg2") or not all(
                (url.host, url.database, url.username, url.password)):
            raise RuntimeError("Production DATABASE_URL must identify a PostgreSQL host, database and login")
        if self.existing_database_role:
            if (url.host != "db" or url.database != "dora" or url.port not in (None, 5432)
                    or url.query):
                raise RuntimeError("The existing-EC2 configuration requires db:5432/dora without URL overrides")
            if url.username != self.existing_database_role:
                raise RuntimeError("Use a dedicated Dora database role on existing EC2")
        if url.host != "db" and url.query.get("sslmode") != "verify-full":
            raise RuntimeError("External PostgreSQL requires sslmode=verify-full and a trusted CA")

    def validate(self):
        self.validate_database()
        if self.production:
            if any(not _secure_origin(o) or not o.startswith("https://")
                   for o in (self.public_url, self.frontend_url, *self.allowed_origins())):
                raise RuntimeError("Production public, frontend and CORS origins must be exact HTTPS origins")
            if self.dev_email_links or self.allow_terminate_unmanaged:
                raise RuntimeError("Production requires DORA_DEV_EMAIL_LINKS and ALLOW_TERMINATE_UNMANAGED to be false")
            if self.smtp_host and self.smtp_tls not in ("starttls", "ssl"):
                raise RuntimeError("Production SMTP requires TLS")
            if self.s3_bucket and self.s3_sse not in ("", "s3", "kms"):
                raise RuntimeError("Production S3 requires server-side encryption")
            if self.s3_bucket and self.s3_sse == "kms" and not self.s3_kms_key_id:
                raise RuntimeError("S3_KMS_KEY_ID is required for S3_SSE=kms")
            if self.s3_bucket and self.s3_endpoint_url and not self.s3_endpoint_url.startswith("https://"):
                raise RuntimeError("Production S3_ENDPOINT_URL requires HTTPS")
            if self.appcheck_enforcement == "enforced" and not (
                    self.appcheck_recaptcha_enterprise_key or self.appcheck_recaptcha_v3_key):
                raise RuntimeError("Firebase App Check enforcement requires a reCAPTCHA site key")
        if self.token_ttl <= 0:
            raise RuntimeError("TOKEN_TTL_SECONDS must be positive")
        for o in self.allowed_origins():
            if "*" in o:
                raise RuntimeError("CORS_ALLOWED_ORIGINS must list exact origins; wildcards are not allowed")
            if not _secure_origin(o):
                raise RuntimeError(f"CORS origin {o!r} must be an exact lower-case origin, https://host[:port] "
                                   "(http only for localhost / 127.0.0.1), with no path, query, fragment or credentials")
        # Only checked when FRONTEND_URL is set explicitly, so existing same-origin deployments keep working as before.
        if (os.getenv("FRONTEND_URL") or "").strip() and not _secure_origin(self.frontend_url):
            raise RuntimeError("FRONTEND_URL must be an exact origin, https://host[:port] (http only for localhost / "
                               "127.0.0.1), with no path, query, fragment or credentials")
        if len(self.jwt_secret) < 32:
            raise RuntimeError("JWT_SECRET must be set (>=32 chars). See .env.example")
        try:
            Fernet(self.fernet_key.encode())
        except Exception:
            raise RuntimeError("FERNET_KEY missing or invalid. See .env.example")


settings = Settings()
