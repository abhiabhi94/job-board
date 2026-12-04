import re
from datetime import date

import httpx
import pytest
from lxml import html
from lxml import objectify

from job_board.portals import PythonDotOrg


def test_fetch_jobs(
    respx_mock,
    load_response,
    db_session,
    monkeypatch,
):
    sample_rss_feed = load_response("python_dot_org.rss")
    sample_jobs_html = load_response("python_sample_job.html")

    respx_mock.get(PythonDotOrg.url).mock(
        return_value=httpx.Response(text=sample_rss_feed, status_code=200)
    )

    respx_mock.get(PythonDotOrg.jobs_url).mock(
        return_value=httpx.Response(text=sample_jobs_html, status_code=200)
    )
    detail_page_re = re.compile(
        r"https://www.python.org/jobs/\d+/",
    )
    respx_mock.get(detail_page_re).mock(
        return_value=httpx.Response(text=sample_jobs_html, status_code=200)
    )

    portal = PythonDotOrg()
    monkeypatch.setattr(portal.parser_class, "validate_recency", lambda x: True)
    jobs = portal.fetch_jobs()
    assert len(jobs) == 20
    job = jobs[0]

    assert job.title == "Senior Full-stack Developer (Python, React, Elixir), Lemon.io"
    assert job.link == "https://www.python.org/jobs/7831/"
    assert job.description is not None
    assert job.min_salary is None
    assert job.max_salary is None
    assert job.posted_on.date() == date(day=19, month=6, year=2025)
    assert job.tags == ["python", "cloud"]
    assert job.is_remote is False
    assert job.locations == ["US-UT", "US"]
    assert job.company_name == "Confidential"


@pytest.mark.parametrize(
    "locations, expected_iso_codes",
    [
        ("USA, Canada", ["US", "CA"]),
        ("New York", ["US-NY"]),
        ("Remote", []),
    ],
)
def test_parse_locations(locations, expected_iso_codes):
    Parser = PythonDotOrg.parser_class
    iso_codes = Parser.parse_locations(locations)
    assert iso_codes == expected_iso_codes


@pytest.mark.parametrize(
    "detail_page, expected_company_name",
    [
        ("something", None),
    ],
)
def test_parse_company_name(detail_page, expected_company_name):
    Parser = PythonDotOrg.parser_class
    detail_page = html.fromstring(detail_page)
    company_name = Parser._get_company_name(detail_page)
    assert company_name == expected_company_name


def test_removed_listing_is_not_recent(respx_mock):
    link = "https://www.python.org/jobs/8131/"
    respx_mock.get(link).mock(return_value=httpx.Response(status_code=404))
    item = objectify.fromstring(f"<item><link>{link}</link></item>")
    parser = PythonDotOrg.parser_class(item=item, api_data_format="xml")

    assert parser.validate_recency() is False
    assert parser.get_posted_on() is None


def test_detail_page_server_error_is_raised(respx_mock):
    link = "https://www.python.org/jobs/8131/"
    respx_mock.get(link).mock(return_value=httpx.Response(status_code=500))
    item = objectify.fromstring(f"<item><link>{link}</link></item>")
    parser = PythonDotOrg.parser_class(item=item, api_data_format="xml")

    with pytest.raises(httpx.HTTPStatusError):
        parser.validate_recency()


def test_old_listing_is_not_recent(respx_mock, load_response):
    link = "https://www.python.org/jobs/7831/"
    respx_mock.get(link).mock(
        return_value=httpx.Response(
            text=load_response("python_sample_job.html"), status_code=200
        )
    )
    item = objectify.fromstring(f"<item><link>{link}</link></item>")
    parser = PythonDotOrg.parser_class(item=item, api_data_format="xml")

    assert parser.validate_recency() is False
