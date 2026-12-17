### Introduction

A job board, this was initially built out of boring job hunting.
This basically scans through different portals and based upon the
preferences like keywords, salary, location etc., and shows the jobs that match
your preference.

### Portals Integrated
- [WeWorkRemotely](https://weworkremotely.com)
- [Remotive](https://remotive.com)
- [Python](https://python.org)
- [Himalayas](https://himalayas.app)
- [Work At A Startup](https://workatastartup.com)
- [Wellfound](https://wellfound.com)
- [LinkedIn](https://www.linkedin.com/jobs)

### Configurations
Most configurations can be set through a `.env` file. All configurations
can be found in [`job_board/config.py`](./job_board/config.py) file.


### API
The API endpoint is `/.json`.
All filters that are available on the UI are also available on the JSON.

### Use it from an AI assistant
The job board is also a remote [MCP](https://modelcontextprotocol.io) server
(Streamable HTTP, no sign-in), so you can search jobs from any MCP client:
Claude, ChatGPT, Cursor, VS Code, Gemini CLI and others. The site's
[Use with AI assistants](https://job-board.xyz/connect) page has the same setup
steps with copy buttons:

```
https://job-board.xyz/mcp
```

- **claude.ai / Claude Desktop**: Settings → Connectors → Add custom connector,
  give it a name (e.g. "Job Board") and the URL above. No sign-in is needed.
  Then turn it on in a chat from the tools menu.
- **Claude Code**: `claude mcp add --transport http job-board https://job-board.xyz/mcp`
- **Other apps**: add the URL as a remote MCP server in the app's MCP or
  connector settings. JSON configs usually look like
  `{"mcpServers": {"job-board": {"url": "https://job-board.xyz/mcp"}}}`, but
  the key names vary by app.

Then ask your assistant things like *"Find remote Python backend jobs paying over $150k
posted this week"*. The tools are read-only:

- `search_jobs`: keyword, tags, portals, minimum salary, remote, country,
  posted within N days, sort and pagination; returns compact results with links.
- `get_job`: one job's full description, by id or link.
- `list_tags`: the most common tags, to filter `search_jobs` by.

### CLI
- Most options should be available using the `--help` flag.

```sh
job-board --help
```

- Running the webserver in debug mode.
```sh
job-board runserver -d
```

- Fetching the jobs immediately

```sh
job-board fetch
```

- Run it for only specific portals(_include_ these portals)
```sh
job-board fetch -I weworkremotely -I python_dot_org
```

- Run it for all portals, but _exclude_ some(maybe the portal is down, etc)
```sh
job-board fetch -E wellfound -E work_at_a_startup
```

- Start the job scheduler (runs jobs according to their cron schedules)

```sh
job-board scheduler start
```

- List all registered scheduled jobs

```sh
job-board scheduler list-jobs
```

- Run a specific job manually

```sh
job-board scheduler run-job fetch_jobs_daily
```

- Remove all scheduled jobs (useful before deployment)

```sh
job-board scheduler remove-jobs
```

### Tests

#### Python Tests
```sh
ENV=test pytest
```

#### JavaScript Tests
```sh
# Install JavaScript dependencies first
npm install

# Run JavaScript tests
npm run test:run

# Run with coverage
npm run test:coverage
```

### Contributing

- Please use global `gitignore`, rather than adding a `gitignore` to the repository.
A writeup illustrating the reasoning behind this decision: https://sebastiandedeyne.com/setting-up-a-global-gitignore-file/

#### Installing development version
```sh
pip install -e ".[dev]"
pre-commit install
```

#### CSS Development
- **Development**: Uses Tailwind CDN (set `ENV=dev`)
- **Production**: Uses optimized local CSS
- Pre-commit hooks auto-build CSS when templates change
- Manual build: `bash scripts/build-tailwind.sh`

#### Integrations Per Portal

The below text is mostly written as a note to future me.
In hope, that it helps to debug in case of an issue.

##### [WeWorkRemotely](https://weworkremotely.com)

- They have a [public RSS feed](https://weworkremotely.com/remote-job-rss-feed),
which is fetched directly. The detail page of every job is fetched as well,
for the salary, skills, locations and company name.


##### [Remotive](https://remotive.com)
- Although, they have API for fetching jobs, the data is pretty unstructured.

##### [Python](https://python.org)
- They have a public RSS feed, so the integration is mostly straightforward.


#### [Himalayas](https://himalayas.app)
- They have a public API, so the integration is straightforward.


#### [Wellfound](https://wellfound.com)
- They have special mechanisms setup to stop scripts from scraping
  their website.
- Requests are made directly, with browser like headers(`BROWSER_USER_AGENT`),
  since the default user agent of the HTTP client gets a 403.
    - The pages are fetched in small batches(`WELLFOUND_REQUESTS_BATCH_SIZE`)
      and 403s are retried with a backoff, since they may still block clients
      that send too many requests.
    - Total pages to scrape maybe around 50.


#### [LinkedIn](https://www.linkedin.com/jobs)
- Uses the endpoints that power the job search for logged out users,
  so no account or API key is needed.
    - They are not documented, so they may change without a notice.
    - Automated access is against LinkedIn's terms of service, so they
      may also block it.
- Only remote jobs posted in the last 24 hours are searched for, using
  `LINKEDIN_KEYWORDS`(default: `software engineer`) and
  `LINKEDIN_LOCATION`(default: `Worldwide`).
- At most `LINKEDIN_MAX_PAGES`(default: 10, with 10 jobs each) are fetched,
  since they start rate limiting after that. The detail page of every new job
  is fetched as well, for the description and salary.
- Skills aren't listed, so the tags are filled in later using a LLM.


#### [Work At A Startup](https://workatastartup.com)
- Jobs are searched on their Algolia index, with every page fetched.
  The search key is only given to logged in users and expires in a day, so the
  session cookie(`WORK_AT_A_STARTUP_COOKIE`, the `_sso.key` cookie
  after logging in) is used to get a fresh key from `/companies` on every run.
- `WORK_AT_A_STARTUP_FILTERS`(default:
  `(role:eng) AND (remote:yes OR remote:only)`) narrows the jobs, with
  attributes like `eng_type`, `us_visa_required`, `job_type` and `has_salary`.
- The search has no salary amount, so the detail page of every new job is
  fetched for it.
