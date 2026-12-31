"""Ask the registry (Internetstiftelsen) if a .se or .nu domain is free right now.

Uses their public "Free" service, which answers "free <domain>" or "occupied <domain>".
Missing DNS is not used: most names without DNS turn out to be registered.
"""

import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import requests

sys.path.insert(0, str(__file__).rsplit("/", 2)[0])
from config import FREE_NU_URL, FREE_REQUESTS_PER_SECOND, FREE_SE_URL, FREE_THREADS, USER_AGENT

_lock = threading.Lock()
_next_slot = 0.0


def _pace() -> None:
    """Keep all threads together under the request limit."""
    global _next_slot
    with _lock:
        now = time.monotonic()
        slot = max(now, _next_slot)
        _next_slot = slot + 1 / FREE_REQUESTS_PER_SECOND
    time.sleep(max(0.0, slot - now))


def is_free(domain: str, attempts: int = 2):
    """True if free, False if registered, None if the registry gave no clear answer."""
    url = FREE_NU_URL if domain.endswith(".nu") else FREE_SE_URL
    for _ in range(attempts):
        _pace()
        try:
            response = requests.get(
                url, params={"q": domain}, timeout=15, headers={"User-Agent": USER_AGENT}
            )
            response.raise_for_status()
            words = response.text.strip().lower().split()
        except requests.exceptions.RequestException:
            continue
        if words and words[0] in ("free", "occupied") and words[1:] in ([], [domain]):
            return words[0] == "free"
        return None
    return None


def check_many(names: list[str], deadline: float = None, on_result=None) -> int:
    """Check many domains; stops starting new ones at the deadline. Returns how many were asked."""
    def one(name):
        if deadline is not None and time.monotonic() >= deadline:
            return 0
        answer = is_free(name)
        if on_result:
            on_result(name, answer)
        return 1

    with ThreadPoolExecutor(FREE_THREADS) as pool:
        return sum(pool.map(one, names))


if __name__ == "__main__":
    for name in ["google.se", "xyznonexistent123456789.se", "xyznonexistent123456789.nu"]:
        print(name, is_free(name))
