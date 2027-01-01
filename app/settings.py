"""Everything that differs between development and production comes from the environment. No secrets in the code."""

import re
from pathlib import Path
from typing import Literal

import psycopg
from psycopg.conninfo import conninfo_to_dict
from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# What a browser sends as its origin: no path, no last slash, and never "any" (*).
ORIGIN = re.compile(r"https?://[^/\s*?#]+")
# The invitation page: it may have a path, but the server adds the ? itself.
INVITE_PAGE = re.compile(r"https?://[^/\s?#]+(/[^\s?#]*)?")
# Databases and file folders for development and tests end so. The production ones never do.
PRACTICE_NAMES = ("_dev", "_test")


class Settings(BaseSettings):
    # hide_input_in_errors: a wrong setting must not print the database password with it.
    model_config = SettingsConfigDict(
        env_prefix="ISLAMMOB_", env_file=".env", extra="ignore", hide_input_in_errors=True
    )

    environment: Literal["development", "production"] = "development"
    hosted: bool = False  # A tester server needs the same HTTP protections as production, with development data.
    database_url: str = "postgresql://postgres@localhost:5432/islammob_dev"
    database_password: SecretStr = SecretStr("")
    # The most the server opens at once. A small hosted PostgreSQL takes about 20 (docs/load.md).
    database_connections: int = Field(10, ge=1)
    public_url: str = "http://localhost:8000"
    admin_origins: str = ""  # browser addresses of the admin panel, separated by commas
    # The page an invite link opens, without ?c=. Empty: no link is given, only the code.
    invite_url: str = ""
    files_dir: str = "~/IslamMob-data/files_dev"  # the contents of uploaded files
    max_upload_mb: int = Field(500, ge=1)
    # Where the contents of files are kept: "local" is files_dir, "r2" a private Cloudflare R2 bucket (docs/r2.md).
    storage: Literal["local", "r2"] = "local"
    r2_endpoint: str = ""  # holds the Cloudflare account number: never write it into the code
    r2_bucket: str = Field("", pattern=r"^([a-z0-9][a-z0-9-]{1,61}[a-z0-9])?$")  # R2's own rule for names
    r2_access_key_id: SecretStr = SecretStr("")
    r2_secret_access_key: SecretStr = SecretStr("")
    # The project the import and the comparison read. It becomes part of a web address, so only its own letters.
    firebase_project: str = Field("", pattern=r"^[a-z0-9-]*$")

    @property
    def on_host(self) -> bool:
        return self.hosted or self.environment == "production"

    @property
    def files_path(self) -> Path:
        return Path(self.files_dir).expanduser()

    @property
    def admin_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.admin_origins.split(",") if origin.strip()]

    def missing_r2_settings(self) -> list[str]:
        values = {
            "ISLAMMOB_R2_ENDPOINT": self.r2_endpoint,
            "ISLAMMOB_R2_BUCKET": self.r2_bucket,
            "ISLAMMOB_R2_ACCESS_KEY_ID": self.r2_access_key_id.get_secret_value(),
            "ISLAMMOB_R2_SECRET_ACCESS_KEY": self.r2_secret_access_key.get_secret_value(),
        }
        return [name for name, value in values.items() if not value]

    def _check_r2(self) -> None:
        """The address and the bucket are checked also while the folder is in use: `copy-files` reads R2 then."""
        if self.storage == "r2":
            if missing := self.missing_r2_settings():
                raise ValueError(f"ISLAMMOB_STORAGE=r2 also needs {', '.join(missing)}")
            if self.database_url.startswith("sqlite:///"):
                # SQLite is only for trying the server with made-up files. They must never reach a real bucket.
                raise ValueError("ISLAMMOB_STORAGE=r2 needs PostgreSQL. To try the server, set ISLAMMOB_STORAGE=local")
        for key in (self.r2_access_key_id, self.r2_secret_access_key):
            if not re.fullmatch(r"[!-~]*", key.get_secret_value()):
                raise ValueError("An R2 key holds no space, line break or special letter: copy it again")
        # http only to a stand-in on this computer: otherwise the files would travel in the open.
        stand_in = not self.on_host and re.fullmatch(r"http://(localhost|127\.0\.0\.1)(:[0-9]+)?", self.r2_endpoint)
        if self.r2_endpoint and not (re.fullmatch(r"https://[^/\s?#@]+", self.r2_endpoint) or stand_in):
            raise ValueError("ISLAMMOB_R2_ENDPOINT is an https:// address without a path or a last slash")
        # A bucket name takes no "_", so the environments are told apart by "-dev" and "-test".
        if self.r2_bucket and self.r2_bucket.endswith(("-dev", "-test")) == (self.environment == "production"):
            raise ValueError("ISLAMMOB_R2_BUCKET ends in -dev or -test in development, and in neither in production")

    @model_validator(mode="after")
    def environments_stay_apart(self) -> "Settings":
        production = self.environment == "production"
        for origin in self.admin_origin_list:
            if not ORIGIN.fullmatch(origin) or (self.on_host and not origin.startswith("https://")):
                raise ValueError(
                    "ISLAMMOB_ADMIN_ORIGINS holds addresses such as http://localhost:8100, without a last slash; "
                    "hosted servers take https:// only"
                )
        if self.invite_url and not (
            INVITE_PAGE.fullmatch(self.invite_url) and (not self.on_host or self.invite_url.startswith("https://"))
        ):
            raise ValueError(
                "ISLAMMOB_INVITE_URL is the address of the invitation page, without ? or #; "
                "hosted servers take https:// only"
            )
        if self.on_host:
            if not self.public_url.startswith("https://") or (
                self.hosted and ("@" in self.public_url or not ORIGIN.fullmatch(self.public_url.removesuffix("/")))
            ):
                raise ValueError("A hosted server needs an https:// origin for ISLAMMOB_PUBLIC_URL")
            if "database_url" not in self.model_fields_set or not self.database_url.startswith("postgresql://"):
                raise ValueError("A hosted server needs its own ISLAMMOB_DATABASE_URL (postgresql://...)")
        if not self.database_url.startswith("sqlite:///"):
            try:
                options = conninfo_to_dict(self.database_url)  # as PostgreSQL reads it
            except psycopg.Error:
                # The driver's own text can quote the password.
                raise ValueError("ISLAMMOB_DATABASE_URL is not a PostgreSQL address") from None
            if self.hosted:
                if options.get("password") or options.get("sslmode") not in ("require", "verify-ca", "verify-full"):
                    raise ValueError("Use TLS and keep the password out of ISLAMMOB_DATABASE_URL")
            name = str(options.get("dbname") or "")
            if not name or name.endswith(PRACTICE_NAMES) == production:
                raise ValueError(
                    "ISLAMMOB_DATABASE_URL must name its database: ending in _dev or _test in development, "
                    "and in neither in production"
                )
        # A folder written without its full path would move with the place the server is started from.
        if not self.files_path.is_absolute() or self.files_path.name.endswith(PRACTICE_NAMES) == production:
            raise ValueError(
                "ISLAMMOB_FILES_DIR is the full path of a folder (or begins with ~): ending in _dev or _test in "
                "development, and in neither in production"
            )
        self._check_r2()
        return self


settings = Settings()
