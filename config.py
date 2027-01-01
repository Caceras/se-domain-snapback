"""Configuration constants for the domain snapback scanner."""

from pathlib import Path

# API URLs
IIS_SE_URL = "https://data.internetstiftelsen.se/bardate_domains.json"
IIS_NU_URL = "https://data.internetstiftelsen.se/bardate_domains_nu.json"

# The registry's own "is it free?" service. Its published limit is 34 requests a second.
FREE_SE_URL = "http://free.iis.se/free"
FREE_NU_URL = "http://free.iis.nu/free"
FREE_THREADS = 8
FREE_REQUESTS_PER_SECOND = 28
FREE_AGAIN_HOURS = 3      # Domains with pages or links: ask again after this many hours
FREE_AGAIN_HOURS_REST = 24  # Everything else

# Internet Archive page counts
ARCHIVE_URL = "https://web.archive.org/cdx/search/cdx"
ARCHIVE_THREADS = 3       # Lookups at the same time
ARCHIVE_TIMEOUT_SECONDS = 60
ARCHIVE_ATTEMPTS = 2      # Tries before a domain is left as "not checked"
ARCHIVE_GIVE_UP_AFTER = 12  # Failures in a row before the run stops asking: the archive is down
ARCHIVE_PAUSE_SECONDS = 1.0  # Pause after each lookup, per thread

DNS_TIMEOUT_SECONDS = 3   # Timeout for DNS lookups

# Filtering
MIN_INDEXED_PAGES = 1     # Minimum pages to include in report

# Output
REPORT_DIR = Path(__file__).parent / "reports"
STATE_FILE = Path(__file__).parent / "state" / "expired-domains.csv.gz"
LINKS_FILE = Path(__file__).parent / "state" / "links.csv.gz"
HISTORY_FILE = Path(__file__).parent / "state" / "history.parquet"
DOMAINS_FILE = Path(__file__).parent / "state" / "domains.csv.gz"
STATUS_FILE = Path(__file__).parent / "state" / "status.json"

# User agent for web requests
USER_AGENT = "DropScan/2.0 (+https://github.com/Caceras/se-domain-snapback)"
