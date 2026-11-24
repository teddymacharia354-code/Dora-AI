import os
from cryptography.fernet import Fernet


class Settings:
    database_url = os.getenv("DATABASE_URL", "sqlite:///./dora.db")
    jwt_secret = os.getenv("JWT_SECRET", "")
    fernet_key = os.getenv("FERNET_KEY", "")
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
    cloud_model = (os.getenv("FIREBASE_CLOUD_MODEL") or "gemini-3.5-flash-lite")
    cloud_model_deep = (os.getenv("FIREBASE_CLOUD_MODEL_DEEP") or "gemini-3.8-flash")
    snapshot_minutes = int(os.getenv("SNAPSHOT_MINUTES") or "5")

    def validate(self):
        if len(self.jwt_secret) < 32:
            raise RuntimeError("JWT_SECRET must be set (>=32 chars). See .env.example")
        try:
            Fernet(self.fernet_key.encode())
        except Exception:
            raise RuntimeError("FERNET_KEY missing or invalid. See .env.example")


settings = Settings()
