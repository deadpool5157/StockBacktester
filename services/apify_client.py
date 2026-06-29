"""Client for running the Apify Screener actor."""

from __future__ import annotations

import logging
import os
import time
from pathlib import Path
from typing import Any

import requests
from dotenv import load_dotenv

from config import APIFY_ACTOR_ID


PROJECT_ROOT = Path(__file__).resolve().parent.parent
LOG_DIR = PROJECT_ROOT / "logs"
LOG_FILE = LOG_DIR / "apify_client.log"
ENV_FILE = PROJECT_ROOT / ".env"
APIFY_API_BASE_URL = "https://api.apify.com/v2"
DEFAULT_TIMEOUT_SECONDS = 30
DEFAULT_POLL_INTERVAL_SECONDS = 5
DEFAULT_MAX_WAIT_SECONDS = 600
RETRYABLE_STATUS_CODES = {408, 429, 500, 502, 503, 504}


class ApifyClientError(RuntimeError):
    """Raised when Apify communication fails."""


def _configure_logger() -> logging.Logger:
    """Configure and return the module logger."""
    LOG_DIR.mkdir(parents=True, exist_ok=True)

    logger = logging.getLogger(__name__)
    logger.setLevel(logging.DEBUG)
    logger.propagate = False

    if not logger.handlers:
        formatter = logging.Formatter(
            "%(asctime)s | %(levelname)s | %(name)s | %(message)s"
        )
        file_handler = logging.FileHandler(LOG_FILE, encoding="utf-8")
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)

    return logger


logger = _configure_logger()


def get_apify_token() -> str:
    """Read APIFY_TOKEN from the project .env file."""
    load_dotenv(ENV_FILE)
    token = os.getenv("APIFY_TOKEN")
    if not token:
        raise ApifyClientError("APIFY_TOKEN is missing from .env.")
    return token


def _request_json(
    method: str,
    url: str,
    *,
    token: str,
    json_payload: dict[str, Any] | None = None,
    retries: int = 3,
    timeout: int = DEFAULT_TIMEOUT_SECONDS,
) -> Any:
    """Send an Apify API request with retries for temporary failures."""
    logger.debug("Apify request entry; method=%s url=%s", method, url)
    headers = {"Authorization": f"Bearer {token}"}
    last_error: Exception | None = None

    for attempt in range(1, retries + 1):
        status_code: int | None = None
        response_body = ""
        try:
            response = requests.request(
                method,
                url,
                headers=headers,
                json=json_payload,
                timeout=timeout,
            )
            status_code = response.status_code
            response_body = response.text[:300]
            if response.status_code in RETRYABLE_STATUS_CODES:
                raise ApifyClientError(
                    f"Temporary Apify HTTP error {response.status_code}: {response_body}"
                )

            if response.status_code >= 400:
                raise ApifyClientError(
                    f"Apify HTTP error {response.status_code}: {response_body}"
                )

            if not response.content:
                return None
            return response.json()
        except (requests.RequestException, ApifyClientError) as exc:
            last_error = exc
            if attempt >= retries:
                logger.error(
                    "Apify request failed permanently; method=%s url=%s status_code=%s response_body=%s error=%s",
                    method,
                    url,
                    status_code,
                    response_body,
                    exc,
                )
                break

            delay = 2 ** (attempt - 1)
            logger.warning(
                "Apify request retrying; method=%s url=%s status_code=%s response_body=%s attempt=%s/%s delay_seconds=%s error=%s",
                method,
                url,
                status_code,
                response_body,
                attempt,
                retries,
                delay,
                exc,
            )
            time.sleep(delay)

    raise ApifyClientError(f"Apify request failed after {retries} attempts: {last_error}")


def _extract_data(response_json: Any, context: str) -> dict[str, Any]:
    """Extract Apify's top-level data object from a JSON response."""
    if not isinstance(response_json, dict) or not isinstance(
        response_json.get("data"), dict
    ):
        raise ApifyClientError(f"Unexpected Apify {context} response format.")
    return response_json["data"]


def start_actor(
    actor_input: dict[str, Any],
    *,
    token: str | None = None,
    actor_id: str = APIFY_ACTOR_ID,
) -> str:
    """Start the configured Apify actor and return its run id."""
    api_token = token or get_apify_token()
    url = f"{APIFY_API_BASE_URL}/acts/{actor_id}/runs"

    logger.info("Starting Apify actor; actor_id=%s url=%s", actor_id, url)
    response_json = _request_json("POST", url, token=api_token, json_payload=actor_input)
    run = _extract_data(response_json, "start actor")
    run_id = run.get("id")
    if not run_id:
        raise ApifyClientError("Apify did not return a run id.")

    logger.info("Apify actor started; actor_id=%s run_id=%s", actor_id, run_id)
    return str(run_id)


def wait_for_completion(
    run_id: str,
    *,
    token: str | None = None,
    poll_interval_seconds: int = DEFAULT_POLL_INTERVAL_SECONDS,
    max_wait_seconds: int = DEFAULT_MAX_WAIT_SECONDS,
) -> dict[str, Any]:
    """Wait for an Apify actor run to finish and return the run data."""
    api_token = token or get_apify_token()
    url = f"{APIFY_API_BASE_URL}/actor-runs/{run_id}"
    deadline = time.monotonic() + max_wait_seconds

    logger.info("Waiting for Apify run completion; run_id=%s", run_id)
    last_status: str | None = None
    while time.monotonic() < deadline:
        response_json = _request_json("GET", url, token=api_token)
        run = _extract_data(response_json, "run status")
        status = run.get("status")
        if status != last_status:
            logger.info("Apify run status transition; run_id=%s status=%s", run_id, status)
            last_status = status

        if status == "SUCCEEDED":
            logger.info("Apify run completed successfully; run_id=%s", run_id)
            return run

        if status in {"FAILED", "ABORTED", "TIMED-OUT"}:
            raise ApifyClientError(f"Apify run {run_id} ended with status {status}.")

        logger.info("Apify run still in progress; run_id=%s status=%s", run_id, status)
        time.sleep(poll_interval_seconds)

    raise ApifyClientError(
        f"Apify run {run_id} did not complete within {max_wait_seconds} seconds."
    )


def download_dataset(dataset_id: str, *, token: str | None = None) -> list[dict[str, Any]]:
    """Download and return parsed JSON items from an Apify dataset."""
    api_token = token or get_apify_token()
    url = f"{APIFY_API_BASE_URL}/datasets/{dataset_id}/items"
    logger.info("Downloading Apify dataset; dataset_id=%s url=%s", dataset_id, url)

    response_json = _request_json(
        "GET",
        url,
        token=api_token,
        json_payload=None,
    )
    if not isinstance(response_json, list):
        raise ApifyClientError("Unexpected Apify dataset response format.")

    logger.info(
        "Downloaded Apify dataset; dataset_id=%s item_count=%s",
        dataset_id,
        len(response_json),
    )
    return response_json


def run_actor_and_get_json(
    actor_input: dict[str, Any],
    *,
    token: str | None = None,
    actor_id: str = APIFY_ACTOR_ID,
) -> list[dict[str, Any]]:
    """Run the configured Apify actor and return its dataset items."""
    api_token = token or get_apify_token()
    run_id = start_actor(actor_input, token=api_token, actor_id=actor_id)
    run = wait_for_completion(run_id, token=api_token)
    dataset_id = run.get("defaultDatasetId")
    if not dataset_id:
        logger.warning(
            "Apify run completed without a dataset id; run_id=%s run_status=%s run_keys=%s",
            run_id,
            run.get("status"),
            sorted(run.keys()),
        )
        raise ApifyClientError(f"Apify run {run_id} did not return a dataset id.")
    records = download_dataset(str(dataset_id), token=api_token)
    if records:
        logger.info(
            "Apify dataset sample record keys; run_id=%s keys=%s",
            run_id,
            sorted(records[0].keys()),
        )
    return records
