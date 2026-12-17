from datetime import timedelta
from unittest import mock

import pytest
import sqlalchemy as sa

from job_board.models import Job
from job_board.portals import PORTALS
from job_board.portals.models import Portal
from job_board.portals.models import PortalRun
from job_board.portals.models import RunStatus
from job_board.status import get_status
from job_board.status import Health
from job_board.status import sentry_link
from job_board.utils import utcnow_naive
from job_board.views import app

now = utcnow_naive()


@pytest.fixture
def client():
    app.config["TESTING"] = True
    with app.test_client() as client:
        yield client


def add_run(session, portal_name, status, *, age=timedelta(hours=1), **values):
    run = PortalRun(
        portal_name=portal_name,
        status=status,
        created_at=now - age,
        finished_at=now - age,
        **values,
    )
    session.add(run)
    session.flush()
    return run


def test_fetch_jobs_records_successful_run(db_session):
    portal_class = PORTALS["remotive"]
    with (
        mock.patch.object(portal_class, "fetch_jobs", return_value=["job"]),
        mock.patch("job_board.portals.models.store_jobs", return_value=4),
    ):
        Portal.fetch_jobs("remotive")

    run = db_session.execute(sa.select(PortalRun)).scalar_one()
    assert run.portal_name == "remotive"
    assert run.status == RunStatus.SUCCESS
    assert run.new_jobs == 4
    assert run.finished_at is not None
    assert run.error is None


def test_fetch_jobs_records_failed_run(db_session):
    portal_class = PORTALS["remotive"]
    error = RuntimeError("blocked " + "x" * 3000)
    with (
        mock.patch.object(portal_class, "fetch_jobs", side_effect=error),
        mock.patch(
            "job_board.portals.models.log_to_sentry", return_value="event123"
        ) as mock_log_to_sentry,
        pytest.raises(RuntimeError),
    ):
        Portal.fetch_jobs("remotive")

    mock_log_to_sentry.assert_called_once_with(
        error, "fetch_jobs", tags={"portal": "remotive"}
    )
    run = db_session.execute(sa.select(PortalRun)).scalar_one()
    assert run.status == RunStatus.FAILED
    assert run.error.startswith("RuntimeError: blocked")
    assert len(run.error) == 2000
    assert run.sentry_event_id == "event123"
    assert run.new_jobs is None
    assert (
        db_session.get(Portal, Portal.get_or_create("remotive").id).last_run_at is None
    )


def test_purge_old_runs(db_session):
    add_run(db_session, "remotive", RunStatus.SUCCESS, age=timedelta(days=365))
    recent = add_run(db_session, "remotive", RunStatus.SUCCESS)

    PortalRun.purge_old_runs()

    assert db_session.execute(sa.select(PortalRun.id)).scalars().all() == [recent.id]


def test_sentry_link():
    assert sentry_link(None) is None
    assert sentry_link("abc").endswith("/issues/?query=abc")


def test_get_status(db_session):
    db_session.add_all(
        [
            Job(link="https://remotive.com/jobs/1", title="new", created_at=now),
            Job(
                link="https://remotive.com/jobs/2",
                title="old",
                created_at=now - timedelta(days=3),
            ),
            Job(
                link="https://remotive.com/jobs/3",
                title="inactive",
                is_active=False,
            ),
        ]
    )
    add_run(db_session, "remotive", RunStatus.SUCCESS, new_jobs=2)
    add_run(db_session, "himalayas", RunStatus.SUCCESS, age=timedelta(hours=5))
    add_run(
        db_session,
        "himalayas",
        RunStatus.FAILED,
        error="HTTPStatusError: 500 for https://example.com/?token=x",
        sentry_event_id="event123",
    )
    add_run(db_session, "linkedin", RunStatus.SUCCESS, age=timedelta(days=2))
    add_run(db_session, "wellfound", RunStatus.SUCCESS, age=timedelta(days=2))
    add_run(db_session, "workatastartup", RunStatus.FAILED, age=timedelta(hours=2))
    add_run(db_session, "workatastartup", RunStatus.RUNNING)

    status = get_status()

    assert status["total_jobs"] == 2
    assert status["new_jobs_24h"] == 1
    assert status["healthy_portals"] == 1
    portals = {portal["name"]: portal for portal in status["portals"]}
    assert portals.keys() == PORTALS.keys()

    remotive = portals["remotive"]
    assert remotive["health"] == Health.OK
    assert remotive["new_jobs"] == 2
    assert remotive["active_jobs"] == 2
    assert remotive["error_type"] is None
    assert remotive["sentry_url"] is None

    himalayas = portals["himalayas"]
    assert himalayas["health"] == Health.FAILING
    assert himalayas["last_run_status"] == RunStatus.FAILED
    assert himalayas["last_success_at"] == now - timedelta(hours=5)
    assert himalayas["error_type"] == "HTTPStatusError"
    assert himalayas["sentry_url"].endswith("?query=event123")

    assert portals["linkedin"]["health"] == Health.STALE
    assert portals["wellfound"]["health"] == Health.STALE
    # a run in progress doesn't hide the last failure
    assert portals["workatastartup"]["health"] == Health.FAILING
    assert portals["python"]["health"] == Health.NEVER_RUN
    assert portals["python"]["last_run_at"] is None

    daily = status["daily_new_jobs"]
    assert len(daily) == 14
    assert daily[-1] == {"date": now.date(), "count": 2}
    assert sum(day["count"] for day in daily) == 3


def test_status_page(client, db_session):
    add_run(
        db_session,
        "himalayas",
        RunStatus.FAILED,
        error="HTTPStatusError: secret detail",
        sentry_event_id="event123",
    )

    response = client.get("/status")

    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "public, max-age=60"
    html = response.get_data(as_text=True)
    assert "Himalayas" in html
    assert "Failing" in html
    assert "HTTPStatusError" in html
    assert "secret detail" not in html
    assert "query=event123" in html
    assert '<time datetime="' in html
    assert 'data-format="relative"' in html
    assert '<data value="0" data-format="compact">0</data>' in html
    assert f'{{"count": 0, "date": "{now.date().isoformat()}"}}' in html
    assert "js/status.js" in html


def test_status_json(client, db_session):
    response = client.get("/status.json")

    assert response.status_code == 200
    data = response.get_json()
    assert data["total_jobs"] == 0
    assert {portal["name"] for portal in data["portals"]} == set(PORTALS)
    assert "error" not in data["portals"][0]
