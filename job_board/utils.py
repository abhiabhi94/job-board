import pathlib
from datetime import datetime
from datetime import timezone
from decimal import Decimal
from functools import lru_cache
from functools import partial
from typing import Callable
from typing import NamedTuple
from typing import Type

import country_converter as coco
import httpx
import pycountry
import pydantic
import sentry_sdk
from babel.numbers import get_currency_symbol
from curl_cffi import requests as curl_requests
from jinja2 import Environment
from jinja2 import FileSystemLoader
from tenacity import retry
from tenacity import retry_if_exception
from tenacity import RetryCallState
from tenacity import stop_after_attempt
from tenacity import wait_exponential

from job_board import config
from job_board.logger import logger

EXCHANGE_RATE_API_URL = "https://cdn.jsdelivr.net/npm/@fawazahmed0/currency-api@{date}/v1/currencies/{currency}.json"
EXCHANGE_RATE_FALLBACK_API_URL = (
    "https://{date}.currency-api.pages.dev/v1/currencies/{currency}.json"
)


def utcnow_naive():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def response_hook(response: httpx.Response) -> None:
    response.raise_for_status()


http_client = partial(
    httpx.Client,
    timeout=httpx.Timeout(config.DEFAULT_HTTP_TIMEOUT),
    http2=True,
    event_hooks={"response": [response_hook]},
)


async def async_response_hook(response: httpx.Response) -> None:
    """
    Asynchronous response hook to raise for status.
    This is used with httpx.AsyncClient.
    """
    response.raise_for_status()


async_http_client = partial(
    httpx.AsyncClient,
    timeout=httpx.Timeout(config.DEFAULT_HTTP_TIMEOUT),
    http2=True,
    event_hooks={"response": [async_response_hook]},
)


def _raise_for_status(url: str, status_code: int) -> None:
    # same exception as http_client's hook, so retry/410 handling keeps working.
    if status_code >= 400:
        request = httpx.Request("GET", url)
        raise httpx.HTTPStatusError(
            f"{status_code} for url {url}",
            request=request,
            response=httpx.Response(status_code, request=request),
        )


class browser_client:
    """Sync client that looks like Chrome at the TLS/HTTP2 level (curl_cffi).

    Cloudflare blocks httpx's fingerprint on some portals. `proxy` routes the
    traffic elsewhere, e.g. through WARP when the server's IP itself is blocked.
    """

    def __init__(self, proxy: str | None = None):
        self._session = curl_requests.Session(
            impersonate="chrome", proxy=proxy, timeout=config.DEFAULT_HTTP_TIMEOUT
        )

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        self._session.close()

    def get(self, url: str):
        response = self._session.get(url)
        _raise_for_status(url, response.status_code)
        return response


class async_browser_client:
    """Async counterpart of `browser_client`."""

    def __init__(self, proxy: str | None = None):
        self._session = curl_requests.AsyncSession(
            impersonate="chrome", proxy=proxy, timeout=config.DEFAULT_HTTP_TIMEOUT
        )

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc_info):
        await self._session.close()

    async def get(self, url: str):
        response = await self._session.get(url)
        _raise_for_status(url, response.status_code)
        return response


jinja_env = Environment(
    loader=FileSystemLoader(pathlib.Path(__file__).parent / "templates"),
)


def get_currency_from_symbol(symbol: str, locale: str = "en_US") -> str | None:
    symbol_map = _build_symbol_to_code_map(locale)
    return symbol_map.get(symbol)


_SYMBOL_CACHE: dict[str, str] | None = None


def _build_symbol_to_code_map(locale: str = config.DEFAULT_LOCALE) -> dict[str, str]:
    """
    both pycountry and babel don't provide a way to get
    currency from symbol, so we build a mapping that is
    generated from babel's currency symbols.
    This is a one-time operation, so we cache the result
    in a global variable.
    """
    global _SYMBOL_CACHE
    if _SYMBOL_CACHE is not None:
        return _SYMBOL_CACHE

    symbol_map = {}
    for currency in pycountry.currencies:
        symbol = get_currency_symbol(currency.alpha_3, locale=locale)
        # babel sends the currency code back when it doesn't
        # find an appropriate symbol, so the below check filters
        # for such occurences.
        if symbol != currency.alpha_3:
            symbol_map[symbol] = currency.alpha_3

    _SYMBOL_CACHE = symbol_map
    return symbol_map


# some portals reject requests that don't look like they come from a browser.
BROWSER_HEADERS = {
    "User-Agent": config.BROWSER_USER_AGENT,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}


def retry_on_http_errors(
    max_attempts: int = 5,
    additional_status_codes: list[int] | None = None,
    min_wait: float = 1,
    wait_multiplier: float = 1,
    max_wait: float = 5,
) -> Callable:
    """
    A retry decorator for HTTP errors.

    Args:
        max_attempts: Maximum number of retry attempts
        additional_status_codes: Additional HTTP status codes to retry on
        min_wait: Minimum wait time in seconds
        wait_multiplier: Multiplier for wait time
        max_wait: Maximum wait time in seconds

    Returns:
        A tenacity retry decorator configured for HTTP errors
    """
    return retry(
        stop=stop_after_attempt(max_attempts),
        retry=retry_if_exception(lambda e: _is_retryable(e, additional_status_codes)),
        wait=_wait_for_retry_after(
            fallback=wait_exponential(
                min=min_wait, multiplier=wait_multiplier, max=max_wait
            )
        ),
        before_sleep=_before_sleep_logging,
        reraise=True,
    )


def _wait_for_retry_after(fallback: Callable) -> Callable:
    """
    Waits for the seconds in the response's Retry-After header, when the
    server sends one, capped at `config.MAX_RETRY_AFTER_SECONDS`.
    Otherwise falls back to `fallback`.
    """

    def wait(retry_state: RetryCallState) -> float:
        exception = retry_state.outcome.exception()
        if isinstance(exception, httpx.HTTPStatusError):
            retry_after = exception.response.headers.get("Retry-After", "")
            if retry_after.isdigit():
                return min(int(retry_after), config.MAX_RETRY_AFTER_SECONDS)
        return fallback(retry_state)

    return wait


def _before_sleep_logging(retry_state: RetryCallState) -> None:
    """
    Logs information before retrying an operation.

    Args:
        retry_state: Current state of retry
    """
    logger.warning(
        (
            f"Retrying due to {retry_state.outcome.exception()!r}, "
            f"attempt: {retry_state.attempt_number}"
        )
    )


# curl_cffi errors are all network failures here: `browser_client` raises
# httpx.HTTPStatusError for bad statuses.
TRANSPORT_ERRORS = (httpx.RequestError, curl_requests.exceptions.RequestException)
HTTP_ERRORS = (httpx.HTTPError, curl_requests.exceptions.RequestException)


def _is_retryable(
    exception: Exception, additional_status_codes: list[int] | None = None
) -> bool:
    """
    Determines if an exception should trigger a retry.

    Args:
        exception: The exception to check
        additional_status_codes: Optional list of additional HTTP status codes
          to retry on

    Returns:
        True if the exception is retryable, False otherwise
    """
    if isinstance(exception, TRANSPORT_ERRORS):
        return True

    if isinstance(exception, httpx.HTTPStatusError):
        status = exception.response.status_code
        retryable_codes = {429}

        # Add server errors
        retryable_codes.update(list(range(500, 600)))

        # Add any additional status codes provided
        if additional_status_codes:
            retryable_codes.update(additional_status_codes)

        return status in retryable_codes
    return False


@retry_on_http_errors(additional_status_codes=[404])
def get_exchange_rate(
    *,
    to_currency: str = config.DEFAULT_CURRENCY,
    from_currency: str,
    exchange_date: datetime | None = None,
) -> Decimal | None:
    """
    Doc: https://github.com/fawazahmed0/exchange-api?tab=readme-ov-file
    """
    if from_currency == to_currency:
        return Decimal("1")

    if exchange_date is None:
        # some portals might not provide the posted date.
        exchange_date = utcnow_naive().date()

    exchange_date_str = exchange_date.strftime("%Y-%m-%d")
    from_currency = from_currency.lower()
    to_currency = to_currency.lower()
    url = EXCHANGE_RATE_API_URL.format(date=exchange_date_str, currency=to_currency)

    with http_client() as client:
        try:
            response = client.get(url)
        except (
            httpx.RequestError,
            httpx.HTTPStatusError,
        ) as exc:
            logger.warning(f"Failed to fetch exchange rate from {url}: {exc}")
            fallback_url = EXCHANGE_RATE_FALLBACK_API_URL.format(
                date=exchange_date_str, currency=to_currency
            )
            response = client.get(fallback_url)

    data = response.json()
    rate = data[to_currency].get(from_currency)
    if rate:
        return Decimal(str(rate))


def log_to_sentry(exception: Exception, service_name: str, tags=None) -> str | None:
    if tags is None:
        tags = {}

    tags.update({"service": service_name})

    if config.ENV == "dev":
        return None

    # A new scope keeps these tags off later, unrelated events.
    with sentry_sdk.new_scope() as scope:
        for tag_name, tag_value in tags.items():
            scope.set_tag(tag_name, tag_value)
        event_id = sentry_sdk.capture_exception(exception)

    # WARNING keeps this line out of Sentry issues (event_level=ERROR), so the
    # capture above stays the only issue for this exception.
    logger.warning(f"Exception captured in Sentry: {exception!r}, event_id: {event_id}")
    return event_id


def get_openai_schema(pydantic_model: Type[pydantic.BaseModel]) -> dict:
    """Convert Pydantic model to OpenAI structured output compatible schema"""
    schema = pydantic_model.model_json_schema()

    def add_additional_properties(obj):
        if isinstance(obj, dict):
            if obj.get("type") == "object":
                # According to OpenAI's guidelines,
                # additionalProperties must always be set to False in objects
                # https://platform.openai.com/docs/guides/structured-outputs?api-mode=chat&lang=curl&example=structured-data&type-restrictions=string-restrictions#additionalproperties-false-must-always-be-set-in-objects  #noqa: E501
                obj["additionalProperties"] = False
            for value in obj.values():
                add_additional_properties(value)
        elif isinstance(obj, list):
            for item in obj:
                add_additional_properties(item)

    add_additional_properties(schema)
    return schema


def add_missing_countries():
    """
    Add missing countries to the pycountry database.
    """

    class Country(NamedTuple):
        alpha_2: str
        alpha_3: str
        name: str
        numeric: str

    MISSING_COUNTRIES = [
        # Kosovo
        Country(alpha_2="XK", alpha_3="XXK", name="Kosovo", numeric="926"),
    ]
    all_country_codes = {country.alpha_2 for country in pycountry.countries}
    for country in MISSING_COUNTRIES:
        if country.alpha_2 in all_country_codes:
            continue
        pycountry.countries.add_entry(
            alpha_2=country.alpha_2,
            alpha_3=country.alpha_3,
            name=country.name,
            numeric=country.numeric,
        )


@lru_cache()
def get_iso2(name: str) -> str | None:
    """
    Convert a country/Subdivision name to its ISO 3166-1 alpha-2 code.
    Returns None if an exact match is not found.
    """
    # default value returned from country_converter
    # when the country code is not found
    NOT_FOUND = "not found"

    name = name.strip().lower()
    code = coco.convert(name, to="iso2")
    if code != NOT_FOUND:
        return code

    try:
        subdivision = pycountry.subdivisions.lookup(name)
    except LookupError:
        return None
    else:
        return subdivision.code
