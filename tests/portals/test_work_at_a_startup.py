import json
import re
from datetime import datetime
from datetime import timezone
from decimal import Decimal

import httpx
import pytest
from freezegun import freeze_time

from job_board import config
from job_board.portals import WorkAtAStartup
from job_board.portals.parser import Job
from job_board.portals.work_at_a_startup import ALGOLIA_URL
from job_board.portals.work_at_a_startup import COMPANIES_URL
from job_board.portals.work_at_a_startup import WorkAtAStartupError

JOB_URL_RE = re.compile(r"https://www\.workatastartup\.com/jobs/\d+")
SEARCH_URL = ALGOLIA_URL.format(app="45bwzj1sgc")


@pytest.fixture
def companies_page(load_response):
    return load_response("work-at-a-startup-companies.html")


@pytest.fixture
def search_pages(load_response):
    return [
        load_response("work-at-a-startup-algolia-page-1.json"),
        load_response("work-at-a-startup-algolia-page-2.json"),
    ]


@pytest.fixture
def parser(search_pages):
    portal = WorkAtAStartup()
    (page,) = json.loads(search_pages[0])["results"]
    (item, *_) = portal.get_items([page])
    return portal.parser_class(item=item, api_data_format=portal.api_data_format)


def test_fetch_jobs(
    companies_page, search_pages, load_response, respx_mock, db_session, monkeypatch
):
    monkeypatch.setattr(config, "WORK_AT_A_STARTUP_COOKIE", "sso-key")
    portal = WorkAtAStartup()
    companies_mocker = respx_mock.get(COMPANIES_URL).mock(
        return_value=httpx.Response(status_code=200, text=companies_page)
    )
    search_mocker = respx_mock.post(SEARCH_URL).mock(
        side_effect=[
            httpx.Response(status_code=200, text=page) for page in search_pages
        ]
    )
    detail_page_mocker = respx_mock.get(url__regex=JOB_URL_RE).mock(
        return_value=httpx.Response(
            status_code=200, text=load_response("work-at-a-startup-job.html")
        )
    )

    with freeze_time(datetime(2026, 12, 17, tzinfo=timezone.utc)):
        jobs = portal.fetch_jobs()

    assert companies_mocker.calls.last.request.headers["Cookie"] == "_sso.key=sso-key"
    requests = [json.loads(call.request.content) for call in search_mocker.calls]
    assert [request["apiKey"] for request in requests] == ["logged-in-search-key"] * 2
    assert ["page=0" in request["requests"][0]["params"] for request in requests] == [
        True,
        False,
    ]
    assert detail_page_mocker.call_count == 4
    assert len(jobs) == 4
    job = jobs[0]
    assert isinstance(job, Job)
    assert job.link == "https://www.workatastartup.com/jobs/131124"
    assert job.title == "Senior Software Engineer, Billing & Accounts"
    assert job.company_name == "AssemblyAI"
    assert job.posted_on == datetime(2026, 12, 16, 15, 16, 52, 273000, timezone.utc)
    assert job.is_remote is True
    assert job.description
    assert job.tags == ["python", "postgresql"]
    assert job.locations == ["US"]
    # the salary is from the job page.
    assert job.min_salary == Decimal("140000")
    assert job.max_salary == Decimal("220000")


def test_logged_out(respx_mock):
    respx_mock.get(COMPANIES_URL).mock(
        return_value=httpx.Response(
            status_code=200,
            text='<script>window.AlgoliaOpts = {"app":"45BWZJ1SGC","key":"k",'
            '"tag_filters":"(none)"};</script>',
        )
    )

    with pytest.raises(WorkAtAStartupError, match="Not logged in"):
        WorkAtAStartup().make_request()


def test_logged_out_redirect(respx_mock):
    respx_mock.get(COMPANIES_URL).mock(
        return_value=httpx.Response(
            status_code=302, headers={"Location": "https://www.workatastartup.com/"}
        )
    )

    with pytest.raises(WorkAtAStartupError, match="Not logged in"):
        WorkAtAStartup().make_request()


def test_companies_page_fails(respx_mock):
    respx_mock.get(COMPANIES_URL).mock(return_value=httpx.Response(status_code=403))

    with pytest.raises(httpx.HTTPStatusError):
        WorkAtAStartup().make_request()


def test_no_search_key(respx_mock):
    respx_mock.get(COMPANIES_URL).mock(
        return_value=httpx.Response(status_code=200, text="<html></html>")
    )

    with pytest.raises(WorkAtAStartupError, match="No Algolia search key"):
        WorkAtAStartup().make_request()


def test_job_no_longer_available(parser, respx_mock):
    respx_mock.get(url__regex=JOB_URL_RE).mock(
        return_value=httpx.Response(status_code=404)
    )

    salary_range = parser.get_salary_range()

    assert salary_range.min_salary.amount is None
    assert salary_range.max_salary.amount is None


def test_job_detail_request_fails(parser, respx_mock):
    respx_mock.get(url__regex=JOB_URL_RE).mock(
        return_value=httpx.Response(status_code=403)
    )

    with pytest.raises(httpx.HTTPStatusError):
        parser.get_salary_range()


def test_job_page_without_data(parser, respx_mock):
    respx_mock.get(url__regex=JOB_URL_RE).mock(
        return_value=httpx.Response(status_code=200, text="<html></html>")
    )

    with pytest.raises(WorkAtAStartupError, match="found 0"):
        parser.get_salary_range()


@pytest.mark.parametrize(
    [
        "locations",
        "expected_locations",
    ],
    [
        (["New York, NY, USA", "New York, NY, US"], ["US"]),
        (["San Francisco, CA, USA"], ["US"]),
        (["San Francisco, CA, US"], ["US"]),
        (["San Francisco"], []),
        (["DL, IN"], ["IN"]),
        (["US", "GB"], ["GB", "US"]),
        # TODO: someday FIXME as well.
        (["Remote - UK or Europe"], []),
    ],
)
def test_parse_locations(locations, expected_locations):
    Parser = WorkAtAStartup.parser_class
    assert Parser.parse_locations(locations) == expected_locations
