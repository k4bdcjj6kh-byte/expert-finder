# OrbitIndex — Expert Finder

A Flask application for collecting publicly listed experts from event pages, saving them to SQLite, and browsing the collection in a responsive dashboard.

## Requirements

- Python 3.10 or newer
- Internet access for live public pages

## Run locally

From this directory:

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python app.py
```

Open <http://127.0.0.1:5000>. The default form URL is the Space Foundation “State of Space” event page. The parser recognizes Space Foundation speaker cards and simple public pages with a “Speakers” or “Experts” section containing name headings followed by role-and-organization paragraphs. The source page must expose its speakers in server-returned HTML; JavaScript-only pages need a browser-based parser before they can be supported.

The app stores the collection in `instance/experts.sqlite3` by default. Set `EXPERTS_DATABASE` to use another SQLite path. `FLASK_SECRET_KEY` can be set to provide a deployment-specific secret. The development server is intended for local use; deploy behind a production WSGI server for shared hosting.

## Collection behavior

- **Retain & add** keeps the existing collection and appends new experts. Duplicate names from the same organization are ignored.
- **Replace collection** uses a single SQLite transaction. If the page fetch or save fails, the previous collection stays intact.
- A page with no matching speakers does not modify saved data.
- Each expert shows their name, role, organization, and source page.
- URLs must use HTTP or HTTPS and resolve only to public IP addresses. Requests have a timeout and a 2 MB page limit.

The initial form accepts 1–100 experts per page (default 12). The first version focuses on the public-page collection workflow; no login or remote multi-user deployment is included.

## Run tests

```sh
python -m unittest discover -s tests -v
```

Tests cover the Space Foundation sample, the supplied fictional expert-page fixtures, record limits and validation, retain/replace storage semantics, failure safety, restart persistence, and rendered browser states. They use local fixtures and do not need to scrape the live website.
