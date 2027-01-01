"""Parsing helper for post pages. Shared by scraper.py.

extract(html) -> {"fields": {...}, "links": [...]}

Also runnable on its own to fill or refresh `details` for posts in Supabase:
  python3 fetch_details.py --limit 200 --open-only      # only posts without details
  python3 fetch_details.py --limit 50 --refresh          # re-parse posts that already have details
"""
import argparse
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import requests
from bs4 import BeautifulSoup

import db

HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; career-factum-monitor/1.0; personal research)"}
SKIP = ("sarkariresult", "instagram", "t.me", "whatsapp", "x.com", "play.google",
        "itunes", "apple.com", "facebook", "youtube", "threads")


def _txt(el):
    return " ".join(el.get_text(" ").split())


def _add(fields, label, value):
    label = label.strip().rstrip(":").strip()
    if not label or len(label) > 60 or not value:
        return
    fields.setdefault(label, value)


def extract(html):
    soup = BeautifulSoup(html, "html.parser")
    fields = {}

    # 1) table rows: "Label:" cells, or a header cell followed by a value cell
    for t in soup.select("table"):
        for tr in t.select("tr"):
            cells = [_txt(c) for c in tr.select("td,th")]
            cells = [c for c in cells if c]
            for i, c in enumerate(cells[:-1]):
                if c.endswith(":"):
                    _add(fields, c, cells[i + 1])
            if tr.find("th") and len(cells) == 2 and not cells[0].endswith(":"):
                _add(fields, cells[0], cells[1])

    # 2) definition lists (<dt> label, <dd> value)
    for dl in soup.select("dl"):
        for dt in dl.select("dt"):
            dd = dt.find_next_sibling("dd")
            if dd:
                _add(fields, _txt(dt), _txt(dd))

    # 3) paragraphs and list items that start with a bold "Label:"
    for el in soup.select("p, li"):
        b = el.find(["strong", "b"])
        if not b:
            continue
        label, full = _txt(b), _txt(el)
        if label.endswith(":") and full.startswith(label):
            _add(fields, label, full[len(label):].strip(" :-"))

    # 4) h3 heading followed by a list: stored as a list, one item per bullet
    for h in soup.select("h3"):
        head = _txt(h)
        if not head or len(head) > 60:
            continue
        ul = h.find_next("ul")
        items = [_txt(li) for li in ul.select("li")] if ul else []
        items = [i for i in items if i]
        if items:
            fields.setdefault(head, items)

    # 5) useful links (official sites, PDFs, apply pages); social and self links skipped
    links, seen = [], set()
    for a in soup.select("a[href]"):
        href, label = a["href"], _txt(a)
        if href.startswith("http") and not any(s in href.lower() for s in SKIP) \
                and label and href not in seen:
            seen.add(href)
            links.append({"label": label, "url": href})
    return {"fields": fields, "links": links}


def backfill(limit, open_only, workers, delay, refresh):
    """Fill (or with refresh, re-parse) `details` for stored posts."""
    client = db.client()
    q = client.table("posts").select("id, source_url")
    if not refresh:
        q = q.is_("details", "null")
    q = q.not_.is_("source_url", "null").order("sort_order")
    if open_only:
        q = q.or_(f"last_date.is.null,last_date.gte.{date.today().isoformat()}")
    todo = q.limit(limit or 1000).execute().data
    print(f"{len(todo)} posts to fetch (refresh={refresh})")

    def work(row):
        time.sleep(delay)
        try:
            r = requests.get(row["source_url"], headers=HEADERS, timeout=30)
            r.raise_for_status()
            return row["id"], extract(r.text), None
        except Exception as e:
            return row["id"], None, str(e)

    ok = fail = 0
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for pid, details, err in ex.map(work, todo):
            if err:
                fail += 1
                print(f"  fail id={pid}: {err}", file=sys.stderr)
            else:
                client.table("posts").update({"details": details}).eq("id", pid).execute()
                ok += 1
    print(f"Done. ok={ok} fail={fail}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--open-only", action="store_true")
    ap.add_argument("--refresh", action="store_true",
                    help="re-parse posts that already have details")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--delay", type=float, default=1.0)
    a = ap.parse_args()
    backfill(a.limit, a.open_only, a.workers, a.delay, a.refresh)
