"""Configuration settings for SitePulse Voice Copilot."""

from __future__ import annotations

import os
from dataclasses import dataclass
from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True)
class Settings:
    gcp_project_id: str = os.getenv("GOOGLE_CLOUD_PROJECT", "")
    gcp_location: str = os.getenv("GOOGLE_CLOUD_LOCATION", "us-central1")
    gemini_live_model: str = os.getenv("GEMINI_LIVE_MODEL", "gemini-live-2.5-flash-native-audio")
    gemini_voice_name: str = os.getenv("GEMINI_VOICE_NAME", "Fenrir")
    gemini_api_key: str = os.getenv("GEMINI_API_KEY", "")

    # PostgreSQL / Cloud SQL
    database_url: str = os.getenv("DATABASE_URL", "")
    cloud_sql_connection_name: str = os.getenv("CLOUD_SQL_CONNECTION_NAME", "")
    db_user: str = os.getenv("DB_USER", "sitepulse")
    db_password: str = os.getenv("DB_PASSWORD", "sitepulse")
    db_name: str = os.getenv("DB_NAME", "sitepulse")

    # Firestore
    use_firestore: bool = os.getenv("USE_FIRESTORE", "false").lower() in ("1", "true", "yes")
    firestore_database: str = os.getenv("FIRESTORE_DATABASE", "(default)")
    firestore_emulator_host: str = os.getenv("FIRESTORE_EMULATOR_HOST", "")

    # Local fallback for offline testing / dev without external DB
    allow_local_fallback: bool = os.getenv("ALLOW_LOCAL_FALLBACK", "true").lower() in ("1", "true", "yes")
    port: int = int(os.getenv("PORT", "8080"))

    # Phone-call voice session behavior
    silence_checkin_seconds: int = int(os.getenv("SILENCE_CHECKIN_SECONDS", "18"))
    silence_hangup_seconds: int = int(os.getenv("SILENCE_HANGUP_SECONDS", "40"))

    def resolved_database_url(self) -> str:
        if self.database_url:
            return self.database_url
        if self.cloud_sql_connection_name:
            return (
                f"postgresql://{self.db_user}:{self.db_password}@/{self.db_name}"
                f"?host=/cloudsql/{self.cloud_sql_connection_name}"
            )
        return ""


settings = Settings()
