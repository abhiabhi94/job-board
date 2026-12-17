import json
from datetime import timedelta

import pytest
from freezegun import freeze_time

from job_board.mcp_server import CACHE_TTL_MS
from job_board.mcp_server import DESCRIPTION_LENGTH
from job_board.mcp_server import INSTRUCTIONS
from job_board.mcp_server import MAX_BATCH_SIZE
from job_board.mcp_server import MAX_REQUEST_BYTES
from job_board.mcp_server import SERVER_INFO
from job_board.mcp_server import SNIPPET_LENGTH
from job_board.mcp_server import SUPPORTED_PROTOCOL_VERSIONS
from job_board.models import Job
from job_board.models import store_jobs
from job_board.portals.parser import Job as JobListing
from job_board.utils import utcnow_naive
from job_board.views import app as flask_app

now = utcnow_naive()


@pytest.fixture
def client():
    flask_app.config["TESTING"] = True
    with flask_app.test_client() as client:
        yield client


@pytest.fixture
def rpc(client):
    def _rpc(method, params=None, request_id=1, headers=None):
        message = {"jsonrpc": "2.0", "id": request_id, "method": method}
        if params is not None:
            message["params"] = params
        return client.post("/mcp", json=message, headers=headers)

    return _rpc


@pytest.fixture
def call_tool(rpc):
    def _call_tool(name, arguments=None):
        response = rpc("tools/call", {"name": name, "arguments": arguments})
        assert response.status_code == 200
        result = response.json["result"]
        if result["isError"]:
            return result["content"][0]["text"]
        return json.loads(result["content"][0]["text"])

    return _call_tool


@pytest.fixture
def jobs(db_session):
    store_jobs(
        [
            JobListing(
                link="https://remotive.com/remote-jobs/python-backend",
                title="Senior Python Backend Engineer",
                company_name="Acme",
                description="Build   APIs.\n" + "x" * 300,
                min_salary=120000,
                max_salary=150000,
                is_remote=True,
                locations=["US"],
                posted_on=now - timedelta(days=2),
                tags=["python", "backend"],
                payload="{}",
            ),
            JobListing(
                link="https://example.com/react",
                title="Frontend Developer",
                company_name="Globex",
                description="React and TypeScript.",
                min_salary=90000,
                is_remote=True,
                posted_on=now - timedelta(days=5),
                tags=["react", "frontend"],
                payload="{}",
            ),
            JobListing(
                link="https://example.com/onsite",
                title="Data Scientist",
                company_name="Initech",
                is_remote=False,
                locations=["DE"],
                posted_on=now - timedelta(days=40),
                tags=["data science", "python"],
                payload="{}",
            ),
        ]
    )
    return {job.link: job.id for job in db_session.query(Job)}


@pytest.mark.parametrize(
    "requested, expected",
    [
        ("2025-06-18", "2025-06-18"),
        ("2024-11-05", "2024-11-05"),
        ("1999-01-01", SUPPORTED_PROTOCOL_VERSIONS[0]),
        (None, SUPPORTED_PROTOCOL_VERSIONS[0]),
    ],
)
def test_initialize(rpc, requested, expected):
    response = rpc(
        "initialize",
        {
            "protocolVersion": requested,
            "capabilities": {},
            "clientInfo": {"name": "test", "version": "1"},
        },
    )

    assert response.status_code == 200
    assert response.headers["Access-Control-Allow-Origin"] == "*"
    assert "Mcp-Session-Id" not in response.headers
    body = response.json
    assert body["jsonrpc"] == "2.0"
    assert body["id"] == 1
    result = body["result"]
    assert result["protocolVersion"] == expected
    assert result["capabilities"] == {"tools": {"listChanged": False}}
    assert result["serverInfo"]["name"] == "job-board"
    assert "search_jobs" in result["instructions"]


def test_ping(rpc):
    response = rpc("ping", request_id="abc")

    assert response.json == {"jsonrpc": "2.0", "id": "abc", "result": {}}


@pytest.mark.parametrize(
    "message",
    [
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 1, "result": {}},
    ],
)
def test_notifications_and_responses_are_accepted(client, message):
    response = client.post("/mcp", json=message)

    assert response.status_code == 202
    assert response.data == b""


def test_list_tools(rpc):
    response = rpc(
        "tools/list", headers={"MCP-Protocol-Version": SUPPORTED_PROTOCOL_VERSIONS[0]}
    )

    tools = {tool["name"]: tool for tool in response.json["result"]["tools"]}
    assert list(tools) == ["search_jobs", "get_job", "list_tags"]
    for tool in tools.values():
        assert tool["description"]
        assert tool["annotations"]["readOnlyHint"] is True
        assert tool["annotations"]["openWorldHint"] is True
        schema = tool["inputSchema"]
        assert schema["type"] == "object"
        assert schema["additionalProperties"] is False
        assert "title" not in schema
        assert all("title" not in prop for prop in schema["properties"].values())

    sort = tools["search_jobs"]["inputSchema"]["properties"]["sort"]
    assert sort["enum"] == ["salary_desc", "posted_on_desc", "created_at_desc"]
    assert "$ref" not in sort
    assert "$defs" not in tools["search_jobs"]["inputSchema"]


def test_search_jobs_defaults(jobs, call_tool):
    with freeze_time(now):
        result = call_tool("search_jobs")

    assert result["total"] == 2
    assert result["page"] == 1
    assert result["has_more"] is False
    assert result["jobs"] == [
        {
            "id": jobs["https://remotive.com/remote-jobs/python-backend"],
            "title": "Senior Python Backend Engineer",
            "company": "Acme",
            "link": "https://remotive.com/remote-jobs/python-backend",
            "salary": {"currency": "USD", "min": 120000, "max": 150000},
            "remote": True,
            "locations": ["US"],
            "tags": ["backend", "python"],
            "posted_on": (now - timedelta(days=2)).date().isoformat(),
            "portal": "Remotive",
            "snippet": "Build APIs. " + "x" * (SNIPPET_LENGTH - 13) + "…",
        },
        {
            "id": jobs["https://example.com/react"],
            "title": "Frontend Developer",
            "company": "Globex",
            "link": "https://example.com/react",
            "salary": {"currency": "USD", "min": 90000},
            "remote": True,
            "tags": ["frontend", "react"],
            "posted_on": (now - timedelta(days=5)).date().isoformat(),
            "snippet": "React and TypeScript.",
        },
    ]


@pytest.mark.parametrize(
    "arguments, expected_links",
    [
        ({"keyword": "python"}, ["python-backend"]),
        ({"keyword": "GLOBEX"}, ["react"]),
        ({"keyword": "data science", "remote": None}, ["onsite"]),
        ({"keyword": "100%"}, []),
        ({"tags": ["react", "backend"]}, ["python-backend", "react"]),
        ({"min_salary": 100000}, ["python-backend"]),
        (
            {"min_salary": 100000, "include_without_salary": True, "remote": None},
            ["python-backend", "onsite"],
        ),
        ({"remote": False}, ["onsite"]),
        ({"portals": ["remotive", "linkedin"], "remote": None}, ["python-backend"]),
        ({"portals": ["himalayas"]}, []),
        ({"portals": []}, ["python-backend", "react"]),
        ({"remote": None, "posted_within_days": 30}, ["python-backend", "react"]),
        ({"remote": None, "location": "de"}, ["react", "onsite"]),
        ({"remote": None, "location": None}, ["python-backend", "react", "onsite"]),
        (
            {"sort": "salary_desc", "remote": None},
            ["python-backend", "react", "onsite"],
        ),
    ],
)
def test_search_jobs_filters(jobs, call_tool, arguments, expected_links):
    with freeze_time(now):
        result = call_tool("search_jobs", arguments)

    links = [job["link"].rsplit("/", 1)[-1] for job in result["jobs"]]
    assert links == expected_links
    assert result["total"] == len(expected_links)


def test_search_jobs_pagination(jobs, call_tool):
    with freeze_time(now):
        first = call_tool("search_jobs", {"limit": 1})
        second = call_tool("search_jobs", {"limit": 1, "page": 2})

    assert first["total"] == second["total"] == 2
    assert first["has_more"] is True
    assert second["has_more"] is False
    assert first["jobs"][0]["link"] == "https://remotive.com/remote-jobs/python-backend"
    assert second["jobs"][0]["link"] == "https://example.com/react"


@pytest.mark.parametrize(
    "arguments, error",
    [
        ({"location": "XX"}, "location: Value error, must be an ISO 3166-1"),
        ({"limit": 100}, "limit: Input should be less than or equal to 25"),
        ({"sort": "random"}, "sort: Input should be"),
        ({"salary": 1}, "salary: Extra inputs are not permitted"),
        ({"portals": ["python_dot_org"]}, "portals.0: Input should be 'himalayas'"),
    ],
)
def test_search_jobs_invalid_arguments(db_session, call_tool, arguments, error):
    result = call_tool("search_jobs", arguments)

    assert result.startswith(f"Invalid arguments: {error}")


def test_get_job(jobs, call_tool):
    job_id = jobs["https://remotive.com/remote-jobs/python-backend"]

    by_id = call_tool("get_job", {"id": job_id})
    by_link = call_tool(
        "get_job", {"link": "HTTPS://remotive.com/remote-jobs/python-backend"}
    )

    assert by_id == by_link
    assert by_id["id"] == job_id
    assert by_id["title"] == "Senior Python Backend Engineer"
    assert by_id["description"] == "Build APIs. " + "x" * 300
    assert "snippet" not in by_id


def test_get_job_truncates_long_description(db_session, call_tool):
    store_jobs(
        [
            JobListing(
                link="https://example.com/long",
                title="Long",
                description="y" * (DESCRIPTION_LENGTH + 10),
                max_salary=80000,
                posted_on=now,
                tags=["python"],
                payload="{}",
            )
        ]
    )

    result = call_tool("get_job", {"link": "https://example.com/long"})

    assert len(result["description"]) == DESCRIPTION_LENGTH
    assert result["description"].endswith("…")
    assert result["salary"] == {"currency": "USD", "max": 80000}
    assert "description" in result


def test_get_job_not_found(db_session, call_tool):
    db_session.add(Job(link="https://example.com/old", title="Old", is_active=False))
    db_session.flush()

    assert call_tool("get_job", {"id": 123456}) == (
        "No active job found. It may have expired."
    )
    assert call_tool("get_job", {"link": "https://example.com/old"}) == (
        "No active job found. It may have expired."
    )


@pytest.mark.parametrize("arguments", [{}, {"id": 1, "link": "https://x.com"}])
def test_get_job_needs_one_identifier(call_tool, arguments):
    result = call_tool("get_job", arguments)

    assert result == (
        "Invalid arguments: arguments: Value error, give exactly one of 'id' or 'link'"
    )


def test_list_tags(jobs, call_tool):
    with freeze_time(now):
        result = call_tool("list_tags", {"limit": 3})

    assert result == {
        "tags": [
            {"name": "python", "jobs": 2},
            {"name": "backend", "jobs": 1},
            {"name": "data science", "jobs": 1},
        ]
    }


@pytest.mark.parametrize("name", ["delete_jobs", ["search_jobs"]])
def test_unknown_tool(rpc, name):
    response = rpc("tools/call", {"name": name})

    assert response.json["error"] == {
        "code": -32602,
        "message": f"Unknown tool: {name}",
    }


def test_search_jobs_includes_untagged_jobs(jobs, call_tool):
    store_jobs(
        [
            JobListing(
                link="https://example.com/untagged",
                title="Stripe Platform Engineer",
                is_remote=True,
                posted_on=now,
                payload="{}",
            )
        ]
    )

    with freeze_time(now):
        everything = call_tool("search_jobs")
        by_keyword = call_tool("search_jobs", {"keyword": "stripe"})
        by_tag = call_tool("search_jobs", {"tags": ["python"]})

    assert everything["total"] == 3
    assert everything["jobs"][0]["link"] == "https://example.com/untagged"
    assert "tags" not in everything["jobs"][0]
    assert [job["link"] for job in by_keyword["jobs"]] == [
        "https://example.com/untagged"
    ]
    assert "https://example.com/untagged" not in [job["link"] for job in by_tag["jobs"]]


@pytest.mark.parametrize("sort", ["posted_on_desc", "salary_desc", "created_at_desc"])
def test_search_jobs_pages_are_stable_on_ties(db_session, call_tool, sort):
    store_jobs(
        [
            JobListing(
                link=f"https://example.com/tie-{i}",
                title=f"Tie {i}",
                posted_on=now,
                tags=["python"],
                payload="{}",
            )
            for i in range(4)
        ]
    )

    with freeze_time(now):
        pages = [
            call_tool(
                "search_jobs",
                {"limit": 2, "page": page, "sort": sort, "remote": None},
            )
            for page in (1, 2)
        ]

    ids = [job["id"] for page in pages for job in page["jobs"]]
    assert ids == sorted(ids, reverse=True)
    assert len(set(ids)) == 4


def test_unknown_method(rpc):
    response = rpc("resources/list")

    assert response.status_code == 200
    assert response.json == {
        "jsonrpc": "2.0",
        "id": 1,
        "error": {"code": -32601, "message": "Method not found: resources/list"},
    }


def test_params_must_be_an_object(rpc):
    response = rpc("tools/call", ["search_jobs"])

    assert response.json["error"] == {
        "code": -32602,
        "message": "params must be an object",
    }


@pytest.mark.parametrize(
    "message",
    [
        "not an object",
        {"id": 1, "method": "ping"},
        {"jsonrpc": "2.0", "id": None, "method": "ping"},
        {"jsonrpc": "2.0", "id": 1, "method": 5},
        {"jsonrpc": "2.0", "id": True, "method": "ping"},
    ],
)
def test_invalid_request(client, message):
    response = client.post("/mcp", json=message)

    assert response.status_code == 200
    assert response.json["error"] == {"code": -32600, "message": "Invalid Request"}


@pytest.mark.parametrize("body", ["{not json", "[" * 60000])
def test_parse_error(client, body):
    response = client.post("/mcp", data=body, content_type="application/json")

    assert response.status_code == 400
    assert response.json == {
        "jsonrpc": "2.0",
        "id": None,
        "error": {"code": -32700, "message": "Parse error"},
    }


def test_unsupported_protocol_version_header(rpc):
    response = rpc("server/discover", headers={"MCP-Protocol-Version": "2099-01-01"})

    assert response.status_code == 400
    assert response.json["error"] == {
        "code": -32022,
        "message": "Unsupported protocol version: 2099-01-01",
        "data": {
            "supported": ["2026-07-28", *SUPPORTED_PROTOCOL_VERSIONS],
            "requested": "2099-01-01",
        },
    }


def test_batch(client):
    response = client.post(
        "/mcp",
        json=[
            {"jsonrpc": "2.0", "id": 1, "method": "ping"},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "nope"},
        ],
    )

    assert response.status_code == 200
    assert response.json == [
        {"jsonrpc": "2.0", "id": 1, "result": {}},
        {
            "jsonrpc": "2.0",
            "id": 2,
            "error": {"code": -32601, "message": "Method not found: nope"},
        },
    ]


def test_batch_of_notifications(client):
    response = client.post(
        "/mcp", json=[{"jsonrpc": "2.0", "method": "notifications/initialized"}]
    )

    assert response.status_code == 202


def test_batch_too_large(client):
    message = {"jsonrpc": "2.0", "id": 1, "method": "ping"}

    response = client.post("/mcp", json=[message] * (MAX_BATCH_SIZE + 1))

    assert response.status_code == 400
    assert response.json["error"] == {
        "code": -32600,
        "message": f"Batch too large, at most {MAX_BATCH_SIZE} messages",
    }


def test_request_too_large(client):
    response = client.post(
        "/mcp",
        data="x" * (MAX_REQUEST_BYTES + 1),
        content_type="application/json",
    )

    assert response.status_code == 413


def test_empty_batch(client):
    response = client.post("/mcp", json=[])

    assert response.status_code == 400
    assert response.json["error"] == {"code": -32600, "message": "Empty batch"}


@pytest.mark.parametrize("method", ["get", "delete"])
def test_no_sse_stream_or_sessions(client, method):
    response = getattr(client, method)("/mcp")

    assert response.status_code == 405
    assert response.headers["Allow"] == "POST, OPTIONS"
    assert response.headers["Access-Control-Allow-Origin"] == "*"


def test_cors_preflight(client):
    response = client.options("/mcp")

    assert response.status_code == 204
    assert response.headers["Access-Control-Allow-Origin"] == "*"
    assert "POST" in response.headers["Access-Control-Allow-Methods"]
    assert "MCP-Protocol-Version" in response.headers["Access-Control-Allow-Headers"]


STATELESS_VERSION = "2026-07-28"
STATELESS_META = {
    "io.modelcontextprotocol/protocolVersion": STATELESS_VERSION,
    "io.modelcontextprotocol/clientCapabilities": {},
}


@pytest.fixture
def stateless_rpc(client):
    def _rpc(method, params=None, headers=None, meta=STATELESS_META):
        params = dict(params or {})
        if meta is not None:
            params["_meta"] = meta
        request_headers = {
            "MCP-Protocol-Version": STATELESS_VERSION,
            "Mcp-Method": method,
        }
        if method == "tools/call":
            request_headers["Mcp-Name"] = params.get("name")
        request_headers.update(headers or {})
        message = {"jsonrpc": "2.0", "id": 7, "method": method, "params": params}
        return client.post("/mcp", json=message, headers=request_headers)

    return _rpc


def test_stateless_discover(stateless_rpc):
    response = stateless_rpc("server/discover")

    assert response.status_code == 200
    assert response.json == {
        "jsonrpc": "2.0",
        "id": 7,
        "result": {
            "supportedVersions": [STATELESS_VERSION],
            "capabilities": {"tools": {"listChanged": False}},
            "instructions": INSTRUCTIONS,
            "resultType": "complete",
            "ttlMs": CACHE_TTL_MS,
            "cacheScope": "public",
            "_meta": {"io.modelcontextprotocol/serverInfo": SERVER_INFO},
        },
    }


def test_stateless_list_tools(stateless_rpc):
    result = stateless_rpc("tools/list").json["result"]

    assert [tool["name"] for tool in result["tools"]] == [
        "search_jobs",
        "get_job",
        "list_tags",
    ]
    assert result["resultType"] == "complete"
    assert result["ttlMs"] == CACHE_TTL_MS
    assert result["cacheScope"] == "public"


def test_stateless_call_tool(jobs, stateless_rpc):
    with freeze_time(now):
        response = stateless_rpc(
            "tools/call", {"name": "search_jobs", "arguments": {"limit": 1}}
        )

    assert response.status_code == 200
    result = response.json["result"]
    assert result["isError"] is False
    assert result["resultType"] == "complete"
    assert result["_meta"] == {"io.modelcontextprotocol/serverInfo": SERVER_INFO}
    assert "ttlMs" not in result
    assert json.loads(result["content"][0]["text"])["total"] == 2


@pytest.mark.parametrize(
    "method, params, headers, meta, status, code",
    [
        ("tools/list", None, None, None, 400, -32602),
        (
            "tools/list",
            None,
            None,
            {"io.modelcontextprotocol/protocolVersion": STATELESS_VERSION},
            400,
            -32602,
        ),
        (
            "tools/list",
            None,
            None,
            {**STATELESS_META, "io.modelcontextprotocol/protocolVersion": "x"},
            400,
            -32020,
        ),
        ("tools/list", None, {"Mcp-Method": "tools/call"}, STATELESS_META, 400, -32020),
        (
            "tools/call",
            {"name": "search_jobs"},
            {"Mcp-Name": "get_job"},
            STATELESS_META,
            400,
            -32020,
        ),
        ("tools/call", {"name": "nope"}, None, STATELESS_META, 400, -32602),
        ("initialize", None, None, STATELESS_META, 404, -32601),
        ("ping", None, None, STATELESS_META, 404, -32601),
    ],
)
def test_stateless_errors(stateless_rpc, method, params, headers, meta, status, code):
    response = stateless_rpc(method, params, headers=headers, meta=meta)

    assert response.status_code == status
    assert response.json["id"] == 7
    assert response.json["error"]["code"] == code


def test_stateless_rejects_batches(client):
    response = client.post(
        "/mcp",
        json=[{"jsonrpc": "2.0", "id": 1, "method": "tools/list"}],
        headers={"MCP-Protocol-Version": STATELESS_VERSION},
    )

    assert response.status_code == 400
    assert response.json["error"] == {
        "code": -32600,
        "message": "Batches are not supported",
    }


@pytest.mark.parametrize(
    "message, status",
    [
        ({"jsonrpc": "2.0", "method": "notifications/cancelled"}, 202),
        ({"jsonrpc": "1.0", "id": 1, "method": "tools/list"}, 400),
    ],
)
def test_stateless_non_requests(client, message, status):
    response = client.post(
        "/mcp", json=message, headers={"MCP-Protocol-Version": STATELESS_VERSION}
    )

    assert response.status_code == status
