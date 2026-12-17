from datetime import timedelta
from decimal import Decimal
from typing import NamedTuple
from unittest.mock import patch

import pytest
from flask import template_rendered
from freezegun import freeze_time

from job_board import config
from job_board.models import store_jobs
from job_board.portals import PORTALS
from job_board.portals.parser import Job as JobListing
from job_board.utils import utcnow_naive
from job_board.views import API_PER_PAGE
from job_board.views import (
    app as flask_app,
)
from job_board.views import AVAILABLE_TAGS
from job_board.views import location_name
from job_board.views import parse_bool
from job_board.views import VIEWS_PER_PAGE

now = utcnow_naive()


@pytest.fixture
def app():
    flask_app.config["TESTING"] = True
    yield flask_app


@pytest.fixture
def client(app):
    with app.test_client() as client:
        yield client


@pytest.fixture
def captured_templates(app):
    """Doc: https://flask.palletsprojects.com/en/stable/signals/#subscribing-to-signals"""

    class TemplateContent(NamedTuple):
        template: str
        context: dict

    recorded = []

    def record(sender, template, context, **extra):
        recorded.append(TemplateContent(template=template, context=context))

    template_rendered.connect(record, app)
    try:
        # TODO: return a named tuple or similar for
        # better structure of template and context
        yield recorded
    finally:
        template_rendered.disconnect(record, app)


def test_get_jobs(db_session, client, captured_templates):
    with freeze_time(now):
        response = client.get("/")

    assert response.status_code == 200
    assert len(captured_templates) == 1
    template, context = captured_templates[0]
    assert template.name == "jobs/index.html"
    assert context["jobs"] == []
    assert context["page"] == 1
    assert context["available_tags"] == AVAILABLE_TAGS
    assert context["per_page"] == VIEWS_PER_PAGE
    assert context["current_filters"] == {
        "min_salary": Decimal("20000"),
        "include_without_salary": False,
        "tags": [],
        "is_remote": True,
        "posted_on": now - timedelta(days=config.JOB_AGE_LIMIT_DAYS),
        "sort": "posted_on_desc",
        "location": None,
        "posted_within_days": None,
        "portals": [],
    }
    assert context["posted_within_options"][0] == {
        "days": 1,
        "posted_on": (now - timedelta(days=1))
        .replace(minute=0, second=0, microsecond=0)
        .isoformat(timespec="minutes"),
    }
    # remove the get_url method from pagination
    # as it is not needed in the test
    context["pagination"].pop("get_url")
    assert context["pagination"] == {
        "page": 1,
        "per_page": VIEWS_PER_PAGE,
        "total_pages": 0,
        "total_jobs": 0,
        "has_prev": False,
        "has_next": False,
    }


@patch("job_board.views.VIEWS_PER_PAGE", new=1)
@freeze_time(now)
def test_get_jobs_with_filters(db_session, client, captured_templates):
    store_jobs(
        [
            JobListing(
                link="https://example.com/job1",
                title="Job 1",
                min_salary=30000,
                is_remote=True,
                posted_on=now - timedelta(days=10),
                description="A job description",
                tags=["python", "remote"],
                payload="some data",
                company_name="Test Company",
            ),
            JobListing(
                link="https://example.com/job2",
                title="Job 2",
                min_salary=25000,
                is_remote=True,
                posted_on=now - timedelta(days=20),
                description="Another job description",
                tags=["python"],
                payload="some data",
                company_name="Test Company",
            ),
            JobListing(
                link="https://example.com/job3",
                title="Job 3",
                min_salary=None,
                is_remote=True,
                posted_on=now - timedelta(days=5),
                description="A third job description",
                tags=["developer"],
                payload="some data",
                company_name="Test Company",
            ),
        ]
    )

    # all jobs
    response = client.get(
        "/",
        query_string={
            "min_salary": 20000,
            "include_without_salary": True,
        },
    )

    assert response.status_code == 200
    context = captured_templates[-1].context
    assert len(context["jobs"]) == 1
    assert context["pagination"]["total_jobs"] == 3
    assert context["pagination"]["total_pages"] == 3

    # all but one without salary
    response = client.get(
        "/",
        query_string={
            "min_salary": 20000,
            "include_without_salary": False,
            "tags": ["python", "remote"],
            "is_remote": True,
        },
    )

    assert response.status_code == 200
    context = captured_templates[-1].context
    assert len(context["jobs"]) == 1
    pagination = context["pagination"]
    assert pagination["total_jobs"] == 2
    assert pagination["total_pages"] == 2
    assert pagination["has_next"] is True
    assert pagination["has_prev"] is False

    # filters are preserved across pagination
    response = client.get(
        "/",
        query_string={
            "min_salary": 20000,
            "tags": ["python", "remote"],
            "is_remote": True,
            "page": 2,
        },
    )

    assert response.status_code == 200
    context = captured_templates[-1].context
    assert len(context["jobs"]) == 1
    pagination = context["pagination"]
    assert pagination["total_jobs"] == 2
    assert pagination["total_pages"] == 2
    assert pagination["has_next"] is False
    assert pagination["has_prev"] is True
    assert pagination["page"] == 2
    filters = context["current_filters"]
    assert filters["min_salary"] == 20000
    assert filters["include_without_salary"] is False
    assert filters["tags"] == ["python", "remote"]
    assert filters["is_remote"] is True
    assert filters["sort"] == "posted_on_desc"

    # now test the pagination URL and verify whether
    # filters are preserved across pagination.
    url = pagination["get_url"](pagination["page"])
    response = client.get(url)

    assert response.status_code == 200
    context = captured_templates[-1].context
    filters = context["current_filters"]
    assert filters["min_salary"] == 20000
    assert filters["include_without_salary"] is False
    assert filters["tags"] == ["python", "remote"]
    assert filters["is_remote"] is True
    assert filters["sort"] == "posted_on_desc"


@freeze_time(now)
def test_get_jobs_posted_on_and_empty_salary(db_session, client, captured_templates):
    store_jobs(
        [
            JobListing(
                link="https://example.com/new-job",
                title="New Job",
                min_salary=30000,
                is_remote=True,
                posted_on=now - timedelta(hours=12),
                tags=["python"],
                payload="some data",
            ),
            JobListing(
                link="https://example.com/old-job",
                title="Old Job",
                min_salary=30000,
                is_remote=True,
                posted_on=now - timedelta(days=5),
                tags=["python"],
                payload="some data",
            ),
        ]
    )

    posted_on = (now - timedelta(days=1)).isoformat(timespec="minutes")
    response = client.get("/", query_string={"posted_on": posted_on, "min_salary": ""})

    assert response.status_code == 200
    context = captured_templates[-1].context
    assert [job.link for job in context["jobs"]] == ["https://example.com/new-job"]
    assert context["current_filters"]["posted_within_days"] == 1
    assert context["current_filters"]["min_salary"] == Decimal("20000")
    assert "Last 24 hours" in response.text

    for min_salary in ("abc", "NaN", "Infinity", "-5"):
        response = client.get("/", query_string={"min_salary": min_salary})
        assert response.status_code == 200
        filters = captured_templates[-1].context["current_filters"]
        assert filters["min_salary"] == 20000

    # an offset is converted to naive UTC
    utc_posted_on = (now - timedelta(days=1)).isoformat(timespec="minutes") + "Z"
    ist_posted_on = (
        now + timedelta(hours=5, minutes=30) - timedelta(days=1)
    ).isoformat(timespec="minutes") + "+05:30"
    for posted_on in (utc_posted_on, ist_posted_on):
        response = client.get("/", query_string={"posted_on": posted_on})
        assert response.status_code == 200
        context = captured_templates[-1].context
        assert [job.link for job in context["jobs"]] == ["https://example.com/new-job"]
        assert context["current_filters"]["posted_within_days"] == 1

    for posted_on in ("0001-01-01T00:00:00+05:00", "9999-12-31T23:59:59-05:00"):
        response = client.get("/", query_string={"posted_on": posted_on})
        assert response.status_code == 200
        assert (
            captured_templates[-1].context["current_filters"]["posted_within_days"]
            is None
        )

    # a shared "last 24 hours" link still matches a few hours later
    with freeze_time(now + timedelta(hours=3)):
        client.get("/", query_string={"posted_on": utc_posted_on})
    assert captured_templates[-1].context["current_filters"]["posted_within_days"] == 1

    response = client.get(
        "/", query_string={"include_without_salary": "false", "min_salary": 0}
    )
    assert (
        captured_templates[-1].context["current_filters"]["include_without_salary"]
        is False
    )


def test_get_jobs_filter_url(db_session, client, captured_templates):
    response = client.get(
        "/",
        query_string={
            "tags": ["python", "rust"],
            "location": "US",
            "page": 2,
        },
    )

    assert response.status_code == 200
    filter_url = captured_templates[-1].context["filter_url"]
    assert filter_url(location=None) == "/?tags=python&tags=rust"
    assert filter_url(tags=["rust"], is_remote="") == (
        "/?tags=rust&location=US&is_remote="
    )


@patch("job_board.views.VIEWS_PER_PAGE", new=1)
def test_remote_filter_stays_off(db_session, client, captured_templates):
    store_jobs(
        [
            JobListing(
                link=f"https://example.com/onsite-{i}",
                title=f"On-site {i}",
                min_salary=50_000,
                is_remote=False,
                tags=["python"],
                payload="some data",
            )
            for i in range(2)
        ]
        + [
            JobListing(
                link="https://example.com/remote",
                title="Remote",
                min_salary=50_000,
                is_remote=True,
                tags=["python"],
                payload="some data",
            )
        ]
    )

    # turn remote off, then add a tag, then go to the next page
    client.get("/", query_string={"is_remote": "false"})
    filter_url = captured_templates[-1].context["filter_url"]
    client.get(filter_url(tags=["python"]))
    context = captured_templates[-1].context
    assert context["current_filters"]["is_remote"] is False
    assert context["pagination"]["total_jobs"] == 2

    client.get(context["pagination"]["get_url"](2))
    context = captured_templates[-1].context
    assert context["current_filters"]["is_remote"] is False
    assert context["current_filters"]["tags"] == ["python"]
    assert context["jobs"][0].link.startswith("https://example.com/onsite-")

    # dropping the param goes back to the remote-only default
    client.get(filter_url(is_remote=None))
    assert captured_templates[-1].context["current_filters"]["is_remote"] is True


@pytest.mark.parametrize(
    "value, expected",
    [("true", True), ("ON", True), ("1", True), ("false", False), ("", False)],
)
def test_parse_bool(value, expected):
    assert parse_bool(value) is expected


def test_get_jobs_invalid_remote_value_uses_default(client, captured_templates):
    response = client.get("/", query_string={"is_remote": "maybe"})
    assert response.status_code == 200
    assert captured_templates[-1].context["current_filters"]["is_remote"] is True


def test_get_jobs_portal_filter(db_session, client, captured_templates):
    store_jobs(
        [
            JobListing(
                link=f"{base_url}/jobs/1",
                title=f"Job at {base_url}",
                min_salary=50_000,
                is_remote=True,
                tags=["python"],
                payload="some data",
            )
            for base_url in (
                "https://remotive.com",
                "https://www.linkedin.com",
                "https://wellfound.com",
            )
        ]
    )

    response = client.get("/", query_string={"portal": ["remotive", "linkedin"]})
    assert response.status_code == 200
    context = captured_templates[-1].context
    assert {job.portal_name for job in context["jobs"]} == {"Remotive", "LinkedIn"}
    assert context["current_filters"]["portals"] == ["remotive", "linkedin"]
    assert {"name": "remotive", "display_name": "Remotive"} in context[
        "available_portals"
    ]
    assert "portal=remotive&portal=linkedin" in context["pagination"]["get_url"](2)

    response = client.get("/.json", query_string={"portal": "wellfound"})
    assert [job["portal_name"] for job in response.json["jobs"]] == ["Wellfound"]

    response = client.get("/", query_string={"portal": "nope"})
    assert response.status_code == 400


def test_get_jobs_portal_filter_matches_each_portal(
    db_session, client, captured_templates
):
    store_jobs(
        [
            JobListing(
                link=f"{portal.base_url}/jobs/{name}",
                title=f"Job at {name}",
                min_salary=50_000,
                is_remote=True,
                tags=["python"],
                payload="some data",
            )
            for name, portal in PORTALS.items()
        ]
    )

    for name, portal in PORTALS.items():
        client.get("/", query_string={"portal": name})
        jobs = captured_templates[-1].context["jobs"]
        assert [job.link for job in jobs] == [f"{portal.base_url}/jobs/{name}"]
        assert jobs[0].portal_name == portal.display_name


@pytest.mark.parametrize(
    "code, name",
    [
        ("US", "United States"),
        ("TW", "Taiwan"),
        ("US-NY", "New York, US"),
        ("XX", "XX"),
    ],
)
def test_location_name(code, name):
    assert location_name(code) == name


def test_get_jobs_sorting(db_session, client, captured_templates):
    response = client.get("/", query_string={"sort": "blah"})
    assert response.status_code == 400

    link_1 = "https://example.com/job1"
    link_2 = "https://example.com/job2"
    job_1 = JobListing(
        link=link_1,
        title="Job 1",
        min_salary=30_000,
        is_remote=True,
        tags=["python", "remote"],
        description="A job description",
        payload="some data",
        company_name="Test Company",
    )
    job_2 = JobListing(
        link=link_2,
        title="Job 2",
        min_salary=25_000,
        is_remote=True,
        description="Another job description",
        tags=["python"],
        payload="some data",
        company_name="Test Company",
    )

    store_jobs([job_1, job_2])

    response = client.get(
        "/",
        query_string={
            "sort": "salary_desc",
        },
    )

    assert response.status_code == 200
    context = captured_templates[-1].context
    assert [j.link for j in context["jobs"]] == [link_1, link_2]

    response = client.get(
        "/",
        query_string={
            "sort": "posted_on_desc",
        },
    )
    assert response.status_code == 200
    context = captured_templates[-1].context
    assert [j.link for j in context["jobs"]] == [link_2, link_1]


def test_location_filtering_and_validation(db_session, client, captured_templates):
    response = client.get("/", query_string={"location": "INVALID"})
    assert response.status_code == 400

    us_job = JobListing(
        link="https://example.com/us-job",
        title="US Job",
        locations=["US"],
        min_salary=50_000,
        tags=["python"],
        is_remote=True,
        payload="some data",
        company_name="Test Company",
    )
    india_job = JobListing(
        link="https://example.com/india-job",
        title="India Job",
        locations=["IN"],
        min_salary=50_000,
        tags=["python"],
        is_remote=True,
        payload="some data",
        company_name="Test Company",
    )
    ca_job = JobListing(
        link="https://example.com/ca-job",
        title="California Job",
        locations=["US-CA"],
        min_salary=50_000,
        tags=["python"],
        is_remote=True,
        payload="some data",
        company_name="Test Company",
    )
    no_location_job = JobListing(
        link="https://example.com/no-location-job",
        title="No Location Job",
        locations=None,
        min_salary=50_000,
        tags=["python"],
        is_remote=True,
        payload="some data",
        company_name="Test Company",
    )

    store_jobs(
        [
            us_job,
            india_job,
            ca_job,
            no_location_job,
        ]
    )

    response = client.get("/", query_string={"location": "us"})
    assert response.status_code == 200
    context = captured_templates[-1].context
    links = {job.link for job in context["jobs"]}
    assert links == {us_job.link, ca_job.link, no_location_job.link}

    response = client.get("/")
    assert response.status_code == 200
    context = captured_templates[-1].context
    links = {job.link for job in context["jobs"]}
    assert links == {ca_job.link, us_job.link, india_job.link, no_location_job.link}


@freeze_time(now)
def test_get_jobs_api(db_session, client):
    job1 = JobListing(
        link="https://example.com/job1",
        title="Job 1",
        min_salary=30000,
        is_remote=True,
        posted_on=now - timedelta(days=10),
        description="A job description",
        tags=["python", "remote"],
        payload="some data",
        company_name="Test Company",
    )
    job2 = JobListing(
        link="https://example.com/job2",
        title="Job 2",
        min_salary=25000,
        is_remote=True,
        posted_on=now - timedelta(days=20),
        description="Another job description",
        tags=["python"],
        payload="some data",
        company_name="Test Company",
    )
    store_jobs([job1, job2])

    response = client.get(
        "/.json",
        query_string={
            "min_salary": 20_000,
            "tags": ["python", "remote"],
            "sort": "created_at_desc",
        },
    )

    assert response.status_code == 200
    data = response.json
    assert data["total_jobs"] == 2
    assert data["per_page"] == API_PER_PAGE
    assert len(data["jobs"]) == 2

    job_titles = {job["title"] for job in data["jobs"]}
    assert {job1.title, job2.title} == job_titles


def test_connect(client, captured_templates):
    response = client.get("/connect")

    assert response.status_code == 200
    template, context = captured_templates[0]
    assert template.name == "connect.html"
    assert context["mcp_url"] == "http://localhost/mcp"
    assert b"claude mcp add --transport http job-board http://localhost/mcp" in (
        response.data
    )
    assert b"&#34;url&#34;: &#34;http://localhost/mcp&#34;" in response.data


def test_connect_uses_https_behind_proxy(client, captured_templates):
    client.get("/connect", headers={"X-Forwarded-Proto": "https"})

    _, context = captured_templates[0]
    assert context["mcp_url"] == "https://localhost/mcp"
