from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ROOT / ".env", extra="ignore", env_file_encoding="utf-8"
    )

    # Backend logs: DEBUG also shows every dashboard request and delivery receipt.
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    log_to_file: bool = True
    app_env: Literal["demo", "production", "test"] = "demo"
    whatsapp_mode: Literal["simulator", "meta_cloud", "360dialog"] = "simulator"
    llm_provider: Literal["mock", "gemini_paid", "ollama"] = "mock"
    admin_token: SecretStr = SecretStr("")
    # Optional read-only token for other agents (Agent API, /api/v1/*). At least 32 characters.
    agent_api_token: SecretStr = SecretStr("")
    database_path: Path = ROOT / "data/demo.sqlite3"
    knowledge_dir: Path = ROOT / "knowledge"
    system_prompt_path: Path = ROOT / "prompts/system.txt"
    whatsapp_phone_number_id: str = ""
    whatsapp_waba_id: str = ""
    whatsapp_access_token: SecretStr = SecretStr("")
    whatsapp_api_version: str = ""
    meta_app_secret: SecretStr = SecretStr("")
    webhook_verify_token: SecretStr = SecretStr("")
    provider_webhook_auth: SecretStr = SecretStr("")
    company_whatsapp_number: str = ""
    gemini_api_key: SecretStr = SecretStr("")
    gemini_model: str = ""
    gemini_billing_confirmed: bool = False
    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_model: str = ""
    bot_default_enabled: bool = False
    auto_reply_limit: int = Field(100, ge=1, le=1000)
    demo_session_minutes: int = Field(30, ge=1, le=120)
    max_demo_replies_per_session: int = Field(12, ge=1, le=100)
    max_input_characters: int = Field(4000, ge=100, le=10000)
    max_reply_characters: int = Field(1200, ge=200, le=2000)
    max_history_messages: int = Field(20, ge=2, le=50)
    model_timeout_seconds: float = Field(35, ge=1, le=120)
    # Transient provider failures (HTTP 429/5xx, dropped connections) are retried
    # within model_timeout_seconds before the customer sees the fallback reply.
    model_attempts: int = Field(3, ge=1, le=5)
    # Open the dashboard without the access key when it is used on this computer
    # (http://127.0.0.1 or localhost). Requests through the tunnel still need ADMIN_TOKEN.
    dashboard_local_no_login: bool = True
    # Set by compose.yaml. In Docker this computer's browser arrives from Docker's own gateway
    # address. Safe only while the port is published on 127.0.0.1.
    dashboard_docker_host: bool = False
    # Local time of the business, for reading "tomorrow" or "Saturday" (India: +330).
    business_utc_offset_minutes: int = Field(330, ge=-720, le=840)
    send_timeout_seconds: float = Field(15, ge=1, le=60)
    max_job_age_seconds: int = Field(300, ge=10, le=3600)
    max_send_attempts: int = Field(3, ge=1, le=5)
    max_pending_jobs: int = Field(500, ge=10, le=5000)
    worker_poll_seconds: float = Field(0.3, ge=0.05, le=5)

    @field_validator("database_path", "knowledge_dir", "system_prompt_path")
    @classmethod
    def project_relative_paths(cls, value: Path) -> Path:
        return value if value.is_absolute() else ROOT / value

    @property
    def live(self) -> bool:
        return self.whatsapp_mode != "simulator"

    @property
    def session_minutes(self) -> int:
        return 1440 if self.bot_default_enabled else self.demo_session_minutes

    @property
    def reply_limit(self) -> int:
        return (
            self.auto_reply_limit if self.bot_default_enabled else self.max_demo_replies_per_session
        )

    def problems(self) -> list[str]:
        import re

        problems = []
        if len(self.admin_token.get_secret_value()) < 32:
            problems.append(
                "ADMIN_TOKEN must contain at least 32 characters; run the init command."
            )
        if self.app_env == "production" and not self.live:
            problems.append("Production requires a real WhatsApp adapter.")
        if self.live:
            for label, value in (
                ("WHATSAPP_PHONE_NUMBER_ID", self.whatsapp_phone_number_id),
                ("WHATSAPP_WABA_ID", self.whatsapp_waba_id),
            ):
                if not re.fullmatch(r"[0-9]{5,30}", value):
                    problems.append(f"Set a valid {label} from your provider account.")
            if not self.whatsapp_access_token.get_secret_value():
                problems.append("Set WHATSAPP_ACCESS_TOKEN privately in .env.")
            if self.llm_provider == "mock":
                problems.append("The mock assistant is for the local simulator only.")
            if self.whatsapp_mode == "meta_cloud":
                if not re.fullmatch(r"v[0-9]{2}\.0", self.whatsapp_api_version):
                    problems.append(
                        "Set WHATSAPP_API_VERSION to a currently supported Graph API version."
                    )
                if len(self.meta_app_secret.get_secret_value()) < 16:
                    problems.append("Set META_APP_SECRET for signed incoming webhooks.")
                if len(self.webhook_verify_token.get_secret_value()) < 32:
                    problems.append("Set a random WEBHOOK_VERIFY_TOKEN of at least 32 characters.")
            if self.whatsapp_mode == "360dialog":
                auth = self.provider_webhook_auth.get_secret_value()
                if not auth.startswith("Basic ") or len(auth) < 38:
                    problems.append(
                        "Set PROVIDER_WEBHOOK_AUTH to a strong Basic authorization value and configure it at 360dialog."
                    )
        if self.llm_provider == "gemini_paid":
            if not self.gemini_api_key.get_secret_value() or not self.gemini_model:
                problems.append("Set GEMINI_API_KEY and a tested GEMINI_MODEL.")
            if not self.gemini_billing_confirmed:
                problems.append(
                    "GEMINI_BILLING_CONFIRMED must be true for the billing-enabled Gemini adapter."
                )
        if self.llm_provider == "ollama":
            parsed = urlparse(self.ollama_base_url)
            if (
                parsed.scheme not in {"http", "https"}
                or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}
                or parsed.username
                or parsed.query
                or parsed.fragment
            ):
                problems.append(
                    "OLLAMA_BASE_URL must point to a private loopback inference server."
                )
            if not self.ollama_model:
                problems.append("Set OLLAMA_MODEL to a model installed on your computer.")
        if self.company_whatsapp_number and not re.fullmatch(
            r"[1-9][0-9]{6,14}", self.company_whatsapp_number
        ):
            problems.append("COMPANY_WHATSAPP_NUMBER must be digits only with country code.")
        return problems
