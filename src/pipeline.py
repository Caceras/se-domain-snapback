#!/usr/bin/env python3
"""The daily run.

1. Read the registry's list of coming releases and check every release day that has no
   report yet, soonest first. The registry publishes names about a month ahead.
2. Ask the registry which already released domains are free right now.
3. Use the time that is left to look up page counts for domains that lack them.

Everything stops cleanly at the time limit and continues on the next run.
"""

import argparse
import sys
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from config import LINKS_FILE, REPORT_DIR, STATE_FILE
from src import index_checker, links, registry, state
from src.fetcher import fetch_drop_list
from src.reporter import generate_report

RELEASE_HOUR_UTC = 4
SAVE_EVERY = 2000


def now_text() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M")


def released(row: dict, now: str) -> bool:
    return f"{row['release_date']}T{RELEASE_HOUR_UTC:02d}:00" <= now


def upcoming() -> dict[str, list[dict]]:
    """Release day -> domains. An empty list from the registry is an error, not a quiet day."""
    days = defaultdict(list)
    for tld in ("se", "nu"):
        rows = fetch_drop_list(tld)
        if not rows:
            raise SystemExit(f"The registry's .{tld} list is empty or could not be read")
        for d in rows:
            days[d["release_at"]].append({"name": d["name"], "release_at": d["release_at"], "tld": tld})
    return dict(sorted(days.items()))


def by_strength(ranks: dict, name: str) -> int:
    """Best linked first, because archive lookups are slow and may not reach everything."""
    return int(ranks[name]["link_rank"]) if name in ranks else sys.maxsize


def scan_new_days(days: dict, report_dir: Path, deadline: float, ranks: dict = {}) -> int:
    done = 0
    for day, domains in days.items():
        if (Path(report_dir) / f"{day}.json").exists():
            continue
        if time.monotonic() >= deadline:
            break
        for d in domains:
            d["available"] = False  # Not released yet
        domains.sort(key=lambda d: by_strength(ranks, d["name"]))
        index_checker.check_index_batch(domains, deadline)
        generate_report(domains, output_dir=report_dir, timestamp=day)
        found = sum(1 for d in domains if d["indexed"])
        missed = sum(1 for d in domains if d["indexed"] is None)
        print(f"  {day}: {len(domains)} domains, {found} with history, {missed} left to look up", flush=True)
        done += 1
    return done


def check_free(rows: dict, deadline: float, on_save=lambda: None) -> int:
    """Never asked first (newest releases first), then the oldest answers. Registered again means done."""
    now = now_text()
    todo = [r for r in rows.values() if released(r, now) and r["free"] != "0"]
    todo.sort(key=lambda r: r["release_date"], reverse=True)
    todo.sort(key=lambda r: r["free_checked"])
    count = 0

    def result(name, free):
        nonlocal count
        if free is not None:
            rows[name].update(free="1" if free else "0", free_checked=now_text())
        count += 1
        if count % SAVE_EVERY == 0:
            on_save()

    return registry.check_many([r["domain"] for r in todo], deadline, result)


def fill_pages(rows: dict, deadline: float, on_save=lambda: None, ranks: dict = {}) -> int:
    """Page counts for domains someone could register (free, or coming), best linked first."""
    now = now_text()
    todo = [r for r in rows.values() if not r["pages_checked"] and (r["free"] == "1" or not released(r, now))]
    todo.sort(key=lambda r: r["release_date"], reverse=True)
    todo.sort(key=lambda r: by_strength(ranks, r["domain"]))
    count = 0

    def result(name, found):
        nonlocal count
        if found["indexed"] is not None:
            rows[name].update(
                pages=found["estimated_pages"], pages_source="wayback", pages_checked=now_text()
            )
        count += 1
        if count % 200 == 0:
            on_save()

    return index_checker.check_many([r["domain"] for r in todo], deadline, result)


def summary(rows: dict) -> str:
    now = now_text()
    out = [r for r in rows.values() if released(r, now)]
    free = [r for r in out if r["free"] == "1"]
    return (
        f"{len(rows)} domains, {len(out)} released, {sum(r['free'] == '' for r in out)} not asked yet, "
        f"{len(free)} free, {sum(bool(r['pages_checked']) and str(r['pages']) != '0' for r in free)} free with history, "
        f"{sum(not r['pages_checked'] for r in free)} free without a page count yet"
    )


def run(minutes: float, free_minutes: float, report_dir: Path = REPORT_DIR, state_file: Path = STATE_FILE,
        links_file: Path = LINKS_FILE) -> None:
    start = time.monotonic()
    end = start + minutes * 60
    days = upcoming()
    print(f"Registry list: {sum(map(len, days.values()))} domains, {min(days)} to {max(days)}", flush=True)

    rows = state.merge(state.from_reports(report_dir), state.load(state_file))
    save = lambda: state.save(state_file, rows)
    save()
    ranks, _ = links.load(links_file)

    print("Free now?", flush=True)
    asked = check_free(rows, min(end, start + free_minutes * 60), save)
    save()
    print(f"  asked about {asked}. {summary(rows)}", flush=True)

    print("New release days", flush=True)
    scan_new_days(days, report_dir, start + (free_minutes + (minutes - free_minutes) * 0.6) * 60, ranks)
    rows = state.merge(state.from_reports(report_dir), rows)
    save()

    print("Missing page counts", flush=True)
    looked = fill_pages(rows, end, save, ranks)
    save()
    print(f"  looked up {looked}. {summary(rows)}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="DropScan daily run")
    parser.add_argument("--minutes", type=float, default=300, help="Time limit for the whole run")
    parser.add_argument("--free-minutes", type=float, default=90, help="Time limit for the free check")
    args = parser.parse_args()
    run(args.minutes, args.free_minutes)
