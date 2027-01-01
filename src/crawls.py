#!/usr/bin/env python3
"""Which .se and .nu domains had pages, from Common Crawl's public page index.

Common Crawl reads a large part of the web about once a month and publishes a list of every page
it saw. The list is sorted by domain, so all Swedish pages sit in three or four of its 300 files
and a whole crawl is counted in seconds. That answers the question for every domain at once,
including domains that have not expired yet, instead of one slow lookup per domain.

A count here means "pages seen in the largest crawl", not every page the site ever had.
A domain that is missing was never seen with a working page in any crawl since 2019.
"""

import argparse
import sys
import time
from pathlib import Path

import duckdb

sys.path.insert(0, str(Path(__file__).parent.parent))
from config import HISTORY_FILE

CRAWLS_URL = "https://index.commoncrawl.org/collinfo.json"
PATHS_URL = "https://data.commoncrawl.org/crawl-data/{id}/cc-index-table.paths.gz"
DATA_URL = "https://data.commoncrawl.org/"
FIRST_CRAWL = "CC-MAIN-2019"
TLDS = ("se", "nu")
WAITS = (15, 60, 120, 0)  # Seconds to wait after each failed try
COLUMNS = {
    "domain": "VARCHAR", "first_seen": "VARCHAR", "last_seen": "VARCHAR", "crawls": "INTEGER",
    "pages": "INTEGER", "pages_last": "INTEGER", "language": "VARCHAR", "language_last": "VARCHAR",
}


def connect_local() -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    con.execute(f"CREATE TABLE history ({', '.join(f'{k} {v}' for k, v in COLUMNS.items())})")
    return con


def connect() -> duckdb.DuckDBPyConnection:
    con = connect_local()
    con.execute("INSTALL httpfs; LOAD httpfs; SET http_retries=6; SET http_retry_wait_ms=2000; SET enable_progress_bar=false; SET threads=4")
    return con


def load(con, path: Path) -> list[str]:
    """Saved history and the names of the crawls it was made from."""
    if not Path(path).exists():
        return []
    con.execute(f"INSERT INTO history SELECT {', '.join(COLUMNS)} FROM read_parquet(?)", [str(path)])
    found = con.execute("SELECT decode(value) FROM parquet_kv_metadata(?) WHERE decode(key) = 'crawls'", [str(path)]).fetchone()
    return found[0].split() if found else []


def read(path: Path) -> tuple[dict[str, dict], list[str]]:
    """The whole history in memory: domain -> what is known, and the crawls it was made from."""
    con = connect_local()
    done = load(con, path)
    names = ["pages", "first_seen", "last_seen", "crawls", "language", "language_last"]
    rows = con.execute(f"SELECT domain, {', '.join(names)} FROM history").fetchall()
    return {r[0]: dict(zip(names, r[1:])) for r in rows}, done


def save(con, path: Path, done: list[str]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".part")
    con.execute(
        f"COPY (SELECT * FROM history ORDER BY domain) TO '{partial}' "
        f"(FORMAT parquet, COMPRESSION zstd, KV_METADATA {{crawls: '{' '.join(sorted(done))}'}})"
    )
    partial.replace(path)


def files_with(con, paths: list[str]) -> list[str]:
    """Only the files whose range of addresses includes one of our endings. Reads file headers only."""
    wanted = " OR ".join(f"(lo < '{t}-' AND hi >= '{t},')" for t in TLDS)  # '-' sorts right after ','
    return [r[0] for r in con.execute(
        f"""SELECT file_name FROM (
              SELECT file_name, min(coalesce(stats_min_value, stats_min)) AS lo, max(coalesce(stats_max_value, stats_max)) AS hi
              FROM parquet_metadata(?) WHERE path_in_schema = 'url_surtkey' GROUP BY 1)
            WHERE lo IS NULL OR {wanted}""", [paths]).fetchall()]


def add_pages(con, crawl: str, source: str) -> int:
    """Count pages per domain in one crawl and fold them into the history. Crawl order does not matter."""
    con.execute(
        f"""CREATE OR REPLACE TEMP TABLE seen AS
            SELECT url_host_registered_domain AS domain, count(*)::INTEGER AS pages,
                   mode(nullif(content_languages[1:3], '')) AS language
            FROM {source}
            WHERE url_host_tld IN {TLDS} AND url_host_registered_domain IS NOT NULL
            GROUP BY 1""")
    count = con.execute("SELECT count(*) FROM seen").fetchone()[0]
    label = crawl.removeprefix("CC-MAIN-")
    con.execute(
        f"""CREATE OR REPLACE TABLE history AS
            SELECT domain, min(first_seen) AS first_seen, max(last_seen) AS last_seen, sum(crawls)::INTEGER AS crawls,
                   max(pages) AS pages, arg_max(pages_last, last_seen) AS pages_last,
                   arg_max(language, pages) AS language, arg_max(language_last, last_seen) AS language_last
            FROM (SELECT * FROM history UNION ALL
                  SELECT domain, '{label}', '{label}', 1, pages, pages, language, language FROM seen)
            GROUP BY 1""")
    return count


def count_crawl(con, crawl: str) -> int:
    paths = [DATA_URL + r[0] for r in con.execute(
        "SELECT line FROM read_csv(?, header=false, columns={'line': 'VARCHAR'}) WHERE line LIKE '%/subset=warc/%'",
        [PATHS_URL.format(id=crawl)]).fetchall()]
    return add_pages(con, crawl, f"read_parquet({files_with(con, paths)!r})")


def update(path: Path = HISTORY_FILE, minutes: float = 60) -> None:
    start = time.monotonic()
    con = connect()
    done = load(con, path)
    crawls = [r[0] for r in con.execute("SELECT id FROM read_json(?) WHERE id >= ? ORDER BY id DESC", [CRAWLS_URL, FIRST_CRAWL]).fetchall()]
    if not crawls:
        raise SystemExit("Common Crawl's list of crawls is empty or could not be read")
    new = refused = 0
    for crawl in crawls:
        if crawl in done:
            continue
        if time.monotonic() - start > minutes * 60:
            break
        count = None
        for wait in WAITS:
            try:
                count = count_crawl(con, crawl)
                break
            except duckdb.Error as error:
                # Common Crawl turns requests away for a while when they come too fast. The newest
                # crawl can also be announced before its index is ready.
                print(f"{crawl}: not readable ({' '.join(str(error).split())[-160:]})", flush=True)
                time.sleep(wait)
        if count is None:
            refused += 1
            if refused == 3:
                print("Three crawls in a row could not be read. The next run continues from here.", flush=True)
                break
            continue
        refused = 0
        if not count:
            print(f"{crawl}: no .se or .nu pages found, skipped", flush=True)
            continue
        done.append(crawl)
        new += 1
        save(con, path, done)
        print(f"{crawl}: {count} domains, {time.monotonic() - start:.0f} s", flush=True)
    total = con.execute("SELECT count(*) FROM history").fetchone()[0]
    print(f"{new} new crawls, {len(done)} of {len(crawls)} done, {total} domains with pages")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Page history from Common Crawl")
    parser.add_argument("--minutes", type=float, default=60, help="Time limit; the next run continues")
    update(minutes=parser.parse_args().minutes)
