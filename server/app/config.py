"""Settings that change between computers, read from server/.env."""

from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

SERVER = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=SERVER / ".env", extra="ignore")

    # SecretStr shows as ********** if it is printed or logged by accident.
    database_url: SecretStr


settings = Settings()
