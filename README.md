<!-- repo-card:start -->
<p align="center"><img src=".github/repo-card/cover.jpg" alt="DropScan: every .se and .nu domain released tonight, scanned daily" width="100%"></p>

<h2><img src=".github/repo-card/logo.png" width="34" height="34" align="absmiddle" alt=""> DropScan</h2>

**A scanner that runs every day and lists every .se and .nu domain that expires and becomes free to register again that night. It checks which ones still have pages in the Internet Archive (a sign of past traffic) and publishes the list with history.**

**Vision:** turn the raw daily drop list (600 to 800 domains) into a decision tool, so a domain buyer, SEO or brand owner can pick the few domains worth grabbing in minutes each morning, with a watchlist and alerts (from `PRD.md`).

| | |
|---|---|
| **Status** | Runs daily on GitHub Actions and commits each day's report. The [GitHub Pages address](https://caceras.github.io/se-domain-snapback/) currently shows this README, not the DropScan site built in `docs/` |
| **Code quality** | ★★★☆☆ 3/5. Working automated pipeline on a real public data source; one test file, not run in CI |
| **Size** | About 2,800 lines of own code, 1 test file, plus daily reports since Jan 2026 |
| **Stack** | Python 3.12, requests, dnspython, Flask, Jinja templates, GitHub Actions and Pages |
| **What works** | Daily drop-list fetch from Internetstiftelsen, archive page counts, DNS free check, daily CSV and JSON reports, static site with search and filters, local Flask web app with export, installable as an app |
| **Worth reusing** | `src/fetcher.py` .se/.nu drop-list client; `src/index_checker.py` archive history check for a domain; `.github/workflows/daily-scan.yml` scan, commit and publish pattern |

<p align="center">
<img src=".github/repo-card/screenshot.jpg" width="72%" alt="DropScan on desktop"> <img src=".github/repo-card/screenshot-mobile.jpg" width="22%" alt="DropScan on a phone">
</p>
<p align="center"><sub>Running locally from this repo's code (the built site in docs/, with real data from 25 Nov 2026)</sub></p>
<!-- repo-card:end -->

---

# SE/NU Domain Snapback Scanner

Lists ALL .se and .nu domains that will be released tonight.

🌐 **[View Live Results on GitHub Pages](https://caceras.github.io/se-domain-snapback/)**

## Features

- **Complete Domain Listing**: Shows ALL domains releasing tonight in Swedish TLDs (.se and .nu)
- **Simple & Fast**: No filtering, no checking - just a complete list
- **GitHub Pages**: Published static site with daily updates
- **Web UI**: Beautiful web interface to view all releasing domains
- **Historical Reports**: Tracks all scan results with CSV and JSON exports
- **GitHub Actions Integration**: Automated daily execution

## Web Interface

### Starting the Web UI

```bash
# Install dependencies
pip install -r requirements.txt

# Start the web server
python app.py
```

The web interface will be available at `http://localhost:5000`

### Web UI Features

- **Dashboard**: View ALL domains releasing tonight
- **Domain Table**: Sortable and searchable table of all domains
- **Historical Reports**: Browse and export past scan results
- **Export**: Download results as CSV or JSON

## Command Line Interface

### Basic Usage

```bash
# The daily run
python src/pipeline.py --minutes 300 --free-minutes 90

# List ALL domains releasing tonight (default)
python src/main.py

# List ALL domains releasing on a specific date
python src/main.py --date 2026-02-10

# Dry run (don't save reports)
python src/main.py --dry-run

# Test the drop list fetch
python src/main.py --test-fetch
```

## How It Works

`src/pipeline.py` runs every day (`.github/workflows/daily-scan.yml`):

1. **Coming releases**: reads the registry's (Internetstiftelsen) list and checks every release day that has no report yet. Since 8 December 2026 expired domains wait 30 days instead of 7, so names are known about a month ahead. Nothing was released from 15 December 2026 to 6 January 2027 because of that change.
2. **Free now?**: asks the registry's own Free service about domains that have been released. Missing DNS is not used, because most names without DNS are registered.
3. **Page counts**: looks up archived pages (Internet Archive, up to 500) for free and coming domains that lack them, best linked first. A failed lookup is stored as "not checked", never as zero.
4. **Links**: once a quarter, reads how well linked every .se and .nu domain was from [Common Crawl's web graph](https://commoncrawl.org/web-graphs) (`links.csv.gz`). A low rank is a strong domain.

Results are kept in `expired-domains.csv.gz` on the [data release](https://github.com/Caceras/se-domain-snapback/releases/tag/data), one row per domain. Daily reports stay in `/reports`.

## Configuration

Edit `config.py` to customize:

- `REPORT_DIR`: Output directory for reports (default: `./reports`)

## GitHub Actions

The scanner runs automatically via GitHub Actions:

- **Schedule**: Daily to capture domains releasing tonight
- **Manual Trigger**: Use the "Run workflow" button in the Actions tab
- **Auto-commit**: Reports are automatically committed to the repository

## GitHub Pages

The results are automatically published to GitHub Pages:

- **Live Site**: https://caceras.github.io/se-domain-snapback/
- **Updates**: Site rebuilds automatically after each daily scan
- **Build Script**: `build_static_site.py` generates static HTML from JSON reports
- **Deployment**: `.github/workflows/deploy-pages.yml` handles the deployment

The static site includes:
- Latest scan results with statistics
- Sortable table of valuable domains
- Historical reports archive
- Download links for CSV and JSON data

## Output Format

### CSV Format
```csv
domain,tld,release_date,available,indexed,estimated_pages,index_source,checked_at
example.se,se,2026-02-10,True,False,,,2026-02-09T07:00:00Z
```

### JSON Format
```json
{
  "generated_at": "2026-02-09T07:00:00Z",
  "total_domains": 1,
  "domains": [
    {
      "domain": "example.se",
      "tld": "se",
      "release_date": "2026-02-10",
      "available": true,
      "indexed": false,
      "estimated_pages": null,
      "index_source": null,
      "checked_at": "2026-02-09T07:00:00Z"
    }
  ]
}
```

## Requirements

- Python 3.12+
- Dependencies listed in `requirements.txt`:
  - requests
  - flask

## Installation

```bash
# Clone the repository
git clone https://github.com/Caceras/se-domain-snapback.git
cd se-domain-snapback

# Install dependencies
pip install -r requirements.txt

# Run the scanner
python src/main.py

# Or start the web UI
python app.py
```

## License

This project is for educational and research purposes.

## API Sources

- **Domain Drop Lists**: Internetstiftelsen (IIS) - https://data.internetstiftelsen.se/
- **Search Engine Data**: Google and Bing search indices
