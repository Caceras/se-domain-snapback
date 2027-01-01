"""Check if domains have archived pages in the Wayback Machine (Internet Archive).

Uses the CDX API: free, no login. Returns the number of archived pages (up to 500),
which shows that a real site existed. It does not show that Google indexed it.

A failed lookup is never reported as "no pages": it stays None and is tried again
by the pipeline on a later run.
"""

import random
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import requests

sys.path.insert(0, str(__file__).rsplit("/", 2)[0])
from config import (
    ARCHIVE_ATTEMPTS,
    ARCHIVE_GIVE_UP_AFTER,
    ARCHIVE_PAUSE_SECONDS,
    ARCHIVE_THREADS,
    ARCHIVE_TIMEOUT_SECONDS,
    ARCHIVE_URL,
    USER_AGENT,
)

MAX_WAIT_SECONDS = 120


def _wait_seconds(response, attempt: int) -> float:
    """How long to wait before the next try: the server's own answer when it gives one."""
    try:
        asked = float(response.headers.get("Retry-After"))
    except (AttributeError, TypeError, ValueError):
        asked = 0
    return min(MAX_WAIT_SECONDS, max(asked, 5 * 3 ** attempt)) + random.random()


def check_wayback_index(domain: str, attempts: int = 1) -> dict:
    """
    Count archived pages for a domain and its subdomains.

    Returns:
        Dict with 'indexed' (bool, or None when the lookup failed),
        'estimated_pages' (int or None) and 'source' ("wayback")
    """
    # matchType=domain already includes the domain and all its subdomains.
    # Sending "*.example.se" together with matchType=domain makes the CDX server
    # look for a literal hostname starting with "*." and always returns empty.
    params = {
        "url": domain,
        "matchType": "domain",
        "output": "json",
        "fl": "urlkey",
        "collapse": "urlkey",
        "limit": "500",
    }
    error = "not tried"
    for attempt in range(attempts):
        response = None
        try:
            response = requests.get(
                ARCHIVE_URL,
                params=params,
                timeout=ARCHIVE_TIMEOUT_SECONDS,
                headers={"User-Agent": USER_AGENT},
            )
            response.raise_for_status()
            # First row is the header ["urlkey"], the rest are results
            pages = max(0, len(response.json()) - 1)
            return {"indexed": pages > 0, "estimated_pages": pages, "source": "wayback"}
        except (requests.exceptions.RequestException, ValueError) as e:
            error = str(e)[:200]
        if attempt + 1 < attempts:
            time.sleep(_wait_seconds(response, attempt))
    return {"indexed": None, "estimated_pages": None, "source": "wayback", "error": error}


def check_many(names: list[str], deadline: float = None, on_result=None) -> int:
    """
    Look up many domains a few at a time and stop starting new ones at the deadline.

    Args:
        names: Domain names
        deadline: time.monotonic() value after which no new lookup starts
        on_result: Called with (name, result) for each finished lookup

    Returns:
        Number of lookups that were made. After many failures in a row it stops early:
        the archive is down, and waiting for it would only hold up the run.
    """
    failed = 0

    def one(name):
        nonlocal failed
        if failed >= ARCHIVE_GIVE_UP_AFTER or (deadline is not None and time.monotonic() >= deadline):
            return 0
        result = check_wayback_index(name, attempts=ARCHIVE_ATTEMPTS)
        failed = failed + 1 if result["indexed"] is None else 0
        if on_result:
            on_result(name, result)
        time.sleep(ARCHIVE_PAUSE_SECONDS)
        return 1

    with ThreadPoolExecutor(ARCHIVE_THREADS) as pool:
        return sum(pool.map(one, names))


def check_index_batch(domains: list[dict], deadline: float = None) -> list[dict]:
    """
    Check Wayback Machine archive status for a batch of domains.

    Returns:
        List of domains with 'indexed', 'estimated_pages', 'source' added.
        Domains that were not reached before the deadline get None.
    """
    by_name = {d["name"]: d for d in domains}
    for d in domains:
        d.update({"indexed": None, "estimated_pages": None, "source": "wayback"})
    check_many(list(by_name), deadline, lambda name, result: by_name[name].update(result))
    return domains


if __name__ == "__main__":
    for name in ["google.se", "xyznonexistent123456789.se"]:
        print(name, check_wayback_index(name, attempts=ARCHIVE_ATTEMPTS))
