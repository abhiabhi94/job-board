# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

A job board aggregator that scrapes multiple job portals (WeWorkRemotely, Remotive, Python.org, Himalayas, Work At A Startup, Wellfound, LinkedIn) and filters them based on preferences like keywords, salary, and location. Built with Python/Flask backend and PostgreSQL database.

## Development Setup

```sh
# Install development dependencies
pip install -e ".[dev]"

# Install pre-commit hooks
pre-commit install

# Install JavaScript dependencies (for JS tests)
npm install

# Setup PostgreSQL database
job-board setup-db

# Run database migrations
alembic upgrade head
```

## Common Commands

### Running the Application

```sh
# Run the Flask development server
job-board runserver

# Run in debug mode
job-board runserver -d

# Run on specific host/port
job-board runserver -h 0.0.0.0 -p 8000
```

### Fetching Jobs

```sh
# Fetch jobs from all portals
job-board fetch

# Fetch from specific portals only
job-board fetch -I weworkremotely -I python_dot_org

# Exclude specific portals
job-board fetch -E wellfound -E work_at_a_startup

# Drop into pdb on exception (debugging)
job-board fetch --pdb
```

### Job Scheduler

```sh
# Start the scheduler (runs jobs per their cron schedules)
job-board scheduler start

# List all registered jobs
job-board scheduler list-jobs

# Run a specific job manually
job-board scheduler run-job fetch_jobs_daily

# Remove all scheduled jobs (useful before deployment)
job-board scheduler remove-jobs
```

### Testing

```sh
# Run Python tests
ENV=test pytest

# Run single test file
ENV=test pytest tests/test_models.py

# Run single test function
ENV=test pytest tests/test_models.py::test_function_name

# Run with coverage
ENV=test coverage run && coverage report

# Run JavaScript tests
npm run test:run

# Run JS tests with coverage
npm run test:coverage

# Run JS tests in watch mode
npm test
```

### Database Migrations

```sh
# Create a new migration
alembic revision --autogenerate -m "description of changes"

# Apply migrations
alembic upgrade head

# Rollback one migration
alembic downgrade -1

# Show migration history
alembic history
```

### CSS Development

```sh
# Build Tailwind CSS manually
bash scripts/build-tailwind.sh
```

**Note**: Pre-commit hooks automatically build CSS when templates change. In development (`ENV=dev`), Tailwind CDN is used; production uses optimized local CSS.

### Code Quality

```sh
# Run all pre-commit hooks manually
pre-commit run --all-files

# Run specific hook
pre-commit run ruff --all-files
```

## Architecture

### Portal System

All job portals inherit from `BasePortal` (in `job_board/portals/base.py`). Each portal implements:
- `make_request()`: Fetch data from the portal
- `get_items()`: Extract job items from response
- Portal-specific parser class inheriting from `JobParser`

Portals auto-register via `__init_subclass__` into the `PORTALS` dictionary using their `portal_name` attribute.

**Important portal-specific notes**:
- **WeWorkRemotely**: RSS feed via httpx; job detail pages via `browser_client` (curl_cffi impersonating Chrome; Cloudflare 403s httpx's TLS fingerprint)
- **Wellfound**: `browser_client`/`async_browser_client` (curl_cffi) through `WELLFOUND_PROXY`, a free Cloudflare WARP SOCKS5 proxy (`warp-proxy` service, set up by `infra/playbook.yml`), because Wellfound's Cloudflare blocks datacenter IPs. Detail pages are spaced by `WELLFOUND_DETAIL_DELAY` (default 0.75 s) to stay under its ~80/min rate limit. See `scrapfly-alternative.md`
- **LinkedIn**: Uses the undocumented logged-out job search endpoints; searches remote jobs from the last 24 hours using `LINKEDIN_KEYWORDS`/`LINKEDIN_LOCATION`, capped at `LINKEDIN_MAX_PAGES` pages to stay under rate limits
- **Work At A Startup**: Gets a fresh, day-long Algolia search key from the logged-in `/companies` page (`window.AlgoliaOpts`, needs `WORK_AT_A_STARTUP_COOKIE`), pages through the jobs matching `WORK_AT_A_STARTUP_FILTERS`, and reads each new job's detail page (Inertia `data-page` props) for the salary
- **Wellfound**: Needs many requests and may block busy clients, so it is scheduled separately, once a day at noon

### Dependencies

Python dependencies are declared in `pyproject.toml` and locked, with hashes, in `uv.lock`. Run `uv lock` after changing `pyproject.toml`; CI runs `uv sync --locked` and fails if the lock is stale. Production installs only the hashed pins (`uv export` → `pip install --require-hashes`) plus the app wheel built in the deploy workflow.

Dependabot (`.github/dependabot.yml`) opens one weekly PR per ecosystem (uv, npm, GitHub Actions) with all its updates grouped. `dependabot-automerge.yml` enables auto-merge unless the PR has a major bump, so it merges once the required checks pass. The Claude review on Dependabot PRs needs `CLAUDE_CODE_OAUTH_TOKEN` in the Dependabot secrets too; without it the review is skipped.

### Database Models

Core models in `job_board/models.py`:
- **Job**: Main job listing with salary, locations, tags, remote status
- **Tag**: Skills/technologies extracted via OpenAI LLM
- **JobTag**: Many-to-many relationship between jobs and tags
- **Payload**: Stores raw job data for debugging

Jobs use case-insensitive unique constraints on links. Location codes validated against ISO 3166 (pycountry).

### Job Parsing & Storage

1. Portal fetches raw data via `make_request()`
2. `get_items()` extracts individual job items
3. `filter_items()` removes old jobs and duplicates (by link)
4. Each item parsed by portal-specific `JobParser` subclass
5. Batch storage via `store_jobs()` using PostgreSQL `INSERT ... ON CONFLICT DO NOTHING`
6. Tags extracted asynchronously by an LLM in batches: `LLM_PROVIDER=openai` (gpt-4o-mini) or `anthropic` (`claude-haiku-5-5`)

### Scheduler System

Uses APScheduler with cron expressions. Jobs registered in `job_board/schedules.py`:
- Most portals: Run at 1 AM/PM daily (avoiding midnight due to exchange rate API issues)
- Wellfound: Once daily at noon (slow, many requests)
- Tag filling: Every 5 minutes for jobs without tags
- Old job purging: Daily at midnight

The scheduler must import `job_board.schedules` to register jobs globally.

### Flask Application

Single-file Flask app (`job_board/views.py`) with these routes:
- `/`: HTML job board with pagination and filtering
- `/.json`: JSON API with same filters
- `/status`, `/status.json`: public health page (`job_board/status.py`). Every portal fetch records a `PortalRun` (status, new jobs, error, Sentry event id); the page shows only the exception type and links to Sentry
- `/connect`: "Use with AI assistants" page with the MCP server URL and setup steps for Claude, Claude Code and other MCP clients (`templates/connect.html`, copy buttons in `static/js/connect.js`). `ProxyFix(x_proto=1)` makes its external URL https behind nginx
- `/mcp`: remote MCP server for any MCP client (Claude custom connectors, ChatGPT, Cursor, ...) (`job_board/mcp_server.py`, a blueprint). Stateless Streamable HTTP with plain JSON responses (no SSE, no sessions), so it runs in the same gunicorn process. Tools: `search_jobs`, `get_job`, `list_tags`; their input schemas come from the pydantic argument models, which also validate the arguments. Speaks the stateless 2026-07-28 revision (`server/discover`, version and client capabilities in `params._meta`, checked against the `MCP-Protocol-Version`/`Mcp-Method`/`Mcp-Name` headers, no `initialize`/`ping`, errors with HTTP 400/404) when that header says so, and the `initialize` handshake (2024-11-05 through 2025-11-25) otherwise. No auth (the data is public), so nginx (`infra/templates/nginx.conf.j2`, `location = /mcp`) rate-limits it per IP (10 r/s, burst 50; generous because hosted assistants call from a few shared IPs) and caps bodies at 64 KB, like the app does

Query logic separated into `job_board/query.py` for reusability (sort options in `ORDER_BY`, `keyword` and `portals` filters, `get_job`, `list_tags` are shared by the views and the MCP tools).

### Configuration

All config in `job_board/config.py`, loaded from `.env` (or `.test.env` when `ENV=test`).
Secrets are read with `get_secret()`: in production, systemd passes a read-only DigitalOcean token as an encrypted credential (`$CREDENTIALS_DIRECTORY/do_secrets_token`), and secrets come from DigitalOcean Secrets Manager (`job_board/secret_manager.py`), fetched once per process at import. Without that credential (local, tests) they come from the environment.

**Critical environment variables**:
- `DATABASE_URL`: PostgreSQL connection string. The driver is psycopg (v3), SQLAlchemy's default for `postgresql://`; URLs naming the old `postgresql+psycopg2://` driver are rewritten to it
- `LLM_PROVIDER` (`openai` | `anthropic`) with `OPENAI_API_KEY` / `ANTHROPIC_API_KEY`: tag extraction (`ANTHROPIC_MODEL` defaults to `claude-haiku-5-5`)
- `WORK_AT_A_STARTUP_COOKIE`: Session cookie for Work At A Startup
- `ENV`: Set to `dev` for development, `test` for testing (auto-drops into pdb on exceptions)

## Important Patterns

### Location Handling

Locations stored as ISO 3166 codes (alpha-2 for countries, subdivision codes for states/provinces). Use `pycountry` for validation. Database enforces valid codes via CHECK constraint.

### Salary Handling

Salaries stored as `Numeric` type. Database constraints:
- Both min/max must be non-negative
- max_salary >= min_salary
- Nullable (many jobs don't list salary)

### Testing

Tests use `.test.env` for configuration. Database interactions should use fixtures from `tests/conftest.py`. Mock external APIs (portals, OpenAI) using `respx` for HTTP mocking.

### Pre-commit Hooks

Three custom hooks:
1. `encrypt-app-secrets`: Encrypts sensitive files with Ansible Vault
2. `build-tailwind-css`: Auto-builds CSS when templates change
3. `generate-js-test-module`: Generates test module from main.js

Never commit unformatted Python code - pre-commit runs `ruff` and `reorder-python-imports` automatically.

## Code Style

- Python 3.13+ required
- Line length: 88 characters (Ruff)
- Coverage requirement: 98% minimum
- Use type hints (see existing code for patterns)
- Pre-compiled regex patterns as constants
- No blanket try-except blocks

## Pre-Development Checklist

**IMPORTANT: Before making any code changes, always run:**

1. **Linting checks** to ensure code quality:
   ```bash
   pre-commit run --all-files
   ```

2. **Tests** to ensure nothing is broken:
   ```bash
   ENV=test pytest
   ```

This ensures that your changes don't introduce linting issues or break existing functionality.

## Code Quality and Linting

### Pre-commit Hooks

This project uses pre-commit hooks to automatically check code quality before commits. The hooks are configured in `.pre-commit-config.yaml`.

#### Available Hooks

1. **trailing-whitespace** - Removes trailing whitespace
2. **end-of-file-fixer** - Ensures files end with a newline
3. **check-yaml** - Validates YAML files
4. **check-added-large-files** - Prevents committing large files
5. **ruff** - Python linter with auto-fix
6. **ruff-format** - Python code formatter
7. **reorder-python-imports** - Sorts imports alphabetically
8. **yamlfmt** - Formats YAML files in `infra/` directory
9. **terraform_fmt** - Formats Terraform files in `infra/` directory

#### Running Pre-commit Hooks

```bash
# Install hooks (run once after cloning)
pre-commit install

# Run all hooks on all files
pre-commit run --all-files

# Run all hooks on staged files only
pre-commit run

# Run a specific hook
pre-commit run ruff --all-files
pre-commit run ruff-format --all-files

# Skip hooks for a commit (NOT RECOMMENDED)
git commit --no-verify
```

## Git Workflow

- **One commit per PR.** Squash follow-up fixes (review changes, lint fixes, rebases) into that commit instead of stacking new ones. Separate commits are fine only for small, independent changes that make sense on their own.

## Writing Tests

### Best Practices

1. **Follow existing patterns** - Review similar tests in the codebase for consistency before writing new ones
2. **Prefer function-based tests** - Use function-based tests (not class-based)
3. **Put imports at the top** - All imports should be at the beginning of the file
4. **No redundant docstrings/comments** - Don't add docstrings that just repeat the test name, or comments where code is self-explanatory
5. **Verify actual behavior** - Don't write placeholder tests; tests should verify real functionality
6. **Focus on unit tests** - Write unit tests for custom code; use integration tests only when necessary (use judgment)
7. **Cover branches** - Test all code branches, but don't test Django or third-party library logic
8. **Use respx for mocking** - When mocking external HTTP requests, use the `respx` fixture
9. **Minimal code in context managers** - Only put the mocked execution inside context managers, not assertions
10. **Don't test third-party functionality** - Only test code written as part of this project, not Python/Django internals
11. **Use fixtures wisely** - Use fixtures for reusable or large data; move reusable fixtures to `conftest.py`
12. **Avoid duplicate testing** - Don't test the same functionality repeatedly; use patching or Django testing tools instead
