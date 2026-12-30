"""
Adapters for company career sites that don't expose a Greenhouse / Lever /
Ashby job-board API, so their own pages have to be read.

Each adapter is a (list_fn, detail_fn) pair registered in CUSTOM_ADAPTERS:

  list_fn(delay)  -> [{"title", "url", "location"}, ...]   (cheap: listing pages)
  detail_fn(url)  -> {"html", "location", "date_posted"}   (one request per job)

The collector in scrape_jobs.py filters stubs by title first and only calls
detail_fn for postings it would actually keep, so the number of requests to
each site stays small.

Both sites were checked against their robots.txt: G-Research allows
/vacancies/ (it only blocks query-string URLs, which this never requests);
Two Sigma's careers portal allows /careers. Keep delays polite.

To add a site: write a list/detail pair here, register it in
CUSTOM_ADAPTERS, and add (display name, key) to CUSTOM_SITES in sources.py.
Prefer finding the company's ATS board token (sources.py) when it has one --
that's a stable JSON API; these HTML parsers break if the site is redesigned.
"""

import html
import json
import re
import time

import requests

USER_AGENT = (
    "PQC-JobScraper/1.0 (+https://github.com/; student club listing aggregator; "
    "contact via club site)"
)
REQUEST_TIMEOUT = 20
HEADERS = {"User-Agent": USER_AGENT}


def _get(url, **kwargs):
    resp = requests.get(url, headers=HEADERS, timeout=REQUEST_TIMEOUT, **kwargs)
    resp.raise_for_status()
    return resp.text


def _clean(text):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text or ""))).strip()


# ------------------------------------------------------------- G-Research

GRESEARCH_LIST_URL = "https://www.gresearch.com/vacancies/"
_GRESEARCH_ITEM = re.compile(
    r'<a href="(https://www\.gresearch\.com/vacancies/[^"/?#]+/)"[^>]*class="c-vacancy-result"[^>]*>'
    r'\s*<span class="c-vacancy-result__title">(.*?)</span>',
    re.S,
)


def gresearch_list(delay=0.4):
    page = _get(GRESEARCH_LIST_URL)
    seen, stubs = set(), []
    for url, title in _GRESEARCH_ITEM.findall(page):
        if url in seen:
            continue
        seen.add(url)
        stubs.append({"title": _clean(title), "url": url, "location": ""})
    return stubs


def _jsonld_jobposting(page):
    for raw in re.findall(r'<script type="application/ld\+json"[^>]*>(.*?)</script>', page, re.S):
        try:
            data = json.loads(raw)
        except ValueError:
            continue
        items = data if isinstance(data, list) else data.get("@graph", [data])
        for item in items:
            if isinstance(item, dict) and item.get("@type") == "JobPosting":
                return item
    return {}


def _jsonld_location(posting):
    loc = posting.get("jobLocation")
    if isinstance(loc, list):
        loc = loc[0] if loc else {}
    address = (loc or {}).get("address", {}) if isinstance(loc, dict) else {}
    if isinstance(address, dict):
        parts = [address.get("addressLocality"), address.get("addressRegion"),
                 address.get("addressCountry")]
        text = ", ".join(p for p in parts if isinstance(p, str) and p)
        return text or (address.get("streetAddress") or "")
    return ""


def gresearch_detail(url):
    posting = _jsonld_jobposting(_get(url))
    return {
        "html": posting.get("description", ""),
        "location": _jsonld_location(posting),
        # JSON-LD "datePosted" is stamped with the request time on every page
        # (not the real posting date), so don't trust it.
        "date_posted": "",
    }


# -------------------------------------------------------------- Two Sigma

TWOSIGMA_BASE = "https://careers.twosigma.com/careers"
TWOSIGMA_PAGE_SIZE = 10
TWOSIGMA_MAX_PAGES = 30  # safety cap: 300 roles; the board has ~70


def twosigma_list(delay=0.4):
    seen, stubs = set(), []
    for page_no in range(TWOSIGMA_MAX_PAGES):
        page = _get(f"{TWOSIGMA_BASE}/OpenRoles", params={"jobOffset": page_no * TWOSIGMA_PAGE_SIZE})
        added = 0
        for chunk in page.split('class="article article--result"')[1:]:
            link = re.search(r'<a class="link" href="([^"]+/JobDetail/[^"]+)"[^>]*>(.*?)</a>', chunk, re.S)
            if not link:
                continue
            url = html.unescape(link.group(1))
            if url in seen:
                continue
            seen.add(url)
            added += 1
            loc = re.search(r'<span class="paragraph_inner-span">(.*?)</span>', chunk, re.S)
            stubs.append({
                "title": _clean(link.group(2)),
                "url": url,
                "location": _clean(loc.group(1)) if loc else "",
            })
        if added < TWOSIGMA_PAGE_SIZE:  # short or empty page = last page
            break
        time.sleep(delay)
    return stubs


def twosigma_detail(url):
    page = _get(url)
    page = re.sub(r"<(script|style)\b.*?</\1>", "", page, flags=re.S | re.I)
    start = page.find('class="main__content')
    end = page.find("</main>", start)
    body = page[start:end] if start != -1 and end != -1 else page
    # The portal doesn't publish a posting date.
    return {"html": body, "location": "", "date_posted": ""}


CUSTOM_ADAPTERS = {
    "gresearch": (gresearch_list, gresearch_detail),
    "twosigma": (twosigma_list, twosigma_detail),
}
