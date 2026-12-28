"""Everything that differs between development and production comes from the environment. No secrets in the code."""

import re
from typing import Literal

import psycopg
from psycopg.conninfo import conninfo_to_dict
from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# What a browser sends as its origin: no path, no last slash, and never "any" (*).
ORIGIN = re.compile(r"https?://[^/\s*?#]+")
# Databases for development and tests end so. The production database never does.
PRACTICE_DATABASES = ("_dev", "_test")


class Settings(BaseSettings):
    # hide_input_in_errors: a wrong setting must not print the database password with it.
    model_config = SettingsConfigDict(
        env_prefix="ISLAMMOB_", env_file=".env", extra="ignore", hide_input_in_errors=True
    )

    environment: Literal["development", "production"] = "development"
    database_url: str = "postgresql://postgres@localhost:5432/islammob_dev"
    database_password: SecretStr = SecretStr("")
    public_url: str = "http://localhost:8000"
    admin_origins: str = ""  # browser addresses of the admin panel, separated by commas

    @property
    def admin_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.admin_origins.split(",") if origin.strip()]

    @model_validator(mode="after")
    def environments_stay_apart(self) -> "Settings":
        production = self.environment == "production"
        for origin in self.admin_origin_list:
            if not ORIGIN.fullmatch(origin) or (production and not origin.startswith("https://")):
                raise ValueError(
                    "ISLAMMOB_ADMIN_ORIGINS holds addresses such as http://localhost:8100, without a last slash; "
                    "production takes https:// only"
                )
        if production:
            if not self.public_url.startswith("https://"):
                raise ValueError("production needs ISLAMMOB_PUBLIC_URL to begin with https://")
            if "database_url" not in self.model_fields_set or not self.database_url.startswith("postgresql://"):
                raise ValueError("production needs its own ISLAMMOB_DATABASE_URL (postgresql://...)")
        if not self.database_url.startswith("sqlite:///"):
            try:
                name = str(conninfo_to_dict(self.database_url).get("dbname") or "")  # as PostgreSQL reads it
            except psycopg.Error:
                # The driver's own text can quote the password.
                raise ValueError("ISLAMMOB_DATABASE_URL is not a PostgreSQL address") from None
            if not name or name.endswith(PRACTICE_DATABASES) == production:
                raise ValueError(
                    "ISLAMMOB_DATABASE_URL must name its database: ending in _dev or _test in development, "
                    "and in neither in production"
                )
        return self


settings = Settings()
