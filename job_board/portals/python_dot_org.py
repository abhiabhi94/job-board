from datetime import datetime
from datetime import timezone

from httpx import codes
from httpx import HTTPStatusError
from lxml import html
from lxml import objectify

from job_board.portals.base import BasePortal
from job_board.portals.parser import Job
from job_board.portals.parser import JobParser
from job_board.portals.parser import Money
from job_board.portals.parser import SalaryRange
from job_board.utils import get_iso2
from job_board.utils import http_client


class Parser(JobParser):
    def get_link(self):
        return self.item.link.text

    def get_title(self):
        return self.item.title.text

    def get_description(self):
        return self.item.description.text

    def get_locations(self):
        description = self.get_description()
        # First line contains location
        location = description.split("\n")[0]
        return self.parse_locations(location)

    @staticmethod
    def parse_locations(location: str) -> list[str]:
        iso_codes = []
        for location in location.split(","):
            if iso_code := get_iso2(location):
                iso_codes.append(iso_code)
        return iso_codes

    def get_is_remote(self):
        locations = self.get_locations()
        locations = list(map(str.lower, locations))
        return (
            "remote" in locations
            or "worldwide" in locations
            or "anywhere" in locations
            or "global" in locations
        )

    def get_extra_info(self) -> html.HtmlElement | None:
        link = self.get_link()
        with http_client() as client:
            try:
                response = client.get(link)
            except HTTPStatusError as e:
                # The feed keeps listing jobs whose page has been taken down.
                if e.response.status_code == codes.NOT_FOUND:
                    return None
                raise

        return html.fromstring(response.content)

    def validate_recency(self, cutoff_date: datetime | None = None) -> bool:
        if self.extra_info is None:
            return False
        return super().validate_recency(cutoff_date)

    def get_posted_on(self):
        detail_page = self.extra_info
        if detail_page is None:
            return None
        try:
            (time_tag,) = detail_page.cssselect("time[datetime]")
        except ValueError:
            return None
        else:
            date_str = time_tag.get("datetime")
            return datetime.fromisoformat(date_str).astimezone(timezone.utc)

    def get_salary_range(self):
        # Most of the jobs don't have a salary
        # No direct way to get the salary from the rss feed
        return SalaryRange(
            min_salary=Money(currency=None, amount=None),
            max_salary=Money(currency=None, amount=None),
        )

    def get_tags(self):
        tags = ["python"]
        detail_page = self.extra_info
        try:
            (tag_element,) = detail_page.cssselect(".job-tags > .listing-job-type")
        except ValueError:
            job_tags = []
        else:
            job_tags = tag_element.text_content().strip().split(", ")

        return tags + job_tags

    def get_company_name(self) -> str | None:
        detail_page = self.extra_info
        return self._get_company_name(detail_page)

    @staticmethod
    def _get_company_name(detail_page) -> str | None:
        try:
            (company_element,) = detail_page.cssselect(
                ".listing-company-name > .company-name"
            )
        except ValueError:
            return None
        else:
            return company_element.text_content()


class PythonDotOrg(BasePortal):
    portal_name = "python"
    base_url = "https://www.python.org"
    display_name = "Python.org"
    jobs_url = f"{base_url}/jobs/"
    url = f"{base_url}/jobs/feed/rss/"
    api_data_format = "xml"
    parser_class = Parser

    def make_request(self):
        with http_client() as client:
            response = client.get(self.url)

        return objectify.fromstring(response.content)

    def get_items(self, data) -> list[Job]:
        # The RSS feed contains a list of items
        # Each item is a job posting
        return data.channel.item
