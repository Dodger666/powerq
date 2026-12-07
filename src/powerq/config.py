"""Application settings, loaded from the environment or a `.env` file."""

import re
from functools import cached_property
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_HOST_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    p1_host: str = "192.168.0.142"
    p1_poll_seconds: int = Field(60, ge=10, le=600)

    fusionsolar_host: str = "uni002eu5.fusionsolar.huawei.com"
    fusionsolar_kk: SecretStr | None = None
    solar_poll_seconds: int = Field(300, ge=60, le=3600)

    powerq_timezone: str = "Europe/Brussels"
    powerq_db_path: Path = Path("data/powerq.db")
    powerq_backup_dir: Path = Path("data/backup")
    powerq_backup_keep_days: int = Field(14, ge=1, le=3650)
    powerq_log_level: str = "INFO"

    @field_validator("p1_host", "fusionsolar_host")
    @classmethod
    def _valid_host(cls, v: str) -> str:
        if not _HOST_RE.fullmatch(v):
            raise ValueError("must be a plain host name or IP address")
        return v

    @field_validator("fusionsolar_kk", mode="before")
    @classmethod
    def _empty_kk_is_none(cls, v: object) -> object:
        if v is None or (isinstance(v, str) and not v.strip()):
            return None
        return v.strip() if isinstance(v, str) else v

    @field_validator("powerq_timezone")
    @classmethod
    def _valid_tz(cls, v: str) -> str:
        try:
            ZoneInfo(v)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"unknown time zone {v!r}") from exc
        return v

    @field_validator("powerq_log_level")
    @classmethod
    def _valid_level(cls, v: str) -> str:
        v = v.upper()
        if v not in {"DEBUG", "INFO", "WARNING", "ERROR"}:
            raise ValueError("must be DEBUG, INFO, WARNING or ERROR")
        return v

    @cached_property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.powerq_timezone)

    @property
    def solar_enabled(self) -> bool:
        return self.fusionsolar_kk is not None
