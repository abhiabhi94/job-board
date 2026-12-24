import logging
import os
from pathlib import Path

import sentry_sdk
from dotenv import load_dotenv
from sentry_sdk.integrations.logging import LoggingIntegration

from job_board.secret_manager import fetch_secrets

BASE_DIR = Path(__file__).parent.parent


# Load environment variables
env_path = ".env"
ENV = os.getenv("ENV")
if ENV == "test":
    env_path = ".test.env"

load_dotenv(env_path, override=True)

# In production, secrets live in DigitalOcean Secrets Manager. systemd decrypts
# the read-only API token into $CREDENTIALS_DIRECTORY (LoadCredentialEncrypted=
# in the service units), and the secrets are fetched once, when this module is
# imported, and kept in this process's memory. Without that credential (local
# development, tests, migrations run by the playbook) secrets come from the env.
DO_SECRET_NAME = os.getenv("DO_SECRET_NAME", "job-board")
DO_SECRET_REGION = os.getenv("DO_SECRET_REGION", "blr1")
DO_SECRETS_TOKEN_CREDENTIAL = "do_secrets_token"
REQUIRED_SECRETS = ("DATABASE_URL",)


def load_secrets() -> dict[str, str] | None:
    credentials_dir = os.getenv("CREDENTIALS_DIRECTORY")
    if not credentials_dir:
        return None
    token_file = Path(credentials_dir) / DO_SECRETS_TOKEN_CREDENTIAL
    if not token_file.exists():
        # a systemd unit with credentials but without the token is misconfigured;
        # running on env vars there would start the app without its secrets.
        raise RuntimeError(f"Credential {DO_SECRETS_TOKEN_CREDENTIAL!r} is missing")

    secrets = fetch_secrets(
        token=token_file.read_text().strip(),
        name=DO_SECRET_NAME,
        region=DO_SECRET_REGION,
    )
    if missing := [key for key in REQUIRED_SECRETS if not secrets.get(key)]:
        raise RuntimeError(f"Secret {DO_SECRET_NAME!r} is missing {missing}")
    return secrets


_secrets = load_secrets()


def get_secret(key: str) -> str | None:
    # no env fallback once Secrets Manager is in use, so a key missing there
    # can't be silently filled from a stale environment.
    if _secrets is not None:
        return _secrets.get(key)
    return os.getenv(key)


def without_psycopg2_driver(url: str | None) -> str | None:
    # psycopg2 is no longer installed; let URLs that still name it use
    # SQLAlchemy's default driver, psycopg (v3).
    if url is None:
        return None
    return url.replace("postgresql+psycopg2://", "postgresql://", 1)


DATABASE_URL = without_psycopg2_driver(get_secret("DATABASE_URL"))
LOG_LEVEL = os.environ.get("LOG_LEVEL", "INFO").upper()
# default path is just provided so that the code works in local development
# in production, it should be provided as an environment variable
SERVICE_ACCOUNT_KEY_FILE_PATH = os.getenv("SERVICE_ACCOUNT_KEY_FILE", "something.json")
SERVER_EMAIL = os.getenv("SERVER_EMAIL")
SQL_DEBUG = os.getenv("SQL_DEBUG", "False").lower() == "true"
LOG_DIR = os.getenv("LOG_DIR", BASE_DIR / "logs")
# days before which we should ignore jobs
JOB_AGE_LIMIT_DAYS = int(os.getenv("JOB_AGE_LIMIT_DAYS", 90))
DEFAULT_HTTP_TIMEOUT = int(os.getenv("DEFAULT_HTTP_TIMEOUT", 30))
# cap on how long to honour a server's Retry-After header, in seconds.
MAX_RETRY_AFTER_SECONDS = int(os.getenv("MAX_RETRY_AFTER_SECONDS", 60))
DEFAULT_CURRENCY = os.getenv("DEFAULT_CURRENCY", "USD")
DEFAULT_CURRENCY_FRACTION_DIGITS = int(os.getenv("DEFAULT_CURRENCY_FRACTION_DIGITS", 2))
DEFAULT_LOCALE = os.getenv("DEFAULT_LOCALE", "en_US")
# keep each LLM prompt well under 100K tokens (Claude Haiku 5.5 bills 5x above that)
BATCH_TAG_FILLING_SIZE = int(os.getenv("BATCH_TAG_FILLING_SIZE", 25))

BROWSER_USER_AGENT = os.getenv(
    "BROWSER_USER_AGENT",
    (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
)
# LLM used to extract tags from job descriptions: "openai" or "anthropic".
LLM_PROVIDER = os.getenv("LLM_PROVIDER", "openai")
ANTHROPIC_API_KEY = get_secret("ANTHROPIC_API_KEY")
# cheapest current Claude model; enough for tag extraction.
ANTHROPIC_MODEL = os.getenv("ANTHROPIC_MODEL", "claude-haiku-5-5")
ANTHROPIC_MAX_RETRIES = int(os.getenv("ANTHROPIC_MAX_RETRIES", 5))
OPENAI_API_KEY = get_secret("OPENAI_API_KEY")
OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
OPENAI_READ_TIMEOUT = int(os.getenv("OPENAI_READ_TIMEOUT", 100))  # seconds

WORK_AT_A_STARTUP_COOKIE = get_secret("WORK_AT_A_STARTUP_COOKIE")
# algolia filters for the jobs to fetch, see the README for the attributes.
WORK_AT_A_STARTUP_FILTERS = os.getenv(
    "WORK_AT_A_STARTUP_FILTERS", "(role:eng) AND (remote:yes OR remote:only)"
)
# keep the concurrency low, to avoid getting blocked by wellfound.
WELLFOUND_REQUESTS_BATCH_SIZE = int(os.getenv("WELLFOUND_REQUESTS_BATCH_SIZE", 5))
# Wellfound's Cloudflare blocks datacenter IPs, so production routes it through
# a free Cloudflare WARP SOCKS proxy (see infra/playbook.yml).
WELLFOUND_PROXY = os.getenv("WELLFOUND_PROXY") or None
# detail pages get rate limited (429) above ~80/min.
WELLFOUND_DETAIL_DELAY = float(os.getenv("WELLFOUND_DETAIL_DELAY", 0.75))
LINKEDIN_KEYWORDS = os.getenv("LINKEDIN_KEYWORDS", "software engineer")
LINKEDIN_LOCATION = os.getenv("LINKEDIN_LOCATION", "Worldwide")
# every page has 10 jobs, linkedin starts rate limiting after around 10 pages.
LINKEDIN_MAX_PAGES = int(os.getenv("LINKEDIN_MAX_PAGES", 10))
HIMALAYAS_API_KEY = get_secret("HIMALAYAS_API_KEY")

# Sentry configuration
SENTRY_DSN = get_secret("SENTRY_DSN")
SENTRY_TRACES_SAMPLE_RATE = os.getenv("SENTRY_TRACES_SAMPLE_RATE", "0.1")
# The status page links each failed run to its event through this search.
SENTRY_ISSUES_URL = os.getenv("SENTRY_ISSUES_URL", "https://abhi-zj.sentry.io/issues/")

if ENV != "dev":
    sentry_sdk.init(
        dsn=SENTRY_DSN,
        environment=ENV,
        traces_sample_rate=float(SENTRY_TRACES_SAMPLE_RATE),
        # sentry-sdk 3.x no longer enables this by default. Without it, errors
        # that are only logged (e.g. APScheduler job failures) never reach Sentry.
        integrations=[
            LoggingIntegration(level=logging.INFO, event_level=logging.ERROR),
        ],
    )
