from unittest import mock

import httpx
import pytest

from job_board import config
from job_board.secret_manager import fetch_secrets
from job_board.secret_manager import SECRETS_API_URL

SECRET_URL = SECRETS_API_URL.format(name="job-board")


def test_fetch_secrets(respx_mock):
    route = respx_mock.get(SECRET_URL, params={"region": "blr1"}).respond(
        json={
            "secret": "job-board",
            "region": "blr1",
            "version": 2,
            "values": {"DATABASE_URL": "postgresql://prod"},
        }
    )

    secrets = fetch_secrets(token="dop_v1_token", name="job-board", region="blr1")

    assert secrets == {"DATABASE_URL": "postgresql://prod"}
    assert route.calls.last.request.headers["Authorization"] == "Bearer dop_v1_token"


@pytest.mark.parametrize(
    "first_response",
    [
        httpx.Response(500),
        httpx.Response(429),
        httpx.ConnectError("connection refused"),
    ],
)
def test_fetch_secrets_retries_transient_errors(respx_mock, first_response):
    respx_mock.get(SECRET_URL).mock(
        side_effect=[first_response, httpx.Response(200, json={"values": {"A": "1"}})]
    )

    with mock.patch("tenacity.nap.time.sleep") as mocked_sleep:
        secrets = fetch_secrets(token="token", name="job-board", region="blr1")

    assert secrets == {"A": "1"}
    mocked_sleep.assert_called_once()


def test_fetch_secrets_does_not_retry_client_errors(respx_mock):
    route = respx_mock.get(SECRET_URL).respond(403)

    with pytest.raises(httpx.HTTPStatusError):
        fetch_secrets(token="token", name="job-board", region="blr1")

    assert route.call_count == 1


def test_fetch_secrets_rejects_unexpected_response(respx_mock):
    respx_mock.get(SECRET_URL).respond(json={"secret": {"DATABASE_URL": "x"}})

    with pytest.raises(RuntimeError, match=r"fields: \['secret'\]"):
        fetch_secrets(token="token", name="job-board", region="blr1")


@pytest.fixture
def credentials_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(tmp_path))
    return tmp_path


def test_load_secrets_without_credentials_directory(monkeypatch):
    monkeypatch.delenv("CREDENTIALS_DIRECTORY", raising=False)

    assert config.load_secrets() is None


def test_load_secrets_without_token_credential(credentials_dir):
    with pytest.raises(RuntimeError, match="'do_secrets_token' is missing"):
        config.load_secrets()


def test_load_secrets(credentials_dir):
    (credentials_dir / "do_secrets_token").write_text("dop_v1_token\n")
    secrets = {"DATABASE_URL": "postgresql://prod"}

    with mock.patch.object(config, "fetch_secrets", return_value=secrets) as fetch:
        assert config.load_secrets() == secrets

    fetch.assert_called_once_with(
        token="dop_v1_token",
        name=config.DO_SECRET_NAME,
        region=config.DO_SECRET_REGION,
    )


def test_load_secrets_requires_database_url(credentials_dir):
    (credentials_dir / "do_secrets_token").write_text("token")

    with (
        mock.patch.object(config, "fetch_secrets", return_value={"A": "1"}),
        pytest.raises(RuntimeError, match="missing \\['DATABASE_URL'\\]"),
    ):
        config.load_secrets()


def test_get_secret_uses_only_secrets_manager(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "from-env")
    monkeypatch.setenv("SENTRY_DSN", "from-env")
    monkeypatch.setattr(config, "_secrets", {"OPENAI_API_KEY": "from-manager"})

    assert config.get_secret("OPENAI_API_KEY") == "from-manager"
    assert config.get_secret("SENTRY_DSN") is None


def test_get_secret_falls_back_to_env(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "from-env")
    monkeypatch.setattr(config, "_secrets", None)

    assert config.get_secret("OPENAI_API_KEY") == "from-env"


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("postgresql+psycopg2://u:p@host/db", "postgresql://u:p@host/db"),
        ("postgresql://u:p@host/db", "postgresql://u:p@host/db"),
        (None, None),
    ],
)
def test_without_psycopg2_driver(url, expected):
    assert config.without_psycopg2_driver(url) == expected
