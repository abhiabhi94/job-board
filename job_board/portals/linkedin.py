import re
from datetime import datetime
from datetime import timezone

import httpx
import pycountry
from lxml import html

from job_board import config
from job_board.logger import logger
from job_board.portals.base import BasePortal
from job_board.portals.parser import JobParser
from job_board.portals.parser import Money
from job_board.portals.parser import SalaryRange
from job_board.utils import BROWSER_HEADERS
from job_board.utils import get_iso2
from job_board.utils import http_client
from job_board.utils import retry_on_http_errors

JOB_ID_REGEX = re.compile(r"urn:li:jobPosting:(?P<job_id>\d+)")
# matches the "/yr" in "$120,000.00/yr - $150,000.00/yr"
YEARLY_SALARY_SUFFIX_REGEX = re.compile(r"/yr", re.IGNORECASE)
US_STATE_REGEX = re.compile(r"[A-Z]{2}")
JOB_VIEW_URL = "https://www.linkedin.com/jobs/view/{job_id}"
JOB_DETAIL_URL = "https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{job_id}"
PAGE_SIZE = 10
# https://www.linkedin.com/jobs/search query params
REMOTE_WORKPLACE_TYPE = "2"
POSTED_IN_LAST_24_HOURS = "r86400"
SORT_BY_DATE = "DD"

# linkedin rate limits clients that send too many requests,
# backing off for a while helps.
retry_on_linkedin_errors = retry_on_http_errors(min_wait=5, max_wait=60)


class Parser(JobParser):
    def get_job_id(self) -> str:
        (card,) = self.item.cssselect("[data-entity-urn]")
        urn = card.get("data-entity-urn")
        if not (match := JOB_ID_REGEX.fullmatch(urn)):
            raise ValueError(f"[LinkedIn]: Unsupported job urn: {urn!r}")
        return match.group("job_id")

    def get_link(self) -> str:
        # the link on the card has tracking params and a country specific
        # subdomain, so the same job may end up having different links.
        return JOB_VIEW_URL.format(job_id=self.get_job_id())

    def get_title(self) -> str:
        title = self._get_text(self.item, ".base-search-card__title")
        if title is None:
            raise ValueError(f"[LinkedIn]: No title found for {self.get_link()}")
        return title

    def get_company_name(self) -> str | None:
        return self._get_text(self.item, ".base-search-card__subtitle")

    def get_posted_on(self) -> datetime:
        (time_tag,) = self.item.cssselect("time[datetime]")
        # only the date is listed, so the time ends up being midnight.
        return datetime.fromisoformat(time_tag.get("datetime")).replace(
            tzinfo=timezone.utc
        )

    def get_extra_info(self) -> html.HtmlElement | None:
        content = self._get_extra_info()
        if content is not None:
            return html.fromstring(content)
        return None

    @retry_on_linkedin_errors
    def _get_extra_info(self) -> str | None:
        url = JOB_DETAIL_URL.format(job_id=self.get_job_id())
        try:
            with http_client(headers=BROWSER_HEADERS) as client:
                return client.get(url).text
        except httpx.HTTPStatusError as exception:
            if exception.response.status_code != 404:
                raise
            logger.info(f"[LinkedIn]: Job {url} is no longer available.")
            return None

    def get_description(self) -> str:
        document = self.extra_info
        if document is None:
            return ""

        try:
            (description,) = document.cssselect(".show-more-less-html__markup")
        except ValueError:
            return ""
        # the description is shown as text on the job board.
        return description.text_content()

    def get_salary_range(self) -> SalaryRange:
        document = self.extra_info
        compensation = None
        if document is not None:
            compensation = self._get_text(document, ".compensation__salary")

        # hourly, monthly etc. salaries are not supported.
        if not compensation or not YEARLY_SALARY_SUFFIX_REGEX.search(compensation):
            return SalaryRange(
                min_salary=Money(currency=None, amount=None),
                max_salary=Money(currency=None, amount=None),
            )
        return self.parse_salary_range(
            compensation=YEARLY_SALARY_SUFFIX_REGEX.sub("", compensation)
        )

    def get_is_remote(self) -> bool:
        # only remote jobs are searched for.
        return True

    def get_locations(self) -> list[str]:
        # for example: "Dubai, Dubai, United Arab Emirates", "India", "EMEA"
        location = self._get_text(self.item, ".job-search-card__location") or ""
        region = location.rpartition(",")[-1].strip()
        # locations in the US are listed as "Reston, VA", without the country.
        if US_STATE_REGEX.fullmatch(region):
            if subdivision := pycountry.subdivisions.get(code=f"US-{region}"):
                return [subdivision.code]

        if iso_code := get_iso2(region):
            return [iso_code]
        return []

    def get_tags(self) -> list[str]:
        # linkedin doesn't list the skills for a job.
        # So, don't fill it in here. Later, these will be filled
        # in bulk, using a LLM.
        return []

    def get_payload(self) -> str:
        return html.tostring(self.item, encoding="unicode")

    @staticmethod
    def _get_text(element: html.HtmlElement, selector: str) -> str | None:
        try:
            (matched,) = element.cssselect(selector)
        except ValueError:
            return None
        return matched.text_content().strip()


class LinkedIn(BasePortal):
    """
    Uses the endpoints that power the job search for logged out users.
    These are not documented, so they may change without a notice.
    """

    portal_name = "linkedin"
    base_url = "https://www.linkedin.com"
    display_name = "LinkedIn"
    url = f"{base_url}/jobs-guest/jobs/api/seeMoreJobPostings/search"
    api_data_format = "html"
    parser_class = Parser

    def make_request(self) -> list[str]:
        pages = []
        for page in range(config.LINKEDIN_MAX_PAGES):
            content = self._make_request(start=page * PAGE_SIZE)
            # an empty page means there are no more jobs.
            if not content.strip():
                break
            pages.append(content)

        logger.info(f"[LinkedIn]: Fetched {len(pages)} pages")
        return pages

    @retry_on_linkedin_errors
    def _make_request(self, *, start: int) -> str:
        params = {
            "keywords": config.LINKEDIN_KEYWORDS,
            "location": config.LINKEDIN_LOCATION,
            "f_WT": REMOTE_WORKPLACE_TYPE,
            "f_TPR": POSTED_IN_LAST_24_HOURS,
            "sortBy": SORT_BY_DATE,
            "start": start,
        }
        with http_client(headers=BROWSER_HEADERS) as client:
            return client.get(self.url, params=params).text

    def get_items(self, pages: list[str]) -> list[html.HtmlElement]:
        items = {}
        for page in pages:
            for card in html.fromstring(page).cssselect("[data-entity-urn]"):
                # the same job may be listed on multiple pages.
                items.setdefault(card.get("data-entity-urn"), card.getparent())
        return list(items.values())
