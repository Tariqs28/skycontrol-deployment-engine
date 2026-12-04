"""Application settings, read from environment variables or a local .env file."""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "SKY CONTROL - Automated Deployment Module"
    debug: bool = False

    # SQLite for local development, PostgreSQL in docker-compose
    database_url: str = f"sqlite:///{BACKEND_DIR / 'skycontrol.db'}"

    # Where uploaded .tf files and Terraform working directories live
    workspaces_dir: Path = BACKEND_DIR / "workspaces"
    pricing_dir: Path = BACKEND_DIR / "data" / "pricing"

    # "mock" simulates Terraform so the whole workflow runs without a cloud
    # account or the terraform binary; "real" calls the Terraform CLI.
    terraform_mode: str = "mock"
    terraform_binary: str = "terraform"
    terraform_timeout: int = 600
    mock_step_delay: float = 0.15  # seconds between simulated log lines

    frontend_url: str = "http://localhost:5173"


@lru_cache
def get_settings() -> Settings:
    return Settings()
