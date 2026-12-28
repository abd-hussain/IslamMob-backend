"""Everything that differs between development and production comes from the environment. No secrets in the code."""

from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="ISLAMMOB_", env_file=".env", extra="ignore")

    environment: Literal["development", "production"] = "development"


settings = Settings()
