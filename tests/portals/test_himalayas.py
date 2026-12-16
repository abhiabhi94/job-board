import json
import re
from datetime import datetime
from datetime import timedelta
from datetime import timezone
from unittest.mock import patch

import httpx
import pytest

from job_board import config
from job_board.portals import Himalayas
from job_board.portals.parser import Job
from job_board.utils import EXCHANGE_RATE_API_URL


@pytest.fixture
def exchange_rate_mock(respx_mock):
    exchange_rate_url_pattern = re.compile(
        EXCHANGE_RATE_API_URL.format(currency="usd", date=r"\d{4}-\d{2}-\d{2}"),
        flags=re.IGNORECASE,
    )
    respx_mock.get(exchange_rate_url_pattern).mock(
        return_value=httpx.Response(
            status_code=200,
            json={"usd": {"inr": 0.012, "cad": 0.015}},
        )
    )


@pytest.fixture
def himalayas_pages(load_response):
    page_1 = json.loads(
        load_response("himalayas-page-1.json").replace('"${total_jobs}"', "40")
    )
    page_1["nextCursor"] = "cursor-2"
    page_2 = json.loads(load_response("himalayas-page-2.json"))
    return page_1, page_2


def test_fetch_jobs(respx_mock, exchange_rate_mock, himalayas_pages, db_session):
    page_1, page_2 = himalayas_pages
    portal = Himalayas()
    route = respx_mock.get(portal.url).mock(
        side_effect=[
            httpx.Response(status_code=200, json=page_1),
            httpx.Response(status_code=429, headers={"Retry-After": "3"}),
            httpx.Response(status_code=200, json=page_2),
        ]
    )

    with (
        patch("tenacity.nap.time.sleep") as mocked_sleep,
        patch.object(config, "HIMALAYAS_API_KEY", "secret-key"),
        # so that tests don't fail in future due to the date check.
        patch.object(
            portal.parser_class, "validate_recency", lambda x, cutoff_date=None: True
        ),
    ):
        jobs = portal.fetch_jobs()

    mocked_sleep.assert_called_once_with(3)
    first_request, _, last_request = [call.request for call in route.calls]
    assert first_request.url.params.get("cursor") is None
    assert last_request.url.params["cursor"] == "cursor-2"
    assert first_request.headers["Authorization"] == "Bearer secret-key"

    assert len(jobs) == 40
    job = jobs[0]
    assert isinstance(job, Job)
    assert job.title == "Data Analyst (Punjabi Speaker)"
    assert (
        job.link
        == "https://himalayas.app/companies/peroptyx/jobs/data-analyst-punjabi-speaker"
    )
    assert job.max_salary is None
    assert job.min_salary is None
    assert job.posted_on == datetime(
        year=2025, month=6, day=10, hour=8, minute=30, second=27, tzinfo=timezone.utc
    )
    assert job.tags == ["data", "analyst", "data science"]
    assert job.locations == ["IN"]
    assert job.is_remote is False
    assert job.description is not None


def test_fetch_jobs_without_api_key(
    respx_mock, exchange_rate_mock, himalayas_pages, db_session
):
    _, page_2 = himalayas_pages
    portal = Himalayas()
    route = respx_mock.get(portal.url).mock(
        return_value=httpx.Response(status_code=200, json=page_2)
    )

    with (
        patch.object(config, "HIMALAYAS_API_KEY", None),
        patch.object(
            portal.parser_class, "validate_recency", lambda x, cutoff_date=None: True
        ),
    ):
        portal.fetch_jobs()

    assert "Authorization" not in route.calls.last.request.headers


def test_fetch_jobs_stops_at_cutoff(
    respx_mock, exchange_rate_mock, himalayas_pages, db_session
):
    page_1, page_2 = himalayas_pages
    portal = Himalayas(last_run_at=datetime.now(tz=timezone.utc) + timedelta(days=1))
    route = respx_mock.get(portal.url).mock(
        side_effect=[
            httpx.Response(status_code=200, json=page_1),
            httpx.Response(status_code=200, json=page_2),
        ]
    )
    original_validate_recency = portal.parser_class.validate_recency

    def mock_validate_recency(self, cutoff_date=None):
        if cutoff_date is None:
            # case where validate_recency is used outside, when filtering items
            return True
        return original_validate_recency(self, cutoff_date=cutoff_date)

    with patch.object(portal.parser_class, "validate_recency", mock_validate_recency):
        jobs = portal.fetch_jobs()

    assert route.call_count == 1
    assert len(jobs) == 20
