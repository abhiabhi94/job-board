import logging
import os
from pathlib import Path

import sentry_sdk
from dotenv import load_dotenv
from sentry_sdk.integrations.logging import LoggingIntegration

BASE_DIR = Path(__file__).parent.parent


# Load environment variables
env_path = ".env"
ENV = os.getenv("ENV")
if ENV == "test":
    env_path = ".test.env"

load_dotenv(env_path, override=True)

DATABASE_URL = os.getenv("DATABASE_URL")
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
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY")
# cheapest current Claude model; enough for tag extraction.
ANTHROPIC_MODEL = os.getenv("ANTHROPIC_MODEL", "claude-haiku-5-5")
ANTHROPIC_MAX_RETRIES = int(os.getenv("ANTHROPIC_MAX_RETRIES", 5))
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
OPENAI_READ_TIMEOUT = int(os.getenv("OPENAI_READ_TIMEOUT", 100))  # seconds

WORK_AT_A_STARTUP_COOKIE = os.getenv("WORK_AT_A_STARTUP_COOKIE")
WORK_AT_A_STARTUP_CSRF_TOKEN = os.getenv("WORK_AT_A_STARTUP_CSRF_TOKEN")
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
HIMALAYAS_API_KEY = os.getenv("HIMALAYAS_API_KEY")

# Sentry configuration
SENTRY_DSN = os.getenv("SENTRY_DSN")
SENTRY_TRACES_SAMPLE_RATE = os.getenv("SENTRY_TRACES_SAMPLE_RATE", "0.1")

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
