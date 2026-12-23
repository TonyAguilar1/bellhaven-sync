"""Settings. Values come from environment variables or a local .env file (never committed)."""
import os
from pathlib import Path

ROOT = Path(__file__).parent


def _load_env():
    path = ROOT / ".env"
    if path.exists():
        for line in path.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                os.environ.setdefault(key.strip(), value.strip())


_load_env()

_HOST = "https://analyst-assessment-production.up.railway.app"
SITE_BASE = os.environ.get("SITE_BASE", _HOST).rstrip("/")
CRM_BASE = os.environ.get("CRM_BASE", _HOST + "/api/v1").rstrip("/")
CRM_TOKEN = os.environ.get("CRM_TOKEN", "")
DB_PATH = os.environ.get("DB_PATH", str(ROOT / "data" / "bellhaven.db"))
PORT = int(os.environ.get("PORT", "8000"))
PARENT_NAME = "Bellhaven Senior Living (Parent Account)"
