#!/usr/bin/env python3
"""One run of the scanner. It runs every other hour and continues where the last run stopped.

1. Read the registry's list of coming releases and write a report for every new release day.
   The registry publishes names about a month ahead.
2. Ask the registry which released domains are free right now. Domains with old pages or links
   are asked about again after a few hours, the rest once a day.
3. Ask the Internet Archive about well linked domains that Common Crawl never saw a page on.

Page history for every domain comes from src/crawls.py and links from src/links.py, which run first.
"""

import argparse
import sys
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from config import FREE_AGAIN_HOURS, FREE_AGAIN_HOURS_REST, HISTORY_FILE, LINKS_FILE, REPORT_DIR, STATE_FILE
from src import crawls, index_checker, links, registry, state
from src.fetcher import fetch_drop_list
from src.publish import Publisher, buyable, totals
from src.reporter import generate_report

RELEASE_HOUR_UTC = 4
SAVE_EVERY = 2000


def now_text() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M")


def hours_ago(hours: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M")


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
    return int(ranks[name]["link_rank"]) if name in ranks else sys.maxsize


def scan_new_days(days: dict, report_dir: Path, seen: dict) -> int:
    """A report per release day. "Indexed" means Common Crawl saw at least one page since 2019."""
    done = 0
    for day, domains in days.items():
        if (Path(report_dir) / f"{day}.json").exists():
            continue
        for d in domains:
            pages = (seen.get(d["name"]) or {}).get("pages") or 0
            d.update(available=False, indexed=pages > 0, estimated_pages=pages, source="commoncrawl")
        domains.sort(key=lambda d: -d["estimated_pages"])
        generate_report(domains, output_dir=report_dir, timestamp=day)
        print(f"  {day}: {len(domains)} domains, {sum(d['indexed'] for d in domains)} with pages", flush=True)
        done += 1
    return done


def due_for_check(rows: dict, valued) -> list[dict]:
    """Released domains whose answer is missing or old. Registered again means done, but not on the
    release day itself: the registry can be late, and a wrong "taken" would hide the domain for good."""
    now, soon, later = now_text(), hours_ago(FREE_AGAIN_HOURS), hours_ago(FREE_AGAIN_HOURS_REST)
    todo = [r for r in rows.values() if (r["free"] != "0" or r["release_date"] >= later[:10]) and released(r, now)
            and r["free_checked"] < (soon if r["domain"] in valued else later)]
    todo.sort(key=lambda r: r["release_date"], reverse=True)
    # Never asked first, then those worth something, then the oldest answers
    todo.sort(key=lambda r: (r["free_checked"] != "", r["domain"] not in valued, r["free_checked"]))
    return todo


def check_free(rows: dict, deadline: float, valued=frozenset(), on_progress=lambda done, total: None) -> dict:
    todo = due_for_check(rows, valued)
    found = {"due": len(todo), "asked": 0, "taken": 0}

    def result(name, free):
        if free is not None:
            if free is False and rows[name]["free"] == "1":
                found["taken"] += 1
            rows[name].update(free="1" if free else "0", free_checked=now_text())
        found["asked"] += 1
        if found["asked"] % SAVE_EVERY == 0:
            on_progress(found["asked"], len(todo))

    registry.check_many([r["domain"] for r in todo], deadline, result)
    return found


def fill_archive(rows: dict, deadline: float, seen: dict, ranks: dict) -> int:
    """Archive page counts for well linked domains someone could register that no crawl saw."""
    now = now_text()
    todo = [r for r in rows.values() if not r["pages_checked"] and r["domain"] in ranks and r["domain"] not in seen
            and (r["free"] == "1" or not released(r, now))]
    todo.sort(key=lambda r: by_strength(ranks, r["domain"]))

    def result(name, found):
        if found["indexed"] is not None:
            rows[name].update(pages=found["estimated_pages"], pages_source="wayback", pages_checked=now_text())

    return index_checker.check_many([r["domain"] for r in todo], deadline, result)


def summary(t: dict) -> str:
    return (f"{t['domains']} buyable domains, {t['coming']} coming, {t['free']} free ({t['free_with_pages']} with pages, "
            f"{t['free_with_links']} with links), {t['not_asked']} not asked yet")


def run(minutes: float, archive_minutes: float = 10, report_dir: Path = REPORT_DIR, state_file: Path = STATE_FILE,
        links_file: Path = LINKS_FILE, history_file: Path = HISTORY_FILE, publisher: Publisher = None) -> None:
    start = time.monotonic()
    end = start + minutes * 60
    pub = publisher or Publisher()
    days = upcoming()
    print(f"Registry list: {sum(map(len, days.values()))} domains, {min(days)} to {max(days)}", flush=True)
    ranks, _ = links.load(links_file)
    seen, crawled = crawls.read(history_file)
    if not seen:
        raise SystemExit("The page history is missing, so new release days cannot be judged")

    print("New release days", flush=True)
    new_days = scan_new_days(days, report_dir, seen)
    rows = state.merge(state.from_reports(report_dir), state.load(state_file))
    feed = {d["name"] for day in days.values() for d in day}
    out = lambda r: released(r, now_text())
    listed = lambda: buyable(rows, out, feed)
    count = lambda: totals(listed(), ranks, seen, out)
    about = {"crawls": len(crawled), "newest_crawl": max(crawled, default="")}
    state.save(state_file, rows)
    if new_days:
        pub.domains(listed(), ranks, seen, force=True)
    pub.status("free", totals=count(), force=True, **about)

    print("Free now?", flush=True)

    def progress(done, total):
        state.save(state_file, rows)
        pub.domains(listed(), ranks, seen, also=[state_file])
        pub.status("free", done, total, totals=count(), **about)

    valued = ranks.keys() | seen.keys()
    found = check_free(rows, end - archive_minutes * 60, valued, progress)
    state.save(state_file, rows)
    print(f"  asked about {found['asked']} of {found['due']} due, {found['taken']} were taken since last time", flush=True)

    print("Internet Archive", flush=True)
    pub.status("archive", totals=count(), force=True, **about)
    looked = fill_archive(rows, min(end, time.monotonic() + archive_minutes * 60), seen, ranks)
    state.save(state_file, rows)
    pub.domains(listed(), ranks, seen, force=True)
    done = {"asked": found["asked"], "due": found["due"], "taken": found["taken"], "new_days": new_days,
            "minutes": round((time.monotonic() - start) / 60)}
    pub.status("idle", totals=count(), force=True, last_finished=now_text() + ":00Z", last_run=done, **about)
    print(f"  asked about {looked}. {summary(count())}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="DropScan run")
    parser.add_argument("--minutes", type=float, default=105, help="Time limit for the whole run")
    args = parser.parse_args()
    run(args.minutes)
