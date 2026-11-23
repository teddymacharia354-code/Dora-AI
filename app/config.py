import os
from cryptography.fernet import Fernet


class Settings:
    database_url = os.getenv("DATABASE_URL", "sqlite:///./dora.db")
    jwt_secret = os.getenv("JWT_SECRET", "")
    fernet_key = os.getenv("FERNET_KEY", "")
    groq_api_key = os.getenv("GROQ_API_KEY", "")
    anthropic_api_key = groq_api_key  # alias: old checks still pass
    model = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
    token_ttl = int(os.getenv("TOKEN_TTL_SECONDS", "28800"))
    plan_ttl_hours = int(os.getenv("PLAN_TTL_HOURS", "24"))
    allow_terminate_unmanaged = os.getenv("ALLOW_TERMINATE_UNMANAGED", "false").lower() == "true"

    public_url = os.getenv("PUBLIC_URL", "http://localhost:8000").rstrip("/")
    telegram_bot_token = os.getenv("TELEGRAM_BOT_TOKEN", "")
    telegram_webhook_secret = os.getenv("TELEGRAM_WEBHOOK_SECRET", "")
    telegram_bot_username = os.getenv("TELEGRAM_BOT_USERNAME", "")
    slack_bot_token = os.getenv("SLACK_BOT_TOKEN", "")
    slack_signing_secret = os.getenv("SLACK_SIGNING_SECRET", "")
    whatsapp_token = os.getenv("WHATSAPP_TOKEN", "")
    whatsapp_phone_number_id = os.getenv("WHATSAPP_PHONE_NUMBER_ID", "")
    whatsapp_app_secret = os.getenv("WHATSAPP_APP_SECRET", "")
    whatsapp_verify_token = os.getenv("WHATSAPP_VERIFY_TOKEN", "")

    # ---- v3: object storage (S3 + KMS). Works with MinIO locally via S3_ENDPOINT_URL. ----
    s3_bucket = os.getenv("S3_BUCKET", "")
    s3_region = os.getenv("S3_REGION", "us-east-1")
    s3_kms_key_id = os.getenv("S3_KMS_KEY_ID", "")
    s3_endpoint_url = os.getenv("S3_ENDPOINT_URL", "")
    s3_sse = os.getenv("S3_SSE", "")  # "" = auto (kms if S3_KMS_KEY_ID else s3), or kms | s3 | none (MinIO)
    s3_access_key_id = os.getenv("S3_ACCESS_KEY_ID", "")
    s3_secret_access_key = os.getenv("S3_SECRET_ACCESS_KEY", "")
    max_upload_bytes = int(os.getenv("MAX_UPLOAD_BYTES", str(5 * 1024 * 1024)))
    # ---- v3: agent ----
    agent_web_search = os.getenv("AGENT_WEB_SEARCH", "true").lower() == "true"
    recent_messages = int(os.getenv("MEMORY_RECENT_MESSAGES", "10"))  # kept in FULL detail per chat
    summary_batch = int(os.getenv("MEMORY_SUMMARY_BATCH", "4"))        # fold older messages in batches of this size
    # ---- v3: social login (buttons appear only when configured) ----
    google_client_id = os.getenv("GOOGLE_CLIENT_ID", "")
    google_client_secret = os.getenv("GOOGLE_CLIENT_SECRET", "")
    github_client_id = os.getenv("GITHUB_CLIENT_ID", "")
    github_client_secret = os.getenv("GITHUB_CLIENT_SECRET", "")

    def validate(self):
        if len(self.jwt_secret) < 32:
            raise RuntimeError("JWT_SECRET must be set (>=32 chars). See .env.example")
        try:
            Fernet(self.fernet_key.encode())
        except Exception:
            raise RuntimeError("FERNET_KEY missing or invalid. See .env.example")


settings = Settings()
