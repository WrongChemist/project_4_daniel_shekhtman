"""
config_loader.py
Loads YAML configuration and .env environment variables.
Provides a single Settings object used across the application.
"""

import os
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml
from dotenv import load_dotenv

_project_root = Path(__file__).resolve().parent.parent
load_dotenv(_project_root / ".env")


class _Section:
    """Generic helper that turns a dict into attribute access."""

    def __init__(self, data: dict):
        for key, value in data.items():
            if isinstance(value, dict):
                setattr(self, key, _Section(value))
            else:
                setattr(self, key, value)

    def __repr__(self):
        return str(self.__dict__)


class Settings:
    """Application-wide settings built from config.yaml + environment."""

    def __init__(self, config_path: Optional[str] = None):
        if config_path is None:
            config_path = str(_project_root / "config.yaml")

        with open(config_path, "r") as fh:
            raw: Dict[str, Any] = yaml.safe_load(fh)

        self.app = _Section(raw.get("app", {}))
        self.scrapers = _Section(raw.get("scrapers", {}))
        self.matching = _Section(raw.get("matching", {}))
        self.openai_cfg = _Section(raw.get("openai", {}))
        self.reinforcement = _Section(raw.get("reinforcement", {}))
        self.logging_cfg = _Section(raw.get("logging", {}))

        # Secrets from environment
        self.openai_api_key: str = os.getenv("OPENAI_API_KEY", "")
        self.app_secret_key: str = os.getenv(
            "APP_SECRET_KEY", "fallback-secret-key-change-me"
        )
        self.database_path: str = os.getenv("DATABASE_PATH", "data/jobs_cache.db")
        self.log_dir: str = os.getenv("LOG_DIR", "data/logs")

        # Scraper API keys
        self.rapidapi_key: str = os.getenv("RAPIDAPI_KEY", "")
        self.serpapi_key: str = os.getenv("SERPAPI_KEY", "")
        self.linkedin_client_id: str = os.getenv("LINKEDIN_CLIENT_ID", "")
        self.linkedin_client_secret: str = os.getenv("LINKEDIN_CLIENT_SECRET", "")

    @property
    def active_scrapers(self) -> List[str]:
        return self.scrapers.active

    @property
    def db_full_path(self) -> str:
        return str(_project_root / self.database_path)

    @property
    def log_full_dir(self) -> str:
        return str(_project_root / self.log_dir)


settings = Settings()
