"""Everything that differs between development and production comes from the environment. No secrets in the code."""

from typing import Literal

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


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

    @model_validator(mode="after")
    def production_is_set_up_on_purpose(self) -> "Settings":
        if self.environment == "production":
            if not self.public_url.startswith("https://"):
                raise ValueError("production needs ISLAMMOB_PUBLIC_URL to begin with https://")
            if "database_url" not in self.model_fields_set or not self.database_url.startswith("postgresql://"):
                raise ValueError("production needs its own ISLAMMOB_DATABASE_URL (postgresql://...)")
        return self


settings = Settings()
