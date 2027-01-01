"""One row per domain DropScan has ever listed, kept between runs.

The daily reports hold what was known before each release. This file adds what is learned
afterwards: is the domain free now, and page counts for domains whose first lookup failed.
It is stored as a file on the repo's "data" release, so the repo itself does not grow.
"""

import csv
import gzip
import json
from pathlib import Path

FIELDS = ["domain", "name", "release_date", "pages", "pages_source", "pages_checked", "free", "free_checked"]

# Until this moment the archive query was wrong and always answered 0 pages.
ZERO_BUG_FIXED = "2026-05-26"


def readable(domain: str) -> str:
    """xn--sder-5qa.se -> söder.se"""
    try:
        return domain.encode("ascii").decode("idna")
    except UnicodeError:
        return domain


def _row(domain: str) -> dict:
    return dict.fromkeys(FIELDS, "") | {"domain": domain, "name": readable(domain)}


def from_reports(report_dir: Path) -> dict[str, dict]:
    """Build rows from the daily reports. Lookups that failed, or hit the zero bug, stay unchecked."""
    rows: dict[str, dict] = {}
    for path in sorted(Path(report_dir).glob("????-??-??.json")):
        for d in json.loads(path.read_text(encoding="utf-8")).get("domains", []):
            row = _row(d["domain"]) | {"release_date": d["release_date"]}
            checked = str(d.get("checked_at") or "")[:16]
            pages, source = d.get("estimated_pages"), d.get("index_source") or ""
            if source == "commoncrawl":
                pass  # Kept in the history file, which covers every domain
            elif d.get("indexed") and source:
                row.update(pages="" if pages is None else pages, pages_source=source, pages_checked=checked)
            elif d.get("indexed") is False and source == "wayback" and checked[:10] >= ZERO_BUG_FIXED:
                row.update(pages=0, pages_source=source, pages_checked=checked)
            rows[d["domain"]] = row
    return rows


def load(path: Path) -> dict[str, dict]:
    if not Path(path).exists():
        return {}
    with gzip.open(path, "rt", newline="", encoding="utf-8") as f:
        return {r["domain"]: _row(r["domain"]) | {k: r[k] for k in FIELDS if r.get(k)} for r in csv.DictReader(f)}


def merge(reports: dict[str, dict], saved: dict[str, dict]) -> dict[str, dict]:
    """Reports plus saved results. A domain released again since then starts over."""
    out = dict(saved)
    for domain, row in reports.items():
        old = saved.get(domain)
        if old is None or row["release_date"] > old["release_date"]:
            out[domain] = row
        elif row["release_date"] == old["release_date"] and row["pages_checked"] > old["pages_checked"]:
            out[domain] = old | {k: row[k] for k in ("pages", "pages_source", "pages_checked")}
    return out


def save(path: Path, rows: dict[str, dict]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".part")
    with gzip.open(partial, "wt", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(dict(rows[k]) for k in sorted(rows))
    partial.replace(path)
