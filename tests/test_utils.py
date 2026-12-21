import asyncio
import threading
from datetime import datetime
from decimal import Decimal
from http.server import BaseHTTPRequestHandler
from http.server import HTTPServer
from unittest import mock

import httpx
import pytest
from curl_cffi.requests import exceptions as curl_exceptions
from freezegun import freeze_time
from pydantic import BaseModel

from job_board import config
from job_board.utils import async_browser_client
from job_board.utils import browser_client
from job_board.utils import EXCHANGE_RATE_API_URL
from job_board.utils import EXCHANGE_RATE_FALLBACK_API_URL
from job_board.utils import get_exchange_rate
from job_board.utils import get_openai_schema
from job_board.utils import http_client
from job_board.utils import log_to_sentry
from job_board.utils import retry_on_http_errors


def test_retrying_with_errors(respx_mock):
    url = "https://example.com"

    @retry_on_http_errors()
    def foo():
        return httpx.get(url)

    respx_mock.get(url).mock(
        side_effect=[
            httpx.TimeoutException,  # http error retried.
            ValueError,  # non-http error re-raised.
        ]
    )
    with mock.patch("tenacity.nap.time.sleep") as mocked_sleep:
        with pytest.raises(ValueError):
            foo()

    mocked_sleep.assert_called_once()


def test_retrying_browser_client_timeouts():
    attempts = []

    @retry_on_http_errors()
    def foo():
        attempts.append(1)
        if len(attempts) == 1:
            raise curl_exceptions.Timeout("timed out")
        return "ok"

    with mock.patch("tenacity.nap.time.sleep"):
        assert foo() == "ok"

    assert len(attempts) == 2


@pytest.mark.parametrize(
    ("headers", "expected_wait"),
    [
        ({"Retry-After": "7"}, 7),
        ({"Retry-After": "3600"}, config.MAX_RETRY_AFTER_SECONDS),
        ({"Retry-After": "Wed, 21 Oct 2026 07:28:00 GMT"}, 1),
        ({}, 1),
    ],
)
def test_retrying_waits_for_retry_after(respx_mock, headers, expected_wait):
    url = "https://example.com"

    @retry_on_http_errors(max_attempts=2)
    def foo():
        with http_client() as client:
            return client.get(url)

    respx_mock.get(url).mock(
        side_effect=[
            httpx.Response(status_code=429, headers=headers),
            httpx.Response(status_code=200),
        ]
    )
    with mock.patch("tenacity.nap.time.sleep") as mocked_sleep:
        foo()

    mocked_sleep.assert_called_once_with(expected_wait)


today = datetime.today()


@freeze_time(today)
def test_get_exchange_rate(respx_mock):
    assert get_exchange_rate(
        from_currency="usd",
        to_currency="usd",
        exchange_date=today,
    ) == Decimal("1")

    today_str = today.strftime("%Y-%m-%d")
    valid_response = httpx.Response(
        status_code=200,
        json={
            "date": today_str,
            "usd": {
                "inr": 82.899,
            },
        },
    )
    error_response = httpx.Response(
        status_code=404,
        json={"error": "Not found"},
    )
    url = EXCHANGE_RATE_API_URL.format(
        date=today_str,
        currency="usd",
    )

    respx_mock.get(url).mock(return_value=valid_response)

    rate = get_exchange_rate(
        from_currency="inr",
        to_currency="usd",
        exchange_date=today,
    )
    assert rate == Decimal("82.899")

    # verify for the fallback URL
    respx_mock.get(url).mock(return_value=error_response)
    fallback_url = EXCHANGE_RATE_FALLBACK_API_URL.format(
        date=today_str,
        currency="usd",
    )
    respx_mock.get(fallback_url).mock(return_value=valid_response)

    rate = get_exchange_rate(
        from_currency="inr",
        to_currency="usd",
    )
    assert rate == Decimal("82.899")

    # verify retry on error
    respx_mock.get(url).mock(side_effect=[error_response, valid_response])
    respx_mock.get(fallback_url).mock(return_value=error_response)

    with mock.patch("tenacity.nap.time.sleep") as mocked_sleep:
        rate = get_exchange_rate(
            from_currency="inr",
            to_currency="usd",
        )

    mocked_sleep.assert_called_once()

    assert rate == Decimal("82.899")

    # rate not found
    respx_mock.get(url).mock(
        return_value=httpx.Response(
            status_code=200,
            json={
                "usd": {},
            },
        )
    )
    assert (
        get_exchange_rate(
            from_currency="inr",
            to_currency="usd",
            exchange_date=today,
        )
        is None
    )


def test_log_to_sentry(caplog):
    with mock.patch("job_board.utils.sentry_sdk") as mock_sentry_sdk:
        log_to_sentry(
            Exception("Test exception"),
            "webserver",
            tags={"key": "value"},
        )

    mock_sentry_sdk.capture_exception.assert_called_once()
    [record] = caplog.records
    assert record.levelname == "WARNING"

    with (
        mock.patch.object(config, "ENV", "dev"),
        mock.patch("job_board.utils.sentry_sdk") as mock_sentry_sdk,
    ):
        log_to_sentry(
            Exception("Test exception"),
            "scheduler",
            tags={"key": "value"},
        )

    mock_sentry_sdk.capture_exception.assert_not_called()


def test_get_openai_schema():
    class TestModel(BaseModel):
        title: str
        description: str | None = None
        tags: list[str] = []

    class ListTestModel(BaseModel):
        items: list[TestModel]

    schema = get_openai_schema(ListTestModel)

    expected_schema = {
        "$defs": {
            "TestModel": {
                "additionalProperties": False,
                "properties": {
                    "description": {
                        "anyOf": [{"type": "string"}, {"type": "null"}],
                        "default": None,
                        "title": "Description",
                    },
                    "tags": {
                        "default": [],
                        "items": {"type": "string"},
                        "title": "Tags",
                        "type": "array",
                    },
                    "title": {"title": "Title", "type": "string"},
                },
                "required": ["title"],
                "title": "TestModel",
                "type": "object",
            }
        },
        "additionalProperties": False,
        "properties": {
            "items": {
                "items": {"$ref": "#/$defs/TestModel"},
                "title": "Items",
                "type": "array",
            }
        },
        "required": ["items"],
        "title": "ListTestModel",
        "type": "object",
    }

    assert schema == expected_schema


@pytest.fixture
def local_server():
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # path is the status code to answer with, e.g. /410
            self.send_response(int(self.path.strip("/")))
            self.end_headers()
            self.wfile.write(b"hello")

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


def test_browser_client(local_server):
    with browser_client() as client:
        assert client.get(f"{local_server}/200").text == "hello"
        with pytest.raises(httpx.HTTPStatusError) as exc_info:
            client.get(f"{local_server}/410")

    assert exc_info.value.response.status_code == 410


def test_async_browser_client(local_server):
    async def fetch(path):
        async with async_browser_client() as client:
            return (await client.get(f"{local_server}{path}")).text

    assert asyncio.run(fetch("/200")) == "hello"
    with pytest.raises(httpx.HTTPStatusError) as exc_info:
        asyncio.run(fetch("/403"))
    assert exc_info.value.response.status_code == 403
