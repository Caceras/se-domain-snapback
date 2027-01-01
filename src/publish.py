"""Puts results where other programs can read them while a run is still going.

- domains.csv.gz: one row per domain that can be bought now or at its release, with everything known about it
- status.json: what the scanner is doing right now, and how far it has come

Both are files on the repo's "data" release. Host4AI's page "Expired domains" reads them.
"""

import csv
import gzip
import json
import os
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from config import DOMAINS_FILE, FREE_AGAIN_HOURS_REST, STATUS_FILE

FIELDS = ["domain", "name", "release_date", "free", "free_checked", "link_rank", "pages", "first_seen", "last_seen",
          "crawls", "language", "language_last", "archive_pages"]
STATUS_EVERY = 120        # Seconds between uploads of the small status file
DOMAINS_EVERY = 30 * 60   # Seconds between uploads of the full list during a run


def write_domains(path: Path, rows: dict, ranks: dict, history: dict) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".part")
    with gzip.open(partial, "wt", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS, lineterminator="\n", restval="")
        writer.writeheader()
        for domain in sorted(rows):
            row = rows[domain]
            seen = {k: "" if v is None else v for k, v in history.get(domain, {}).items()}
            writer.writerow({k: row[k] for k in ("domain", "name", "release_date", "free", "free_checked")} | {
                "link_rank": ranks.get(domain, {}).get("link_rank", ""),
                "archive_pages": row["pages"] if row["pages_checked"] else "",
            } | seen)
    partial.replace(path)


def buyable(rows: dict, released, feed) -> dict:
    """Leaves out what nobody can buy: registered again, or renewed so that it left the registry's list."""
    return {k: r for k, r in rows.items() if (r["free"] != "0" if released(r) else k in feed)}


def totals(rows: dict, ranks: dict, history: dict, released) -> dict:
    """Counts of the buyable domains."""
    day_ago = (datetime.now(timezone.utc) - timedelta(hours=FREE_AGAIN_HOURS_REST)).strftime("%Y-%m-%dT%H:%M")
    coming = [r for r in rows.values() if not released(r)]
    free = [r for r in rows.values() if r["free"] == "1" and released(r)]
    return {
        "domains": len(rows), "coming": len(coming), "free": len(free),
        "not_asked": len(rows) - len(coming) - len(free),
        "free_checked_last_day": sum(r["free_checked"] >= day_ago for r in free),
        "free_with_pages": sum(r["domain"] in history for r in free), "free_with_links": sum(r["domain"] in ranks for r in free),
        "coming_with_pages": sum(r["domain"] in history for r in coming),
    }


class Publisher:
    """Called often; uploads at most every few minutes. Uploading never stops the scan."""

    def __init__(self, folder: Path = None, upload=None):
        self.status_file = Path(folder) / STATUS_FILE.name if folder else STATUS_FILE
        self.domains_file = Path(folder) / DOMAINS_FILE.name if folder else DOMAINS_FILE
        self.upload = upload or (gh_upload if os.environ.get("PUBLISH") else lambda path: None)
        self.started = now()
        self.data_version = ""
        self.status_at = 0.0
        self.domains_at = time.monotonic()

    def status(self, stage: str, done: int = 0, total: int = 0, totals: dict = None, force: bool = False, **extra) -> None:
        if not force and time.monotonic() - self.status_at < STATUS_EVERY:
            return
        self.status_at = time.monotonic()
        previous = read(self.status_file)
        data = {
            "started": self.started, "updated": now(), "stage": stage, "done": done, "total": total,
            "data_version": self.data_version or previous.get("data_version", ""),
            "totals": totals or previous.get("totals", {}),
        } | {k: previous[k] for k in ("crawls", "newest_crawl", "last_finished", "last_run") if k in previous} | extra
        self.status_file.parent.mkdir(parents=True, exist_ok=True)
        self.status_file.write_text(json.dumps(data), encoding="utf-8")
        self.upload(self.status_file)

    def domains(self, rows: dict, ranks: dict, history: dict, force: bool = False, also=()) -> bool:
        if not force and time.monotonic() - self.domains_at < DOMAINS_EVERY:
            return False
        self.domains_at = time.monotonic()
        write_domains(self.domains_file, rows, ranks, history)
        for path in (self.domains_file, *also):  # Also the scanner's memory, so a stopped run loses little
            self.upload(path)
        self.data_version = now()
        return True


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read(path: Path) -> dict:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def gh_upload(path: Path) -> None:
    try:
        subprocess.run(["gh", "release", "upload", "data", str(path), "--clobber"], check=True, timeout=180, capture_output=True)
    except (subprocess.SubprocessError, OSError) as error:
        print(f"  could not upload {Path(path).name}: {error}", flush=True)
