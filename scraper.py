"""Hourly job: find new sarkariresult posts and save them to Supabase.

Run by GitHub Actions (.github/workflows/scrape.yml), or by hand:
    SUPABASE_URL=... SUPABASE_SERVICE_KEY=... python3 scraper.py [--max 100] [--dry-run]

Flow: read page 1 of each listing section -> keep links not already in the
posts table -> fetch each new post page -> upsert (keyed on source_url).
DEVELOPMENT NOTE: the source is a third-party site. Swap BASE/SECTIONS for
official recruiting-body sources before going public.
"""
import argparse
import re
import time
from datetime import datetime
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

import db
from fetch_details import extract as extract_details

BASE = "https://www.sarkariresult.com"
SECTION_TO_CAT = {
    "latestjob": "jobs", "admitcard": "admit-card", "result": "result",
    "answerkey": "answer-key", "syllabus": "syllabus", "admission": "admission",
    "certificate": "certificate", "outsourcing": "outsourcing", "important": "important",
}
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; career-factum-monitor/1.0; personal research)"}
DELAY = 2  # seconds between requests, to be polite to the source
session = requests.Session()
session.headers.update(HEADERS)


def listing_links():
    """{url: {"section": ..., "title": ...}} for every post linked from page 1 of each section."""
    found = {}
    for sec, cat in SECTION_TO_CAT.items():
        try:
            r = session.get(f"{BASE}/{sec}/", timeout=30)
            r.raise_for_status()
        except requests.RequestException as e:
            print(f"warn listing {sec}: {e}")
            continue
        soup = BeautifulSoup(r.text, "html.parser")
        scope = soup.select_one(".entry-content") or soup
        before = len(found)
        print(f"section {sec}: HTTP {r.status_code}, {len(r.text)} bytes, "
              f"entry-content={'yes' if soup.select_one('.entry-content') else 'no'}")
        for a in scope.select("a[href]"):
            href = a.get("href", "").strip()
            full = urljoin(BASE, href)
            path = full.replace(BASE, "")
            title = " ".join(a.get_text(" ").split())
            if "sarkariresult.com" not in full or href.startswith("#"):
                continue
            if path.count("/") < 3 or len(title) < 15:
                continue
            found.setdefault(full, {"section": sec, "title": title})
        print(f"  -> {len(found) - before} links")
        time.sleep(1)
    return found


def build_row(url, meta):
    r = session.get(url, timeout=30)
    r.raise_for_status()
    details = extract_details(r.text)
    soup = BeautifulSoup(r.text, "html.parser")
    h1 = soup.select_one("h1")
    raw_title = h1.get_text(" ", strip=True) if h1 else meta["title"]

    # Last date: from the listing text ("... | Last Date : dd/mm/yyyy"), else from the post fields.
    raw_date = ""
    m = re.search(r"Last Date\s*:\s*(\d{2}/\d{2}/\d{4})", meta["title"])
    if m:
        raw_date = m.group(1)
    else:
        for k, v in details["fields"].items():
            if "last date" in k.lower() and isinstance(v, str):
                m2 = re.search(r"\d{2}/\d{2}/\d{4}", v)
                if m2:
                    raw_date = m2.group(0)
                    break

    return {
        "title": db.clean_title(raw_title),
        "category": SECTION_TO_CAT[meta["section"]],
        "source_url": url,
        "last_date": db.parse_date(raw_date),
        "last_date_raw": raw_date or None,
        "summary": "",
        "published": True,
        "sort_order": 0,
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "details": details,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--max", type=int, default=100, help="max new posts per run")
    ap.add_argument("--dry-run", action="store_true", help="report, don't write")
    a = ap.parse_args()

    known = db.existing_urls()
    current = listing_links()
    if not current:
        raise SystemExit("No listing links found. The site may be blocking this runner, "
                         "or its layout changed. See the per-section lines above.")
    new = [u for u in current if u not in known]
    print(f"{datetime.now().isoformat(timespec='seconds')} listing links={len(current)} "
          f"new={len(new)} known={len(known)}")
    if a.dry_run:
        for u in new:
            print("  new:", current[u]["section"], current[u]["title"][:80], u)
        return

    rows, failed = [], 0
    for u in new[: a.max]:
        try:
            rows.append(build_row(u, current[u]))
        except Exception as e:  # keep going; the URL will be retried next run
            failed += 1
            print(f"warn post {u}: {e}")
        time.sleep(DELAY)

    if rows:
        db.upsert_posts(rows)
    print(f"saved={len(rows)} failed={failed} remaining={max(0, len(new) - a.max)}")


if __name__ == "__main__":
    main()
