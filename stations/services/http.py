"""Small JSON-over-HTTP helper with timeouts and retries."""

from __future__ import annotations

import logging
import time
from typing import Any

import requests
from django.conf import settings

logger = logging.getLogger(__name__)

DEFAULT_ATTEMPTS = 3
BACKOFF_SECONDS = 1.0


class UpstreamError(RuntimeError):
    """Base class for upstream HTTP failures."""


class UpstreamClientError(UpstreamError):
    """The upstream service rejected the request (4xx)."""


class UpstreamServerError(UpstreamError):
    """The upstream service is unavailable (5xx, 429, network)."""


def get_json(
    url: str,
    params: dict[str, Any] | None = None,
    *,
    session: requests.Session | None = None,
    attempts: int = DEFAULT_ATTEMPTS,
    timeout: tuple[float, float] | None = None,
) -> Any:
    """GET a URL and return its JSON body.

    Retries network errors, 429s and 5xx responses. A 4xx response is raised
    immediately as ``UpstreamClientError`` because retrying it will not help.
    """
    session = session or requests.Session()
    if timeout is None:
        timeout = (settings.HTTP_TIMEOUT_CONNECT, settings.HTTP_TIMEOUT_READ)
    headers = {"User-Agent": settings.HTTP_USER_AGENT}

    last_error: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            response = session.get(
                url,
                params=params,
                timeout=timeout,
                headers=headers,
            )
        except requests.RequestException as exc:
            last_error = exc
            logger.warning("request failed (%s/%s): %s", attempt, attempts, exc)
        else:
            if response.status_code == 429 or response.status_code >= 500:
                last_error = UpstreamServerError(
                    f"{url} returned HTTP {response.status_code}"
                )
                logger.warning(
                    "server error (%s/%s): HTTP %s",
                    attempt,
                    attempts,
                    response.status_code,
                )
            elif response.status_code >= 400:
                raise UpstreamClientError(
                    f"{url} returned HTTP {response.status_code}"
                )
            else:
                try:
                    return response.json()
                except ValueError as exc:
                    last_error = exc
                    logger.warning(
                        "invalid JSON (%s/%s): %s", attempt, attempts, exc
                    )

        if attempt < attempts:
            time.sleep(BACKOFF_SECONDS * attempt)

    if isinstance(last_error, UpstreamError):
        raise last_error
    raise UpstreamServerError(f"Request to {url} failed: {last_error}") from last_error
