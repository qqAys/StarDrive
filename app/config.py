import platform
from datetime import timedelta, timezone
from typing import Literal, Any, ClassVar

from pydantic import AliasChoices, EmailStr, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.paths import DB_DIR
from app.core.version import app_version


class Config(BaseSettings):

    _PROJECT_NAME: str = "StarDrive"
    _PROJECT_NAME_CODE: str = _PROJECT_NAME.lower()
    _PROJECT_NAME_ENV: str = _PROJECT_NAME.upper()
    _PROJECT_AUTHOR: str = "Jinx"
    _PROJECT_AUTHOR_URL: str = "https://qqays.xyz"
    _PROJECT_AUTHOR_EMAIL: str = "me@qqays.xyz"
    _PROJECT_LICENSE: str = "MIT"

    _SYSTEM_NAME: str = platform.system()

    APP_DATA_DIR: str = "app_data"

    model_config = SettingsConfigDict(
        env_file=".env",
        env_prefix=f"{_PROJECT_NAME_ENV}_",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )
    SYSTEM_NAME: str = _SYSTEM_NAME

    # 请勿在生产环境打开DEBUG，将可能暴露文件结构
    DEBUG: bool = False

    APP_NAME: str = _PROJECT_NAME
    # Package metadata is the only authoritative application version.  Keeping
    # this a ClassVar also prevents deployment environment variables from
    # overriding the version displayed by the application.
    APP_VERSION: ClassVar[str] = app_version()
    APP_GITHUB_URL: ClassVar[str] = "https://github.com/qqAys/StarDrive"

    APP_HOST: str = "0.0.0.0"
    APP_PORT: int = 8080
    FORWARDED_ALLOW_IPS: str = Field(
        "127.0.0.1", validation_alias="FORWARDED_ALLOW_IPS"
    )

    APP_SECRET: str = Field(
        validation_alias=AliasChoices("STARDRIVE_APP_SECRET", "APP_SECRET")
    )

    APP_DEFAULT_LANGUAGE: str = "en-US"

    APP_SETUP_TOKEN: SecretStr | None = None
    APP_INIT_USER: EmailStr = "admin@stardrive.abc"
    APP_ALLOW_REGISTRATION: bool = True
    APP_DEFAULT_USER_QUOTA_BYTES: int = 1024 * 1024 * 1024 * 10

    SMTP_HOST: str | None = None
    SMTP_PORT: int = 587
    SMTP_USERNAME: str | None = None
    SMTP_PASSWORD: SecretStr | None = None
    SMTP_SENDER: EmailStr | None = None
    SMTP_USE_TLS: bool = True
    PASSWORD_RESET_TOKEN_TTL_MINUTES: int = 30
    PASSWORD_RESET_BASE_URL: str | None = None

    LOCAL_DB_DSN: str = f"sqlite+aiosqlite:///{(DB_DIR / "local.db").as_posix()}"
    LOCAL_DB_ECHO: bool = DEBUG

    NICEGUI_RECONNECT_TIMEOUT: int = 5
    NICEGUI_TIMER_INTERVAL: float = 2

    DIRECT_TRANSFER: bool = True
    UPLOAD_CONCURRENCY: int = Field(3, ge=1, le=8)
    UPLOAD_PART_CONCURRENCY: int = Field(3, ge=1, le=6)
    UPLOAD_PART_MIB: int = Field(8, ge=5, le=512)
    UPLOAD_PART_TIMEOUT_SECONDS: int = Field(60, ge=5, le=900)
    UPLOAD_CHECK_MIB: int = Field(1, ge=0, le=1024)
    UPLOAD_DIRECT_MIN_KIB: int = Field(0, ge=0, le=1048576)
    DEFAULT_DOWNLOAD_LINK_TTL: ClassVar[timedelta] = timedelta(seconds=30)

    SYSTEM_DEFAULT_TIMEZONE: ClassVar[timezone] = timezone.utc

    NOTIFY_DURATION: ClassVar[int] = 3000
    MULTIPARTPARSER_SPOOL_MAX_SIZE: ClassVar[int] = 1024 * 1024 * 5
    STREAM_CHUNK_SIZE: ClassVar[int] = 1024 * 10

    USE_MISANS: ClassVar[bool] = False

    LOG_LEVEL: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"

    def __init__(self, **values: Any):
        super().__init__(**values)


settings = Config()
