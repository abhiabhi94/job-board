# Loads app secrets from DigitalOcean Secrets Manager.
# Kept free of other job_board imports, since config imports this module.
import httpx
from tenacity import retry
from tenacity import retry_if_exception
from tenacity import stop_after_attempt
from tenacity import wait_exponential

SECRETS_API_URL = "https://api.digitalocean.com/v2/security/secrets/{name}"
SECRETS_API_TIMEOUT = 10  # seconds


def _is_retryable(exc: BaseException) -> bool:
    if isinstance(exc, httpx.TransportError):
        return True
    if isinstance(exc, httpx.HTTPStatusError):
        status_code = exc.response.status_code
        return status_code == 429 or status_code >= 500
    return False


@retry(
    retry=retry_if_exception(_is_retryable),
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=1, max=10),
    reraise=True,
)
def fetch_secrets(*, token: str, name: str, region: str) -> dict[str, str]:
    """Return the key-value pairs stored in the secret ``name``."""
    response = httpx.get(
        SECRETS_API_URL.format(name=name),
        params={"region": region},
        headers={"Authorization": f"Bearer {token}"},
        timeout=SECRETS_API_TIMEOUT,
    )
    response.raise_for_status()
    body = response.json()
    if "values" not in body:
        # only the field names, never the body: it may hold secret values.
        raise RuntimeError(
            f"Unexpected response for secret {name!r}, fields: {sorted(body)}"
        )
    return body["values"]
