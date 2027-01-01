"""Parsing helper for post pages. Shared by scraper.py.

extract(html) -> {"fields": {...}, "links": [...]}

Also runnable on its own to backfill `details` for posts already in Supabase:
  python3 fetch_details.py --limit 200 --open-only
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


def extract(html):
    soup = BeautifulSoup(html, "html.parser")
    fields = {}
    for t in soup.select("table"):
        for tr in t.select("tr"):
            cells = [" ".join(c.get_text(" ").split()) for c in tr.select("td,th")]
            cells = [c for c in cells if c]
            for i, c in enumerate(cells[:-1]):
                if c.endswith(":"):
                    fields.setdefault(c.rstrip(":").strip(), cells[i + 1])
    for h in soup.select("h3"):
        head = " ".join(h.get_text(" ").split())
        if not head or len(head) > 60:
            continue
        ul = h.find_next("ul")
        items = [" ".join(li.get_text(" ").split()) for li in ul.select("li")] if ul else []
        items = [i for i in items if i]
        if items:
            fields.setdefault(head, items)  # list; rendered as bullets
    links, seen = [], set()
    for a in soup.select("a[href]"):
        href, label = a["href"], " ".join(a.get_text(" ").split())
        if href.startswith("http") and not any(s in href.lower() for s in SKIP) \
                and label and href not in seen:
            seen.add(href)
            links.append({"label": label, "url": href})
    return {"fields": fields, "links": links}


def backfill(limit, open_only, workers, delay):
    """Fill `details` for stored posts that don't have it yet."""
    client = db.client()
    q = client.table("posts").select("id, source_url").is_("details", "null") \
        .not_.is_("source_url", "null").order("sort_order")
    if open_only:
        q = q.or_(f"last_date.is.null,last_date.gte.{date.today().isoformat()}")
    todo = q.limit(limit or 1000).execute().data
    print(f"{len(todo)} posts to fetch")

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
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--delay", type=float, default=1.0)
    a = ap.parse_args()
    backfill(a.limit, a.open_only, a.workers, a.delay)
