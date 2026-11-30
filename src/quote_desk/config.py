"""Project-wide settings: file paths, random seed, and LLM provider choice.

Every other module imports from here instead of building paths or reading
environment variables itself. Values come from the environment or `.env`
(pydantic-settings validates their types); the module-level names below are
what the rest of the code uses.
"""

from pathlib import Path
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

# Repo root: src/quote_desk/config.py -> parents[2] is the project folder.
ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """Typed settings read from environment variables (or `.env`).

    Shell variables win over `.env`, so tests and Docker can override anything.
    """

    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")

    quotedesk_data_dir: Path = ROOT / "data" / "generated"
    llm_provider: Literal["claude", "fake"] = "fake"
    gemini_api_key: SecretStr = SecretStr("")
    gemini_model: str = "gemini-4-hydrogen"
    ollama_model: str = "qwen2.5:3b"
    anthropic_api_key: SecretStr = SecretStr("")
    anthropic_model: str = "claude-haiku-5-5"
    llm_daily_limit: int = 300  # extractions per day on the public demo; then the rules model
    fred_api_key: SecretStr = SecretStr("")  # one-time `fetch-series` only (free FRED key)


settings = Settings()

# Where generated data lives. Override with QUOTEDESK_DATA_DIR (e.g. in Docker).
DATA_DIR = settings.quotedesk_data_dir
ERP_DB = DATA_DIR / "erp.sqlite"  # synthetic ERP, read-only after Foundation
APP_DB = DATA_DIR / "app.sqlite"  # event log, inbox, outbox, jobs
FOUNDATION_DB = DATA_DIR / "foundation.sqlite"  # cleaned tables, datasets, audit, quarantine
TRUTH_DB = DATA_DIR / "truth" / "north.sqlite"  # what really happened (evals only, never Forge)
QUALITY_REPORT = DATA_DIR / "quality_report.md"  # human-readable Foundation report
MODELS_DIR = DATA_DIR / "models"  # trained models

# One seed for every random generator, so runs are reproducible.
SEED = 42

# The business date of the synthetic world ("today" for the plant). Models train on jobs
# shipped before it; the app prices quotes as of it.
AS_OF = "2026-11-20"

# LLM provider switch: "fake" (the rules extractor, no key needed) or "claude".
LLM_PROVIDER = settings.llm_provider
GEMINI_API_KEY = settings.gemini_api_key  # SecretStr: .get_secret_value() to use it
GEMINI_MODEL = settings.gemini_model
OLLAMA_MODEL = settings.ollama_model
ANTHROPIC_API_KEY = settings.anthropic_api_key  # SecretStr
ANTHROPIC_MODEL = settings.anthropic_model
LLM_DAILY_LIMIT = settings.llm_daily_limit


def ensure_data_dir() -> Path:
    """Create the data folder if it does not exist yet, and return it."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    return DATA_DIR
