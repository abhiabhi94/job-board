import time
from datetime import datetime
from datetime import timezone
from decimal import Decimal
from unittest.mock import patch

import httpx
import pytest
from lxml import html

from job_board import config
from job_board.models import store_jobs
from job_board.portals import LinkedIn
from job_board.portals.linkedin import JOB_DETAIL_URL
from job_board.portals.linkedin import Parser

JOB_DETAIL_URL_RE = JOB_DETAIL_URL.format(job_id=r"(?P<job_id>\d+)")
COMPENSATION_HTML = (
    '<div class="compensation__salary-range">'
    '<div class="salary compensation__salary">{}</div></div>'
)


@pytest.fixture
def job_page(load_response):
    def _job_page(compensation: str | None = None) -> str:
        compensation_html = ""
        if compensation is not None:
            compensation_html = COMPENSATION_HTML.format(compensation)
        return load_response("linkedin-job.html").replace(
            "$COMPENSATION", compensation_html
        )

    return _job_page


@pytest.fixture
def parser(load_response):
    (item, _) = LinkedIn().get_items([load_response("linkedin-page-1.html")])
    return Parser(item=item, api_data_format="html")


def test_fetch_jobs(load_response, job_page, respx_mock, db_session):
    portal = LinkedIn()
    portal.parser_class.validate_recency = lambda x: True  # bypass recency check
    detail_page_mocker = respx_mock.get(url__regex=JOB_DETAIL_URL_RE).mock(
        return_value=httpx.Response(status_code=200, text=job_page())
    )

    def mock_list_pages():
        return respx_mock.get(portal.url).mock(
            side_effect=[
                httpx.Response(
                    status_code=200, text=load_response("linkedin-page-1.html")
                ),
                httpx.Response(
                    status_code=200, text=load_response("linkedin-page-2.html")
                ),
                httpx.Response(status_code=200, text=""),
            ]
        )

    list_page_mocker = mock_list_pages()
    jobs = portal.fetch_jobs()

    assert [dict(call.request.url.params) for call in list_page_mocker.calls] == [
        {
            "keywords": "software engineer",
            "location": "Worldwide",
            "f_WT": "2",
            "f_TPR": "r86400",
            "sortBy": "DD",
            "start": start,
        }
        for start in ("0", "10", "20")
    ]
    user_agents = {
        call.request.headers["User-Agent"]
        for call in [*list_page_mocker.calls, *detail_page_mocker.calls]
    }
    assert user_agents == {config.BROWSER_USER_AGENT}
    # the job listed on both the pages is fetched only once.
    assert [job.link for job in jobs] == [
        "https://www.linkedin.com/jobs/view/4489642255",
        "https://www.linkedin.com/jobs/view/4489642256",
        "https://www.linkedin.com/jobs/view/4489642257",
    ]
    assert detail_page_mocker.calls.call_count == 3

    job = jobs[0]
    assert job.title == "Senior Software Engineer - Python/MongoDB"
    assert job.company_name == "Canonical"
    assert job.description == "We're enabling high-performing MongoDB deployments."
    assert job.posted_on == datetime(year=2026, month=12, day=2, tzinfo=timezone.utc)
    assert job.min_salary is None
    assert job.max_salary is None
    assert job.is_remote is True
    assert job.locations == ["AE"]
    assert job.tags == []
    assert "urn:li:jobPosting:4489642255" in job.payload

    store_jobs(jobs)
    mock_list_pages()

    assert portal.fetch_jobs() == []
    # no new detail pages should be fetched
    assert detail_page_mocker.calls.call_count == 3


def test_fetch_jobs_stops_at_max_pages(load_response, respx_mock):
    portal = LinkedIn()
    list_page_mocker = respx_mock.get(portal.url).mock(
        return_value=httpx.Response(
            status_code=200, text=load_response("linkedin-page-1.html")
        )
    )

    with patch.object(config, "LINKEDIN_MAX_PAGES", 2):
        pages = portal.make_request()

    assert len(pages) == 2
    assert list_page_mocker.calls.call_count == 2


def test_rate_limited_requests_are_retried(load_response, respx_mock):
    portal = LinkedIn()
    respx_mock.get(portal.url).mock(
        side_effect=[
            httpx.Response(status_code=429),
            httpx.Response(status_code=200, text=load_response("linkedin-page-1.html")),
            httpx.Response(status_code=200, text=""),
        ]
    )

    with patch.object(time, "sleep") as mocked_sleep:
        pages = portal.make_request()

    assert len(pages) == 1
    mocked_sleep.assert_called_once()


def test_job_no_longer_available(parser, respx_mock):
    respx_mock.get(url__regex=JOB_DETAIL_URL_RE).mock(
        return_value=httpx.Response(status_code=404)
    )

    job = parser.get_job()

    assert job.description == ""
    assert job.min_salary is None
    assert job.max_salary is None
    assert job.extra_info is None


def test_job_detail_request_fails(parser, respx_mock):
    respx_mock.get(url__regex=JOB_DETAIL_URL_RE).mock(
        return_value=httpx.Response(status_code=403)
    )

    with pytest.raises(httpx.HTTPStatusError):
        parser.get_job()


def test_get_job_id_with_unsupported_urn(parser):
    (card,) = parser.item.cssselect("[data-entity-urn]")
    card.set("data-entity-urn", "urn:li:fsd_jobPosting:abc")

    with pytest.raises(ValueError, match="Unsupported job urn"):
        parser.get_job_id()


def test_get_title_when_missing(parser):
    (title_element,) = parser.item.cssselect(".base-search-card__title")
    title_element.drop_tree()

    with pytest.raises(ValueError, match="No title found"):
        parser.get_title()


def test_get_description_when_missing(parser):
    parser.extra_info = html.fromstring("<div>Sign in to view this job</div>")

    assert parser.get_description() == ""


@pytest.mark.parametrize(
    ("compensation, min_salary, max_salary"),
    [
        ("$120,000.00/yr - $150,000.00/yr", Decimal("120000"), Decimal("150000")),
        ("$50.00/hr - $60.00/hr", None, None),
        ("Competitive/yr", None, None),
        (None, None, None),
    ],
)
def test_get_salary_range(compensation, min_salary, max_salary, parser, job_page):
    parser.extra_info = html.fromstring(job_page(compensation))

    salary_range = parser.get_salary_range()

    assert salary_range.min_salary.amount == min_salary
    assert salary_range.max_salary.amount == max_salary


@pytest.mark.parametrize(
    ("location, expected_locations"),
    [
        ("Dubai, Dubai, United Arab Emirates", ["AE"]),
        ("India", ["IN"]),
        ("Reston, VA", ["US-VA"]),
        ("London, UK", ["GB"]),
        ("Somewhere, ZZ", []),
        ("EMEA", []),
    ],
)
def test_get_locations(location, expected_locations, parser):
    (location_element,) = parser.item.cssselect(".job-search-card__location")
    location_element.text = location

    assert parser.get_locations() == expected_locations


def test_get_locations_when_missing(parser):
    (location_element,) = parser.item.cssselect(".job-search-card__location")
    location_element.drop_tree()

    assert parser.get_locations() == []
