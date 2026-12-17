import functools
import math
from datetime import datetime
from datetime import timedelta
from datetime import UTC
from decimal import Decimal
from decimal import InvalidOperation
from enum import StrEnum

import humanize
import pycountry
from flask import abort
from flask import Flask
from flask import jsonify
from flask import make_response
from flask import render_template
from flask import request
from flask import url_for

from job_board import config
from job_board.models import Job
from job_board.portals import PORTALS
from job_board.query import count_jobs
from job_board.query import filter_jobs
from job_board.status import get_status
from job_board.utils import utcnow_naive

app = Flask(__name__)
app.jinja_env.filters["naturaltime"] = humanize.naturaltime


@functools.cache
def location_name(code: str) -> str:
    if country := pycountry.countries.get(alpha_2=code):
        return getattr(country, "common_name", country.name)
    if subdivision := pycountry.subdivisions.get(code=code):
        return f"{subdivision.name}, {subdivision.country_code}"
    return code


app.jinja_env.filters["location_name"] = location_name


API_PER_PAGE = 50
VIEWS_PER_PAGE = 12
STATUS_CACHE_SECONDS = 60
AVAILABLE_TAGS = [
    "developer",
    "backend",
    "frontend",
    "full stack",
    "infrastructure",
    "data science",
    "typescript",
    "node.js",
    "react",
    "python",
    "rust",
    "golang",
]


# Choices for the "Posted within" filter, in days.
POSTED_WITHIN_DAYS = (1, 3, 7, 30)


def parse_decimal(value: str) -> Decimal:
    # an empty or malformed field falls back to the default instead of a 500.
    try:
        number = Decimal(value)
    except InvalidOperation as exc:
        raise ValueError(value) from exc
    if not number.is_finite() or number < 0:
        raise ValueError(value)
    return number


def parse_datetime(value: str) -> datetime:
    # stored datetimes are naive UTC, so convert any offset to that.
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo:
        try:
            parsed = parsed.astimezone(UTC).replace(tzinfo=None)
        except OverflowError as exc:
            raise ValueError(value) from exc
    return parsed


def parse_bool(value: str) -> bool:
    # bool("false") is True, so read the value instead of its truthiness;
    # anything unrecognised falls back to the default.
    match value.strip().lower():
        case "true" | "1" | "on" | "yes":
            return True
        case "false" | "0" | "off" | "no" | "":
            return False
    raise ValueError(value)


class SortOption(StrEnum):
    SALARY_DESC = "salary_desc"
    POSTED_ON_DESC = "posted_on_desc"
    CREATED_AT_DESC = "created_at_desc"


@app.route("/early-access")
def early_access():
    return render_template("early_access.html", ENV=config.ENV)


@app.route("/status.json")
@app.route("/status")
def status():
    data = get_status()
    if request.url_rule.rule == "/status.json":
        response = jsonify(data)
    else:
        chart_days = [
            {"date": day["date"].isoformat(), "count": day["count"]}
            for day in data["daily_new_jobs"]
        ]
        response = make_response(
            render_template(
                "status.html", status=data, chart_days=chart_days, ENV=config.ENV
            )
        )
    # The page is public, so let browsers and proxies reuse it for a minute.
    response.cache_control.public = True
    response.cache_control.max_age = STATUS_CACHE_SECONDS
    return response


@app.route("/.json")
@app.route("/")
def get_jobs():
    min_salary = request.args.get(
        "min_salary", type=parse_decimal, default=Decimal("20000")
    )
    include_without_salary = request.args.get(
        "include_without_salary", type=parse_bool, default=False
    )
    posted_on = request.args.get("posted_on", type=parse_datetime)
    posted_within_days = None
    if posted_on:
        # whole days, so a shared "last 7 days" link still matches hours later
        posted_within_days = round((utcnow_naive() - posted_on) / timedelta(days=1))
    else:
        posted_on = utcnow_naive() - timedelta(days=config.JOB_AGE_LIMIT_DAYS)
    tags = request.args.getlist("tags", type=str)
    is_remote = request.args.get("is_remote", type=parse_bool, default=True)
    portals = request.args.getlist("portal", type=str)
    if any(portal not in PORTALS for portal in portals):
        abort(400, "Invalid portal")
    location_code = request.args.get("location", type=str)
    if location_code:
        location_code = location_code.upper()
        if not pycountry.countries.get(alpha_2=location_code):
            abort(400, "Invalid location code")

    sort = request.args.get("sort", type=str, default=SortOption.POSTED_ON_DESC)
    match sort:
        case SortOption.SALARY_DESC:
            order_by = (
                Job.max_salary.desc().nullslast(),
                Job.min_salary.desc().nullslast(),
            )
        case SortOption.POSTED_ON_DESC:
            order_by = Job.posted_on.desc()
        case SortOption.CREATED_AT_DESC:
            order_by = Job.created_at.desc()
        case _:
            abort(400, "Invalid sort parameter")

    page = request.args.get("page", type=int, default=1)

    api = False
    per_page = VIEWS_PER_PAGE
    if request.url_rule.rule == "/.json":
        api = True
        per_page = API_PER_PAGE

    if page <= 1:
        offset = 0
    else:
        offset = (page - 1) * per_page

    jobs = filter_jobs(
        min_salary=min_salary,
        include_without_salary=include_without_salary,
        posted_on=posted_on,
        tags=tags,
        is_remote=is_remote,
        offset=offset,
        limit=per_page,
        order_by=order_by,
        location_code=location_code,
        portals=portals,
    )
    total_jobs = count_jobs(
        min_salary=min_salary,
        include_without_salary=include_without_salary,
        posted_on=posted_on,
        tags=tags,
        is_remote=is_remote,
        location_code=location_code,
        portals=portals,
    )
    total_pages = math.ceil(total_jobs / per_page)
    page = max(1, min(page, total_pages))

    if api:
        return jsonify(
            {
                "total_jobs": total_jobs,
                "per_page": per_page,
                "jobs": [
                    {
                        "id": job.id,
                        "title": job.title,
                        "link": job.link,
                        "min_salary": job.min_salary,
                        "max_salary": job.max_salary,
                        "posted_on": job.posted_on,
                        "tags": job.tags,
                        "is_remote": job.is_remote,
                        "locations": job.locations,
                        "portal_name": job.portal_name,
                        "company_name": job.company_name,
                        "description": job.description,
                    }
                    for job in jobs
                ],
            }
        )

    def get_pagination_url(page_num):
        url_args = {
            "page": page_num,
            "min_salary": request.args.get("min_salary"),
            "is_remote": request.args.get("is_remote"),
            "sort": request.args.get("sort"),
            "posted_on": request.args.get("posted_on"),
            "include_without_salary": request.args.get("include_without_salary"),
            "location": request.args.get("location"),
        }

        if tags := request.args.getlist("tags"):
            url_args["tags"] = tags
        if portals:
            url_args["portal"] = portals

        return url_for("get_jobs", **url_args)

    def get_filter_url(**overrides):
        """URL of the current search with some filters changed; None drops one."""
        url_args = request.args.to_dict(flat=False)
        url_args.pop("page", None)
        for key, value in overrides.items():
            if value is None:
                url_args.pop(key, None)
            else:
                url_args[key] = value
        return url_for("get_jobs", **url_args)

    now = utcnow_naive().replace(minute=0, second=0, microsecond=0)

    return render_template(
        "jobs/index.html",
        jobs=jobs,
        available_tags=AVAILABLE_TAGS,
        page=page,
        per_page=per_page,
        SortOption=SortOption,
        current_filters={
            "min_salary": max(min_salary, Decimal("0")),
            "include_without_salary": include_without_salary,
            "tags": tags,
            "is_remote": is_remote,
            "posted_on": posted_on,
            "sort": sort,
            "location": location_code,
            "posted_within_days": posted_within_days,
            "portals": portals,
        },
        available_portals=[
            {"name": name, "display_name": portal.display_name}
            for name, portal in PORTALS.items()
        ],
        posted_within_options=[
            {
                "days": days,
                "posted_on": (now - timedelta(days=days)).isoformat(timespec="minutes"),
            }
            for days in POSTED_WITHIN_DAYS
        ],
        filter_url=get_filter_url,
        new_since=utcnow_naive() - timedelta(days=1),
        countries=[{"code": c.alpha_2, "name": c.name} for c in pycountry.countries],
        pagination={
            "page": page,
            "per_page": per_page,
            "total_pages": total_pages,
            "total_jobs": total_jobs,
            "has_prev": page > 1,
            "has_next": page < total_pages,
            "get_url": get_pagination_url,
        },
        ENV=config.ENV,
    )
