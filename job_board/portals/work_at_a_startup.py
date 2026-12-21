import json
import re
import urllib.parse
from datetime import datetime
from functools import cached_property

import httpx
from lxml import html

from job_board import config
from job_board.logger import logger
from job_board.portals.base import BasePortal
from job_board.portals.parser import JobParser
from job_board.utils import BROWSER_HEADERS
from job_board.utils import get_iso2
from job_board.utils import http_client
from job_board.utils import retry_on_http_errors

JOB_URL = "https://www.workatastartup.com/jobs/{job_id}"
# the logged in companies page has the algolia search key for the session.
COMPANIES_URL = "https://www.workatastartup.com/companies"
ALGOLIA_URL = "https://{app}-dsn.algolia.net/1/indexes/*/queries"
ALGOLIA_INDEX = "WaaSPublicCompanyJob_created_at_desc_production"
ALGOLIA_OPTS_REGEX = re.compile(r"window\.AlgoliaOpts\s*=\s*(?P<opts>\{.*?\});")
# the YC single sign-on cookie keeps the login, `_bf_session_key` alone doesn't.
SESSION_COOKIE = "_sso.key"
NOT_LOGGED_IN_MESSAGE = (
    f"Not logged in, WORK_AT_A_STARTUP_COOKIE (the {SESSION_COOKIE} cookie) "
    "has expired or is invalid."
)
# a logged out key can't see any jobs.
LOGGED_OUT_TAG_FILTERS = "(none)"
HITS_PER_PAGE = 100
ALGOLIA_ATTRIBUTES = [
    "id",
    "title",
    "description",
    "remote",
    "created_at",
    "skills",
    "locations_for_search",
    "company_name",
]


class WorkAtAStartupError(Exception):
    pass


def get_page_props(content: str) -> dict:
    """Returns the props of an Inertia page, which hold its data."""
    elements = html.fromstring(content).cssselect("[data-page]")
    if len(elements) != 1:
        raise WorkAtAStartupError(
            f"Expected a single [data-page] element, found {len(elements)}."
        )
    return json.loads(elements[0].get("data-page"))["props"]


class Parser(JobParser):
    def get_link(self) -> str:
        return JOB_URL.format(job_id=self.item["id"])

    @cached_property
    def detail(self) -> dict:
        """The job's own page, the search has no salary. Empty if it is gone."""
        content = self._get_detail()
        if content is None:
            return {}
        return get_page_props(content)

    @retry_on_http_errors()
    def _get_detail(self) -> str | None:
        url = self.get_link()
        try:
            with http_client(headers=BROWSER_HEADERS) as client:
                return client.get(url).text
        except httpx.HTTPStatusError as exception:
            if exception.response.status_code != 404:
                raise
            logger.info(f"[WorkAtAStartup]: Job {url} is no longer available.")
            return None

    def get_title(self):
        return self.item["title"]

    def get_description(self):
        return self.item["description"] or ""

    def get_posted_on(self) -> datetime:
        return datetime.fromisoformat(self.item["created_at"])

    def get_salary_range(self):
        salary = self.detail.get("job", {}).get("salaryRange")
        return self.parse_salary_range(compensation=salary)

    def get_is_remote(self) -> bool:
        return self.item["remote"] in {"yes", "only"}

    def get_tags(self) -> list[str]:
        return self.item["skills"] or []

    def get_locations(self) -> list[str]:
        return self.parse_locations(self.item["locations_for_search"] or [])

    @staticmethod
    def parse_locations(locations: list[str]) -> list[str]:
        # this API can return the same location in different formats
        # so, keeping this as a set to avoid duplicates.
        parsed_locations = set()
        for location in locations:
            country = None
            if location.count(",") == 2:
                # example: "New York, NY, USA"
                _, _, country = location.split(",")
            elif location.count(",") == 1:
                _, country = location.split(",")

            if country is not None:
                # the format of locations for this API is too inconsistent
                # to be considering both subdivision and country.
                # they are some times returned as full names,
                # sometimes abbreviations, sometimes codes etc,
                location = country
            if iso_code := get_iso2(location.strip()):
                parsed_locations.add(iso_code)
        return sorted(parsed_locations)

    def get_company_name(self) -> str:
        return self.item["company_name"]


class WorkAtAStartup(BasePortal):
    portal_name = "workatastartup"
    base_url = "https://www.workatastartup.com"
    display_name = "Work At A Startup"
    url = COMPANIES_URL
    api_data_format = "json"
    parser_class = Parser

    def make_request(self) -> list[dict]:
        opts = self.get_algolia_opts()
        pages = []
        page = 0
        while True:
            result = self._search(opts, page=page)
            pages.append(result)
            page += 1
            if page >= result["nbPages"]:
                break
        return pages

    @retry_on_http_errors()
    def get_algolia_opts(self) -> dict:
        """
        Returns the app and the search key of the logged in session.
        The key expires in a day, so it is fetched on every run.
        """
        try:
            with http_client(
                headers=BROWSER_HEADERS,
                cookies={SESSION_COOKIE: config.WORK_AT_A_STARTUP_COOKIE},
            ) as client:
                content = client.get(self.url).text
        except httpx.HTTPStatusError as exception:
            # a logged out session is redirected to the home page.
            if not exception.response.is_redirect:
                raise
            raise WorkAtAStartupError(NOT_LOGGED_IN_MESSAGE) from exception

        if not (match := ALGOLIA_OPTS_REGEX.search(content)):
            raise WorkAtAStartupError("No Algolia search key found on the page.")
        opts = json.loads(match.group("opts"))
        if opts.get("tag_filters") in {None, LOGGED_OUT_TAG_FILTERS}:
            raise WorkAtAStartupError(NOT_LOGGED_IN_MESSAGE)
        return opts

    @retry_on_http_errors()
    def _search(self, opts: dict, *, page: int) -> dict:
        params = {
            "query": "",
            "page": page,
            "hitsPerPage": HITS_PER_PAGE,
            "filters": config.WORK_AT_A_STARTUP_FILTERS,
            # one company can have many jobs.
            "distinct": "false",
            "attributesToRetrieve": json.dumps(ALGOLIA_ATTRIBUTES),
            "attributesToHighlight": "[]",
            "attributesToSnippet": "[]",
        }
        with http_client() as client:
            response = client.post(
                ALGOLIA_URL.format(app=opts["app"].lower()),
                params={"x-algolia-application-id": opts["app"]},
                json={
                    "requests": [
                        {
                            "indexName": ALGOLIA_INDEX,
                            "params": urllib.parse.urlencode(params),
                        }
                    ],
                    "apiKey": opts["key"],
                },
            )
        (result,) = response.json()["results"]
        return result

    def get_items(self, data: list[dict]) -> list[dict]:
        return [hit for page in data for hit in page["hits"]]
