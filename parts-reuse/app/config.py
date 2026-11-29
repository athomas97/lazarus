"""Settings read from environment variables (see .env.example). No secrets live in code."""

import os
from pathlib import Path


def _load_dotenv(path: Path) -> None:
    """Minimal .env loader so the app runs without extra dependencies."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = ROOT.parent
_load_dotenv(ROOT / ".env")

DEFAULT_DATABASE_URL = f"sqlite:///{(REPO_ROOT / 'backend' / 'lazarus.db').resolve().as_posix()}"
DATABASE_URL = os.environ.get("DATABASE_URL") or DEFAULT_DATABASE_URL
SNAPSHOT_PATH = ROOT / "data" / "snapshot.json"


def database_path(url: str | None = None) -> str:
    """Resolve a SQLAlchemy-style SQLite DATABASE_URL to a local file path.

    Relative paths are resolved against the repository root (not the working directory),
    so the default ``sqlite:///backend/lazarus.db`` always targets ``<repo>/backend/lazarus.db``.
    """
    raw = (url if url is not None else DATABASE_URL).strip()
    for prefix in ("sqlite+pysqlite:///", "sqlite:///"):
        if raw.startswith(prefix):
            target = raw[len(prefix):]
            if target == ":memory:":
                return ":memory:"
            p = Path(target)
            if not p.is_absolute():
                p = (REPO_ROOT / p).resolve()
            return str(p)
    if raw in ("sqlite:///:memory:", "sqlite://"):
        return ":memory:"
    raise ValueError(f"Unsupported DATABASE_URL (expected sqlite:///...): {raw}")


ONLINE = os.environ.get("OFFLINE_MODE", "0") != "1"
HTTP_TIMEOUT = float(os.environ.get("HTTP_TIMEOUT", "8"))

VPIC_BASE_URL = os.environ.get("VPIC_BASE_URL", "https://vpic.nhtsa.dot.gov/api")

# Market Values API (vendor trial: 100 queries). Every result is cached forever
# and a hard budget stops calls before the trial runs out.
MARKET_VALUES_URL = os.environ.get("MARKET_VALUES_URL", "https://marketvalue.vinaudit.com/v2/marketvalue")
MARKET_VALUES_API_KEY = os.environ.get("MARKET_VALUES_API_KEY", "")
MARKET_VALUES_BUDGET = int(os.environ.get("MARKET_VALUES_BUDGET", "80"))
MARKET_VALUES_COUNTRY = os.environ.get("MARKET_VALUES_COUNTRY", "canada")  # usa | canada
MARKET_VALUES_TYPE = os.environ.get("MARKET_VALUES_TYPE", "tradein")  # retail | tradein
MARKET_VALUES_PERIOD = int(os.environ.get("MARKET_VALUES_PERIOD", "90"))  # days of sales data, max 365
# VinAudit reads mileage in miles. The app stores km and converts (km x 0.621371) before sending.
# Set to "km" only if your VinAudit account is set up to read kilometres.
MARKET_VALUES_MILEAGE_UNIT = os.environ.get("MARKET_VALUES_MILEAGE_UNIT", "mi")

# VinAudit Vehicle Images (rendered car photos). Usually the same key as Market Values.
VEHICLE_IMAGES_URL = os.environ.get("VEHICLE_IMAGES_URL", "https://images.vinaudit.com/v3/images")
VEHICLE_IMAGES_API_KEY = os.environ.get("VEHICLE_IMAGES_API_KEY", MARKET_VALUES_API_KEY)
VEHICLE_IMAGES_BUDGET = int(os.environ.get("VEHICLE_IMAGES_BUDGET", "40"))
VEHICLE_IMAGES_POSE = os.environ.get("VEHICLE_IMAGES_POSE", "front_right")
VEHICLE_IMAGES_COLOR = os.environ.get("VEHICLE_IMAGES_COLOR", "silver")
VEHICLE_IMAGES_TIMEOUT = float(os.environ.get("VEHICLE_IMAGES_TIMEOUT", "20"))

# Optional eBay Browse API for real part photos. Without keys, bundled drawings are used.
EBAY_CLIENT_ID = os.environ.get("EBAY_CLIENT_ID", "")
EBAY_CLIENT_SECRET = os.environ.get("EBAY_CLIENT_SECRET", "")
EBAY_API_BASE = os.environ.get("EBAY_API_BASE", "https://api.ebay.com")
EBAY_MARKETPLACE = os.environ.get("EBAY_MARKETPLACE", "EBAY_CA")
EBAY_BUDGET = int(os.environ.get("EBAY_BUDGET", "200"))

# Optional contact (email or URL) sent only to Wikimedia in the User-Agent, as their API policy asks.
WIKIMEDIA_CONTACT = os.environ.get("WIKIMEDIA_CONTACT", "")

# The overall dashboard (built by teammates) calls the read-only /api/dashboard/* endpoints from the browser.
# Comma-separated origins allowed by CORS, for example "http://localhost:3000". "*" allows any origin.
DASHBOARD_ORIGINS = [o.strip() for o in os.environ.get("DASHBOARD_ORIGINS", "*").split(",") if o.strip()]

# Clippy (Claude). Optional: without a key, Clippy uses built-in templates.
ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "")
CLIPPY_MODEL = os.environ.get("CLIPPY_MODEL", "claude-opus-5-5")

HOME_DEALERSHIP_ID = int(os.environ.get("HOME_DEALERSHIP_ID", "1"))
