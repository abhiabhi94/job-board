from datetime import datetime
from datetime import timedelta
from datetime import timezone
from decimal import Decimal
from typing import Any

import httpx
from lxml import html

from job_board import config
from job_board.logger import logger
from job_board.portals.base import BasePortal
from job_board.portals.parser import JobParser
from job_board.portals.parser import Money
from job_board.portals.parser import SalaryRange
from job_board.utils import get_iso2
from job_board.utils import http_client
from job_board.utils import retry_on_http_errors


class Parser(JobParser):
    def get_title(self) -> str:
        return self.item["title"]

    def get_description(self) -> str:
        return html.fromstring(self.item["description"]).text_content()

    def get_link(self) -> str:
        return self.item["guid"]

    def get_posted_on(self) -> datetime:
        return datetime.fromtimestamp(self.item["pubDate"]).astimezone(timezone.utc)

    def get_is_remote(self) -> bool:
        # the API returns a list of countries
        # if the list is empty, then the job is remote
        return not self.item["locationRestrictions"]

    def get_locations(self):
        # the API returns a list of countries
        locations = []
        for country in self.item["locationRestrictions"]:
            if iso_code := get_iso2(country):
                locations.append(iso_code)
        return locations

    def get_tags(self) -> list[str]:
        # categories are of the format: [Django-Python-Developer, Python-Developer]
        tags = []
        for category in self.item["categories"] or []:
            tags.extend(category.split("-"))

        tags.extend(self.item["parentCategories"] or [])
        return tags

    def get_currency(self) -> str:
        # the API returns the currency code
        return self.item["currency"] or config.DEFAULT_CURRENCY

    def get_salary_range(self) -> SalaryRange:
        currency = self.get_currency()
        max_amount = self.item["maxSalary"]
        if max_amount:
            max_amount = self.get_amount_in_default_currency(
                Decimal(str(max_amount)),
                currency=currency,
            )

        min_amount = self.item["minSalary"]
        if min_amount:
            min_amount = self.get_amount_in_default_currency(
                Decimal(str(min_amount)),
                currency=currency,
            )

        return SalaryRange(
            min_salary=Money(
                currency=config.DEFAULT_CURRENCY,
                amount=min_amount,
            ),
            max_salary=Money(
                currency=config.DEFAULT_CURRENCY,
                amount=max_amount,
            ),
        )

    def get_company_name(self) -> str:
        return self.item["companyName"]


MAX_JOBS_PER_REQUEST = 20  # Maximum jobs per request for the API


class Himalayas(BasePortal):
    """Docs: https://himalayas.app/api"""

    portal_name = "himalayas"
    base_url = "https://himalayas.app"
    display_name = "Himalayas"
    url = "https://himalayas.app/jobs/api"
    api_data_format = "json"
    parser_class = Parser

    def make_request(self) -> list[dict[str, Any]]:
        if self.last_run_at:
            cutoff_date = self.last_run_at
        else:
            cutoff_date = datetime.now(timezone.utc) - timedelta(
                config.JOB_AGE_LIMIT_DAYS
            )

        return self.fetch_all_pages(cutoff_date=cutoff_date)

    def fetch_all_pages(self, cutoff_date: datetime) -> list[dict[str, Any]]:
        """
        Walk the feed, newest first, with the API's cursor
        until a page is entirely older than `cutoff_date`.

        The search endpoint (/jobs/api/search) with a few engineering terms
        would fetch fewer irrelevant jobs, but it isn't used because:
        - `sort=recent` is only roughly newest first. In a check on
          Dec 16, 2026 with q="software engineer", about 17% of the jobs
          newer than a 2-day cutoff came after the first page that was
          entirely older, so stopping at the cutoff would miss them.
        - It pages by page number with no cursor, and results are capped
          at 5,000 per query.
        """
        jobs_data = []
        params = {"limit": MAX_JOBS_PER_REQUEST}
        with http_client(headers=self.get_headers()) as client:
            while True:
                response = self._make_request(client, params=params)
                page_jobs = response["jobs"]
                jobs_data.extend(page_jobs)
                logger.info(f"[Himalayas]: Fetched {len(jobs_data)} jobs")

                next_cursor = response.get("nextCursor")
                if not next_cursor:
                    break

                if not any(
                    self.parser_class(
                        item=job, api_data_format=self.api_data_format
                    ).validate_recency(cutoff_date)
                    for job in page_jobs
                ):
                    logger.info(
                        f"[Himalayas]: No more jobs to fetch. "
                        f"{cutoff_date=}, jobs_fetched={len(jobs_data)}"
                    )
                    break

                params = {"limit": MAX_JOBS_PER_REQUEST, "cursor": next_cursor}

        return jobs_data

    def get_headers(self) -> dict[str, str]:
        if config.HIMALAYAS_API_KEY:
            return {"Authorization": f"Bearer {config.HIMALAYAS_API_KEY}"}
        return {}

    @retry_on_http_errors(max_attempts=10, min_wait=1.5, max_wait=20)
    def _make_request(
        self, client: httpx.Client, params: dict[str, Any]
    ) -> dict[str, Any]:
        return client.get(self.url, params=params).json()

    def get_items(self, jobs_data) -> list:
        return jobs_data
