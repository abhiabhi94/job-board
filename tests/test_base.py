from unittest import mock

import httpx
import pytest

from job_board.portals import base
from job_board.portals.base import BasePortal
from job_board.portals.base import MAX_CONSECUTIVE_JOB_FAILURES


def test_abstract_methods():
    with pytest.raises(NotImplementedError):
        BasePortal().make_request()

    with pytest.raises(NotImplementedError):
        BasePortal().get_items(response={})


def _portal(monkeypatch, outcomes):
    """A portal whose items are `outcomes`: a job, or an exception to raise."""

    class Parser:
        def __init__(self, *, item, api_data_format):
            self.item = item

        def get_link(self):
            return f"https://example.com/{self.item}"

        def get_job(self):
            if isinstance(self.item, Exception):
                raise self.item
            return self.item

    portal = BasePortal()
    portal.portal_name = "fake"
    portal.api_data_format = "json"
    portal.parser_class = Parser
    monkeypatch.setattr(portal, "make_request", lambda: None)
    monkeypatch.setattr(portal, "get_items", lambda response: outcomes)
    monkeypatch.setattr(portal, "filter_items", lambda items: items)
    return portal


def test_fetch_jobs_skips_jobs_whose_page_fails(monkeypatch):
    error = httpx.ConnectTimeout("timed out")
    portal = _portal(monkeypatch, ["job-1", error, None, "job-2"])

    with mock.patch.object(base, "log_to_sentry") as mocked_log:
        assert portal.fetch_jobs() == ["job-1", "job-2"]

    mocked_log.assert_called_once_with(
        error,
        "fetch_jobs",
        tags={"portal": "fake", "job_link": f"https://example.com/{error}"},
    )


def test_fetch_jobs_fails_when_pages_keep_failing(monkeypatch):
    errors = [httpx.ConnectTimeout("timed out")] * MAX_CONSECUTIVE_JOB_FAILURES
    portal = _portal(monkeypatch, ["job-1", *errors, "job-2"])

    with (
        mock.patch.object(base, "log_to_sentry"),
        pytest.raises(httpx.ConnectTimeout),
    ):
        portal.fetch_jobs()


def test_fetch_jobs_success_resets_consecutive_failures(monkeypatch):
    errors = [httpx.ConnectTimeout("timed out")] * (MAX_CONSECUTIVE_JOB_FAILURES - 1)
    portal = _portal(monkeypatch, [*errors, "job-1", *errors, "job-2"])

    with mock.patch.object(base, "log_to_sentry"):
        assert portal.fetch_jobs() == ["job-1", "job-2"]


def test_fetch_jobs_fails_when_every_page_fails(monkeypatch):
    portal = _portal(monkeypatch, [httpx.ConnectTimeout("timed out")])

    with pytest.raises(httpx.ConnectTimeout):
        portal.fetch_jobs()


def test_fetch_jobs_raises_other_errors(monkeypatch):
    portal = _portal(monkeypatch, ["job-1", KeyError("title")])

    with pytest.raises(KeyError):
        portal.fetch_jobs()
