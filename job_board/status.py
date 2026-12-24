from datetime import timedelta
from enum import StrEnum
from urllib.parse import urlencode

import sqlalchemy as sa

from job_board import config
from job_board.connection import get_session
from job_board.models import Job
from job_board.portals.base import PORTALS
from job_board.portals.models import PortalRun
from job_board.portals.models import RunStatus
from job_board.utils import utcnow_naive

# Portals run at least once a day, so a day and a half without a successful
# run means a scheduled run was missed or failed.
STALE_AFTER = timedelta(hours=36)
DAILY_JOBS_DAYS = 14


class Health(StrEnum):
    OK = "ok"
    FAILING = "failing"
    STALE = "stale"
    NEVER_RUN = "never_run"


def sentry_link(event_id: str | None) -> str | None:
    if not event_id:
        return None
    return f"{config.SENTRY_ISSUES_URL}?{urlencode({'query': event_id})}"


def error_type(error: str | None) -> str | None:
    # Portal.fetch_jobs stores errors as "<ExceptionType>: <message>".
    return error.split(":", 1)[0] if error else None


def get_status() -> dict:
    now = utcnow_naive()
    with get_session(readonly=True) as session:
        total_jobs, new_jobs_24h = session.execute(
            sa.select(
                sa.func.count(Job.id),
                sa.func.count(Job.id).filter(Job.created_at >= now - timedelta(days=1)),
            ).where(Job.is_active.is_(True))
        ).one()

        # Group by the label: psycopg sends the expression's values as separate
        # parameters, so Postgres can't match a repeated expression to the SELECT.
        portal_name = Job.portal_name.label("portal_name")
        jobs_by_portal = dict(
            session.execute(
                sa.select(portal_name, sa.func.count(Job.id))
                .where(Job.is_active.is_(True))
                .group_by(portal_name)
            ).all()
        )

        # Health goes by finished runs: a run in progress, or one whose process
        # was killed, says nothing about whether the portal works.
        latest_runs = {
            run.portal_name: run
            for run in session.execute(
                sa.select(PortalRun)
                .where(PortalRun.status != RunStatus.RUNNING)
                .distinct(PortalRun.portal_name)
                .order_by(PortalRun.portal_name, PortalRun.created_at.desc())
            ).scalars()
        }

        last_success = dict(
            session.execute(
                sa.select(PortalRun.portal_name, sa.func.max(PortalRun.finished_at))
                .where(PortalRun.status == RunStatus.SUCCESS)
                .group_by(PortalRun.portal_name)
            ).all()
        )

        day = sa.func.date_trunc("day", Job.created_at)
        since = (now - timedelta(days=DAILY_JOBS_DAYS - 1)).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        counts_by_day = {
            created_on.date(): count
            for created_on, count in session.execute(
                sa.select(day, sa.func.count(Job.id))
                .where(Job.created_at >= since)
                .group_by(day)
            ).all()
        }

    portals = []
    for name, portal_class in sorted(PORTALS.items()):
        run = latest_runs.get(name)
        succeeded_at = last_success.get(name)
        if run is None:
            health = Health.NEVER_RUN
        elif run.status == RunStatus.FAILED:
            health = Health.FAILING
        elif succeeded_at is None or now - succeeded_at > STALE_AFTER:
            health = Health.STALE
        else:
            health = Health.OK

        portals.append(
            {
                "name": name,
                "display_name": portal_class.display_name,
                "health": health,
                "last_run_at": run.created_at if run else None,
                "last_run_status": run.status if run else None,
                "last_success_at": succeeded_at,
                "new_jobs": run.new_jobs if run else None,
                "active_jobs": jobs_by_portal.get(portal_class.display_name, 0),
                # Only the exception type is public: the message can hold URLs
                # or response bodies. The full text is in the DB and Sentry.
                "error_type": error_type(run.error) if run else None,
                "sentry_url": sentry_link(run.sentry_event_id) if run else None,
            }
        )

    daily_new_jobs = [
        {"date": date, "count": counts_by_day.get(date, 0)}
        for date in (
            since.date() + timedelta(days=offset) for offset in range(DAILY_JOBS_DAYS)
        )
    ]

    return {
        "total_jobs": total_jobs,
        "new_jobs_24h": new_jobs_24h,
        "healthy_portals": sum(p["health"] == Health.OK for p in portals),
        "portals": portals,
        "daily_new_jobs": daily_new_jobs,
    }
