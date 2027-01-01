"""Load the scraped listings into Supabase. DEVELOPMENT SEED ONLY.

Usage: SUPABASE_URL=... SUPABASE_SERVICE_KEY=... python3 seed.py seed/sarkariresult_listings.csv

The CSV came from a third-party site; use it to build and test the app, then
replace it with data from official recruiting-body notices before going public.
Refuses to run if the posts table is not empty.
"""
import csv
import sys
from datetime import datetime

import db

SECTION_TO_CAT = {
    "latestjob": "jobs", "admitcard": "admit-card", "result": "result",
    "answerkey": "answer-key", "syllabus": "syllabus", "admission": "admission",
    "certificate": "certificate", "outsourcing": "outsourcing", "important": "important",
}
BATCH = 500


def main(path):
    client = db.client()
    if client.table("posts").select("id").limit(1).execute().data:
        print("Posts table already has rows; clear it in Supabase first to reseed.")
        return
    now = datetime.now().isoformat(timespec="seconds")
    rows = []
    with open(path, encoding="utf-8") as f:
        for i, r in enumerate(csv.DictReader(f)):
            cat = SECTION_TO_CAT.get(r["section"])
            if not cat:
                continue
            raw = (r.get("last_date") or "").strip()
            rows.append({
                "title": db.clean_title(r["title"]),
                "category": cat,
                "source_url": r["url"],
                "last_date": db.parse_date(raw),
                "last_date_raw": raw or None,
                "summary": "",
                "published": True,
                "sort_order": i,
                "created_at": now,
            })
    for i in range(0, len(rows), BATCH):
        client.table("posts").insert(rows[i:i + BATCH]).execute()
    print(f"Seeded {len(rows)} posts.")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "seed/sarkariresult_listings.csv")
