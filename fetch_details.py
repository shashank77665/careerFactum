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

import canon_fields
import db

HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; career-factum-monitor/1.0; personal research)"}
SKIP = ("sarkariresult", "instagram", "t.me", "whatsapp", "x.com", "play.google",
        "itunes", "apple.com", "facebook", "youtube", "threads")


def _txt(el):
    return " ".join(el.get_text(" ").split())


HEADINGS = ("h2", "h3", "h4")
SKIP_HEADINGS = ("sarkari", "frequently asked", "join", "follow", "download the", "tools")
GENERIC_LABELS = {"click here", "apply online", "download", "download short notification",
                  "official website", "apply here", "read more"}


def _add(fields, label, value):
    label = label.strip().rstrip(":").strip()
    if not label or len(label) > 60 or not value:
        return
    fields.setdefault(label, value)


def _table_rows(t):
    rows = []
    for tr in t.select("tr"):
        cells = [c for c in (_txt(x) for x in tr.find_all(["td", "th"])) if c]
        if cells:
            rows.append(cells)
    return rows


def _section_items(h):
    """Content under heading h, up to the next heading. Bullets, paragraphs and table rows."""
    items = []
    for sib in h.find_next_siblings():
        if sib.name in HEADINGS:
            break
        if sib.name in ("ul", "ol"):
            items += [t for t in (_txt(li) for li in sib.find_all("li")) if t]
        elif sib.name == "table":
            items += [" | ".join(r) for r in _table_rows(sib)]
        elif sib.name == "p":
            t = _txt(sib)
            # skip paragraphs that are only social/app promo text
            if t and not any(s in t.lower() for s in ("telegram", "whatsapp", "follow us", "join us")):
                items.append(t)
    return items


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
            if tr.find("th") and tr.find("td") and len(cells) == 2 and not cells[0].endswith(":"):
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

    # 4) every h2/h3/h4 section: the paragraphs, bullets and table rows that follow it
    #    (only until the next heading, so one section never pulls in another's list)
    for h in soup.select("h2, h3, h4"):
        head = _txt(h)
        if not head or len(head) > 80 or any(s in head.lower() for s in SKIP_HEADINGS):
            continue
        items = _section_items(h)
        if items:
            fields.setdefault(head, items)

    # 5) useful links (official sites, PDFs, apply pages); social and self links skipped.
    #    Generic labels like "Click Here" get the nearest heading as context.
    links, seen, heading = [], set(), ""
    for el in soup.select("h2, h3, h4, a[href]"):
        if el.name in HEADINGS:
            heading = _txt(el)
            continue
        href, label = el["href"], _txt(el)
        if not href.startswith("http") or any(s in href.lower() for s in SKIP):
            continue
        if not label or href in seen:
            continue
        if label.lower() in GENERIC_LABELS and heading:
            label = f"{heading} - {label}"[:120]
        seen.add(href)
        links.append({"label": label, "url": href})
    return {"fields": canon_fields.canonicalize(fields), "links": links}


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
                client.table("posts").update(
                    {"details": details, **canon_fields.classify(details["fields"])}
                ).eq("id", pid).execute()
                ok += 1
    print(f"Done. ok={ok} fail={fail}")


def classify_only(limit):
    """Recompute education/age columns from details already in Supabase (no web requests)."""
    client = db.client()
    q = client.table("posts").select("id, details").not_.is_("details", "null")
    rows = q.limit(limit or 5000).execute().data
    n = 0
    for row in rows:
        fields = (row.get("details") or {}).get("fields") or {}
        client.table("posts").update(canon_fields.classify(fields)).eq("id", row["id"]).execute()
        n += 1
    print(f"Classified {n} posts.")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--open-only", action="store_true")
    ap.add_argument("--refresh", action="store_true",
                    help="re-parse posts that already have details")
    ap.add_argument("--classify-only", action="store_true",
                    help="only recompute education/age columns from saved details")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--delay", type=float, default=1.0)
    a = ap.parse_args()
    if a.classify_only:
        classify_only(a.limit)
    else:
        backfill(a.limit, a.open_only, a.workers, a.delay, a.refresh)
