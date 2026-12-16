from datetime import timedelta
from datetime import timezone
from enum import StrEnum

import sqlalchemy as sa

from job_board import config
from job_board.connection import get_session
from job_board.models import BaseModel
from job_board.models import store_jobs
from job_board.portals.base import PORTALS
from job_board.utils import log_to_sentry
from job_board.utils import utcnow_naive

# Long enough for any exception message; keeps a huge response body out of the DB.
MAX_ERROR_LENGTH = 2000


class RunStatus(StrEnum):
    RUNNING = "running"
    SUCCESS = "success"
    FAILED = "failed"


class Portal(BaseModel):
    __tablename__ = "portal"

    name = sa.Column(sa.String, nullable=False)
    last_run_at = sa.Column(sa.DateTime)

    __table_args__ = (
        sa.Index(
            "ix_name_lower",
            sa.func.lower(name),
            unique=True,
        ),
    )

    @classmethod
    def get_or_create(cls, name: str) -> "Portal":
        if name not in PORTALS:
            raise ValueError(f"Portal {name} is not supported")

        with get_session(readonly=False) as session:
            portal = (
                session.query(Portal)
                .filter(sa.func.lower(Portal.name) == name)
                .one_or_none()
            )
            if portal is None:
                portal = Portal(name=name)
                session.add(portal)
                # this is needed to get the id of the newly
                # created setting object.
                session.flush()
        return portal

    @classmethod
    def fetch_jobs(cls, name: str) -> None:
        if name not in PORTALS:
            raise ValueError(f"Portal {name} is not supported")

        portal = cls.get_or_create(name)
        portal_id = portal.id
        last_run_at = portal.last_run_at
        if portal.last_run_at:
            last_run_at = portal.last_run_at.astimezone(timezone.utc)
            # just to have a buffer
            last_run_at -= timedelta(minutes=5)

        run_id = PortalRun.start(name)
        portal_class = PORTALS[name]
        portal_obj = portal_class(last_run_at=last_run_at)
        try:
            jobs = portal_obj.fetch_jobs()
            new_jobs = store_jobs(jobs)
        except Exception as exc:
            event_id = log_to_sentry(exc, "fetch_jobs", tags={"portal": name})
            PortalRun.finish(
                run_id,
                status=RunStatus.FAILED,
                error=f"{type(exc).__name__}: {exc}"[:MAX_ERROR_LENGTH],
                sentry_event_id=event_id,
            )
            raise

        PortalRun.finish(run_id, status=RunStatus.SUCCESS, new_jobs=new_jobs)
        with get_session(readonly=False) as session:
            portal = session.get(Portal, portal_id)
            portal.last_run_at = utcnow_naive()

        # we should probably start a background job to fetch tags
        # here, but using something like celery would be too much.
        # For now, the scheduler will handle it after some time.


class PortalRun(BaseModel):
    """One fetch of a portal; created_at is when it started."""

    __tablename__ = "portal_run"

    portal_name = sa.Column(sa.String, nullable=False)
    status = sa.Column(sa.String, nullable=False)
    finished_at = sa.Column(sa.DateTime)
    new_jobs = sa.Column(sa.Integer)
    error = sa.Column(sa.Text)
    sentry_event_id = sa.Column(sa.String)

    __table_args__ = (
        sa.Index("ix_portal_run_portal_name_created_at", portal_name, "created_at"),
        sa.CheckConstraint(
            sa.column("status").in_([status.value for status in RunStatus]),
            name="check_portal_run_status",
        ),
    )

    @classmethod
    def start(cls, portal_name: str) -> int:
        with get_session(readonly=False) as session:
            run = cls(portal_name=portal_name, status=RunStatus.RUNNING)
            session.add(run)
            session.flush()
            return run.id

    @classmethod
    def finish(cls, run_id: int, *, status: RunStatus, **values) -> None:
        with get_session(readonly=False) as session:
            run = session.get(cls, run_id)
            run.status = status
            run.finished_at = utcnow_naive()
            for key, value in values.items():
                setattr(run, key, value)

    @classmethod
    def purge_old_runs(cls) -> None:
        cutoff = utcnow_naive() - timedelta(days=config.JOB_AGE_LIMIT_DAYS)
        with get_session(readonly=False) as session:
            session.execute(sa.delete(cls).where(cls.created_at < cutoff))
