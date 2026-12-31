#!/usr/bin/env python3
"""How well linked each .se and .nu domain was, from Common Crawl's public web graph.

Common Crawl ranks every domain it has seen by its links (harmonic centrality). A low number
is a strong domain: rank 1 is the best linked site in the world, out of more than 100 million.
A domain that is missing had no links that Common Crawl noticed.

One file covers all domains at once, so this fills the gaps where Internet Archive lookups are
too slow. The best rank from the releases of the last year is kept, because a domain drops out
of the graph after it expires.
"""

import csv
import gzip
import json
import subprocess
import sys
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).parent.parent))
from config import LINKS_FILE, USER_AGENT

INDEX_URL = "https://index.commoncrawl.org/graphinfo.json"
RANKS_URL = "https://data.commoncrawl.org/projects/hyperlinkgraph/{id}/domain/{id}-domain-ranks.txt.gz"
RELEASES = 13        # About a year; releases are monthly and overlap by two months
EVERY = 3            # Every third release covers all months once
FIELDS = ["domain", "link_rank", "hosts", "graph"]


def wanted_releases(index: list[dict]) -> list[str]:
    """Newest first, one per quarter, for the last year."""
    return [g["id"] for g in index[:RELEASES:EVERY]]


def load(path: Path) -> tuple[dict[str, dict], list[str]]:
    """Saved ranks and the names of the releases they were made from."""
    if not Path(path).exists():
        return {}, []
    with gzip.open(path, "rt", newline="", encoding="utf-8") as f:
        done = f.readline().removeprefix("# ").split()
        return {r["domain"]: r for r in csv.DictReader(f)}, done


def save(path: Path, rows: dict[str, dict], done: list[str]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt", newline="", encoding="utf-8") as f:
        f.write("# " + " ".join(done) + "\n")
        writer = csv.DictWriter(f, fieldnames=FIELDS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows[k] for k in sorted(rows))


def add_lines(rows: dict[str, dict], lines, graph: str) -> int:
    """Columns: harmonic position, harmonic value, pagerank position, pagerank value, reversed name, hosts."""
    count = 0
    for line in lines:
        parts = line.rstrip("\n").split("\t")
        name = parts[4].split(".")
        if len(name) != 2 or name[0] not in ("se", "nu"):
            continue
        count += 1
        domain, rank = f"{name[1]}.{name[0]}", int(parts[0])
        if domain not in rows or rank < int(rows[domain]["link_rank"]):
            rows[domain] = {"domain": domain, "link_rank": rank, "hosts": parts[5] if len(parts) > 5 else "", "graph": graph}
    return count


def update(path: Path = LINKS_FILE) -> None:
    rows, done = load(path)
    response = requests.get(INDEX_URL, timeout=60, headers={"User-Agent": USER_AGENT})
    response.raise_for_status()
    index = response.json()
    # A new quarter is added when the newest saved release is no longer among the newest three
    if done and done[0] in [g["id"] for g in index[:EVERY]]:
        print(f"Links are up to date ({done[0]}), {len(rows)} domains")
        return
    todo = [g for g in wanted_releases(index) if g not in done]
    if done:
        todo = todo[:1]
    for graph in todo:
        url = RANKS_URL.format(id=graph)
        command = (
            f"curl -sSfL --retry 5 --retry-delay 20 -A '{USER_AGENT}' '{url}' | gzip -dc | grep -P '\\t(se|nu)\\.[^.\\t]+(\\t|$)'"
        )
        with subprocess.Popen(["bash", "-o", "pipefail", "-c", command], stdout=subprocess.PIPE, text=True) as run:
            count = add_lines(rows, run.stdout, graph)
        if run.returncode or not count:
            raise SystemExit(f"Could not read {url}")
        done.append(graph)
        print(f"{graph}: {count} .se and .nu domains, {len(rows)} in total", flush=True)
    order = [g["id"] for g in index]
    done.sort(key=lambda g: order.index(g) if g in order else len(order))
    save(path, rows, done)


if __name__ == "__main__":
    update()
