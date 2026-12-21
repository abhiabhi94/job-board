import asyncio
import re
import time
from datetime import datetime
from datetime import timezone
from unittest.mock import patch

import httpx
import pytest

from job_board import config
from job_board.models import store_jobs
from job_board.portals import wellfound as wellfound_module
from job_board.portals.parser import Job
from job_board.portals.wellfound import Wellfound
from job_board.utils import EXCHANGE_RATE_API_URL


@pytest.fixture
def wellfound():
    portal = Wellfound()
    return portal


WELLFOUND_DETAIL_PAGE_RE = re.compile(r"https://wellfound\.com/jobs/.*")
WELLFOUND_LIST_PAGE_RE = re.compile(r"https://wellfound\.com/role/r/.*")
JOB_LINK = "https://wellfound.com/jobs/12345"


def test_fetch_jobs(
    wellfound,
    load_response,
    respx_mock,
    db_session,
):
    exchange_rate_url_pattern = re.compile(
        EXCHANGE_RATE_API_URL.format(currency="usd", date=r"\d{4}-\d{2}-\d{2}"),
        flags=re.IGNORECASE,
    )
    respx_mock.get(exchange_rate_url_pattern).mock(
        return_value=httpx.Response(
            status_code=200,
            json={
                "usd": {
                    "inr": 0.012,
                }
            },
        )
    )
    detail_page_mocker = respx_mock.get(WELLFOUND_DETAIL_PAGE_RE).mock(
        return_value=httpx.Response(
            status_code=200, text=load_response("wellfound-detail-page.html")
        )
    )

    page_1 = load_response("wellfound-page-1.html")
    page_2 = load_response("wellfound-page-2.html")

    def mock_list_pages():
        return respx_mock.get(WELLFOUND_LIST_PAGE_RE).mock(
            side_effect=[
                httpx.Response(status_code=200, text=page_1),
                httpx.Response(status_code=403),
                httpx.Response(status_code=200, text=page_2),
            ]
        )

    mock_list_pages()
    with patch.object(asyncio, "sleep") as mocked_sleep:
        wellfound.parser_class.validate_recency = lambda x: True  # bypass recency check
        jobs = wellfound.fetch_jobs()

    mocked_sleep.assert_called_once()
    # once each for every link
    assert detail_page_mocker.calls.call_count == len(jobs)

    assert len(jobs) == 52
    # just pick any one job from the list
    # each of them will have the same structure
    job = jobs[0]

    assert isinstance(job, Job)
    assert job.title == "Python Developer"
    assert job.description.startswith("<p>Founding Software Engineer")
    assert job.link == "https://wellfound.com/jobs/2747178-python-developer"
    assert job.min_salary is None
    assert job.max_salary is None
    assert job.posted_on == datetime(
        year=2023, month=7, day=26, hour=9, minute=46, second=39, tzinfo=timezone.utc
    )
    assert job.tags == []
    assert job.locations == ["US"]
    assert job.is_remote is True
    assert job.company_name == "One Frequency"

    # now try to fetch jobs again, it should return an empty list
    # because the portal has already fetched all jobs
    # and there are no new jobs available
    store_jobs(jobs)
    mock_list_pages()
    with patch.object(asyncio, "sleep") as mocked_sleep:
        wellfound.parser_class.validate_recency = lambda x: True  # bypass recency check
        assert wellfound.fetch_jobs() == []

    mocked_sleep.assert_called_once()
    # no new detail pages should be fetched
    assert detail_page_mocker.calls.call_count == 52


def test_fetch_jobs_when_blocked(wellfound, respx_mock):
    respx_mock.get(WELLFOUND_LIST_PAGE_RE).mock(
        return_value=httpx.Response(status_code=403)
    )

    with (
        pytest.raises(httpx.HTTPStatusError) as excinfo,
        patch.object(asyncio, "sleep") as async_sleep_mock,
    ):
        wellfound.fetch_jobs()

    assert async_sleep_mock.call_count == 9
    assert excinfo.value.response.status_code == 403


def test_get_locations(respx_mock):
    parser = Wellfound.parser_class(item={}, api_data_format="html")
    parser.get_link = lambda: JOB_LINK
    respx_mock.get(JOB_LINK).mock(return_value=httpx.Response(status_code=410))

    assert parser.get_locations() == []

    parser = Wellfound.parser_class(item={}, api_data_format="html")
    parser.get_link = lambda: JOB_LINK
    respx_mock.get(JOB_LINK).mock(return_value=httpx.Response(status_code=403))

    with (
        pytest.raises(httpx.HTTPStatusError),
        patch.object(time, "sleep") as mocked_sleep,
    ):
        parser.get_locations()

    mocked_sleep.assert_called()


def test_get_company_name_when_job_unavailable(respx_mock):
    parser = Wellfound.parser_class(item={}, api_data_format="html")
    parser.get_link = lambda: JOB_LINK
    respx_mock.get(JOB_LINK).mock(return_value=httpx.Response(status_code=410))

    assert parser.get_company_name() is None
    assert parser.get_description() is None


@pytest.mark.parametrize("status_code", [404, 410])
def test_fetch_jobs_skips_removed_jobs(wellfound, respx_mock, monkeypatch, status_code):
    item = {
        "id": "12345",
        "slug": "gone",
        "title": "Removed Job",
        "liveStartAt": int(time.time()),
        "remote": True,
        "compensation": None,
    }
    monkeypatch.setattr(wellfound, "make_request", lambda: [])
    monkeypatch.setattr(wellfound, "get_items", lambda data: [item])
    monkeypatch.setattr(wellfound, "filter_items", lambda items: items)
    respx_mock.get("https://wellfound.com/jobs/12345-gone").mock(
        return_value=httpx.Response(status_code=status_code)
    )

    assert wellfound.fetch_jobs() == []


def test_requests_go_through_wellfound_proxy(wellfound, monkeypatch):
    proxies = []

    class FakeClient:
        def __init__(self, proxy=None):
            proxies.append(proxy)

        def __enter__(self):
            return self

        def __exit__(self, *exc_info):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc_info):
            pass

        def get(self, url):
            return httpx.Response(200, text="detail")

    class FakeAsyncClient(FakeClient):
        async def get(self, url):
            return httpx.Response(200, text="list")

    monkeypatch.setattr(config, "WELLFOUND_PROXY", "socks5h://127.0.0.1:40000")
    monkeypatch.setattr(wellfound_module, "browser_client", FakeClient)
    monkeypatch.setattr(wellfound_module, "async_browser_client", FakeAsyncClient)
    parser = Wellfound.parser_class(
        item={"id": "1", "slug": "a"}, api_data_format="json"
    )

    assert parser._get_extra_info() == "detail"
    assert asyncio.run(wellfound._make_request("https://wellfound.com/x")) == "list"
    assert proxies == ["socks5h://127.0.0.1:40000"] * 2
