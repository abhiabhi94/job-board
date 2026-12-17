from datetime import datetime
from decimal import Decimal
from enum import StrEnum

import pycountry
import sqlalchemy as sa

from job_board.connection import get_session
from job_board.models import Job
from job_board.models import JobTag
from job_board.models import Tag
from job_board.portals import PORTALS
from job_board.portals.parser import Job as JobListing

# Precompute subdivision mappings for efficient location filtering
SUBDIVISION_MAP = {}
for subdivision in pycountry.subdivisions:
    country_code = subdivision.code.split("-")[0]
    if country_code not in SUBDIVISION_MAP:
        SUBDIVISION_MAP[country_code] = []
    SUBDIVISION_MAP[country_code].append(subdivision.code)


class SortOption(StrEnum):
    SALARY_DESC = "salary_desc"
    POSTED_ON_DESC = "posted_on_desc"
    CREATED_AT_DESC = "created_at_desc"


# Job.id breaks ties so that pages don't repeat or skip jobs.
ORDER_BY: dict[SortOption, tuple[sa.UnaryExpression, ...]] = {
    SortOption.SALARY_DESC: (
        Job.max_salary.desc().nullslast(),
        Job.min_salary.desc().nullslast(),
        Job.id.desc(),
    ),
    SortOption.POSTED_ON_DESC: (Job.posted_on.desc(), Job.id.desc()),
    SortOption.CREATED_AT_DESC: (Job.created_at.desc(), Job.id.desc()),
}


def count_jobs(
    tags: list[str],
    min_salary: Decimal,
    include_without_salary: bool,
    posted_on: datetime,
    is_remote: bool | None,
    location_code: str | None = None,
    keyword: str | None = None,
    portals: list[str] | None = None,
):
    filters = _get_filters(
        tags=tags,
        min_salary=min_salary,
        include_without_salary=include_without_salary,
        is_remote=is_remote,
        posted_on=posted_on,
        location_code=location_code,
        keyword=keyword,
        portals=portals,
    )

    statement = sa.select(sa.func.count(Job.id)).where(*filters)

    with get_session(readonly=True) as session:
        result = session.execute(statement)
        count = result.scalar_one()

    return count


def filter_jobs(
    tags: list[str],
    min_salary: Decimal,
    include_without_salary: bool,
    is_remote: bool | None,
    posted_on: datetime,
    order_by: sa.UnaryExpression | tuple[sa.UnaryExpression, ...],
    offset: int = 0,
    limit: int = 10,
    location_code: str | None = None,
    keyword: str | None = None,
    portals: list[str] | None = None,
):
    filters = _get_filters(
        tags=tags,
        min_salary=min_salary,
        include_without_salary=include_without_salary,
        is_remote=is_remote,
        posted_on=posted_on,
        location_code=location_code,
        keyword=keyword,
        portals=portals,
    )

    order_by_clause = order_by if isinstance(order_by, tuple) else (order_by,)
    statement = (
        sa.select(Job)
        .where(*filters)
        .order_by(*order_by_clause)
        .offset(offset)
        .limit(limit)
    )

    with get_session(readonly=True) as session:
        result = session.execute(statement)
        jobs = result.scalars().all()
        job_listings = [_to_listing(job) for job in jobs]

    return job_listings


def get_job(job_id: int | None = None, link: str | None = None) -> JobListing | None:
    if job_id is not None:
        condition = Job.id == job_id
    else:
        condition = sa.func.lower(Job.link) == sa.func.lower(link)

    statement = sa.select(Job).where(Job.is_active.is_(True), condition)
    with get_session(readonly=True) as session:
        job = session.execute(statement).scalar_one_or_none()
        return job and _to_listing(job)


def list_tags(posted_on: datetime, limit: int) -> list[tuple[str, int]]:
    """Most common tags among active jobs posted since `posted_on`."""
    job_count = sa.func.count(JobTag.job_id)
    statement = (
        sa.select(Tag.name, job_count)
        .join(JobTag, JobTag.tag_id == Tag.id)
        .join(Job, JobTag.job_id == Job.id)
        .where(Job.is_active.is_(True), Job.posted_on >= posted_on)
        .group_by(Tag.name)
        .order_by(job_count.desc(), Tag.name)
        .limit(limit)
    )
    with get_session(readonly=True) as session:
        return [(name, count) for name, count in session.execute(statement)]


def _to_listing(job: Job) -> JobListing:
    return JobListing(
        id=job.id,
        title=job.title,
        description=job.description,
        link=job.link,
        min_salary=job.min_salary,
        max_salary=job.max_salary,
        posted_on=job.posted_on,
        tags=[tag.name for tag in job.tags],
        is_remote=job.is_remote,
        locations=job.locations,
        portal_name=job.portal_name,
        company_name=job.company_name,
    )


def _has_tag(*names: str) -> sa.ColumnElement[bool]:
    # A subquery rather than a join, so that jobs without tags (yet) still match
    # the other filters.
    return (
        sa.select(JobTag.job_id)
        .join(Tag, JobTag.tag_id == Tag.id)
        .where(
            JobTag.job_id == Job.id,
            sa.func.lower(Tag.name).in_([name.lower() for name in names]),
        )
        .exists()
    )


def _get_filters(
    tags: list[str],
    min_salary: Decimal,
    include_without_salary: bool,
    is_remote: bool,
    posted_on: datetime,
    location_code: str | None = None,
    keyword: str | None = None,
    portals: list[str] | None = None,
):
    filters: list[sa.UnaryExpression] = [
        Job.is_active.is_(True),
        Job.posted_on >= posted_on,
    ]
    if is_remote is not None:  # allow filtering for both remote and non-remote jobs
        filters.append(Job.is_remote == is_remote)

    if include_without_salary:
        filters.append(
            sa.or_(
                Job.max_salary >= min_salary,
                Job.min_salary >= min_salary,
                sa.and_(
                    Job.max_salary.is_(None),
                    Job.min_salary.is_(None),
                ),
            )
        )
    else:
        filters.append(
            sa.or_(
                Job.max_salary >= min_salary,
                # this is for the case where max_salary is None
                Job.min_salary >= min_salary,
            )
        )

    if tags:
        filters.append(_has_tag(*tags))

    if location_code:
        search_codes = [location_code] + SUBDIVISION_MAP.get(location_code, [])
        filters.append(
            sa.or_(
                Job.locations.is_(None),
                Job.locations == [],
                Job.locations.op("&&")(search_codes),
            )
        )

    if keyword:
        filters.append(
            sa.or_(
                Job.title.icontains(keyword, autoescape=True),
                Job.company_name.icontains(keyword, autoescape=True),
                _has_tag(keyword),
            )
        )

    if portals:
        # Job.portal_name is derived from the link's base URL (and gives the
        # display name), so match portals the same way.
        filters.append(
            sa.or_(
                *(
                    Job.link.startswith(PORTALS[portal].base_url, autoescape=True)
                    for portal in portals
                )
            )
        )

    return filters
