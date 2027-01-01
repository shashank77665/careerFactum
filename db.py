"""Data layer: all database access goes through Supabase (Postgres via PostgREST).

Env vars (server-side only, never expose the service key to the browser):
  SUPABASE_URL          e.g. https://abcd1234.supabase.co
  SUPABASE_SERVICE_KEY  the service_role key (Project Settings > API)
"""
import os
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta

CATEGORIES = {
    "jobs": "Latest Jobs",
    "admit-card": "Admit Card",
    "result": "Results",
    "answer-key": "Answer Key",
    "syllabus": "Syllabus",
    "admission": "Admission",
    "certificate": "Certificate",
    "outsourcing": "Outsourcing / Offline",
    "important": "Important",
}

# Qualification buckets = the minimum education a post asks for.
EDU_LABELS = {"10th": "10th pass", "12th": "12th pass", "graduate": "Graduation & above"}
EDU_ORDER = ["10th", "12th", "graduate"]  # lowest to highest

# Common age groups. A post matches a group when its age range overlaps it.
AGE_GROUPS = {"18-25": (18, 25), "18-30": (18, 30), "18-35": (18, 35),
              "18-40": (18, 40), "40+": (40, 60)}

_client = None


def client():
    global _client
    if _client is None:
        from supabase import create_client
        url, key = os.environ.get("SUPABASE_URL"), os.environ.get("SUPABASE_SERVICE_KEY")
        if not url or not key:
            raise RuntimeError("Set SUPABASE_URL and SUPABASE_SERVICE_KEY")
        _client = create_client(url, key)
    return _client


def _posts():
    return client().table("posts")


# ---------- helpers ----------

_DATE_RE = re.compile(r"^(\d{2})/(\d{2})/(\d{4})$")


def parse_date(text):
    """'dd/mm/yyyy' -> 'yyyy-mm-dd', or None if not a real date."""
    m = _DATE_RE.match((text or "").strip())
    if not m:
        return None
    d, mo, y = map(int, m.groups())
    try:
        return date(y, mo, d).isoformat()
    except ValueError:
        return None


def clean_title(title):
    """Drop the trailing '| Last Date : ...' that the listing pages append."""
    t = re.split(r"\s*\|?\s*Last Date\s*:", title, maxsplit=1)[0]
    return t.strip(" |")


def days_left(iso):
    if not iso:
        return None
    return (datetime.strptime(iso, "%Y-%m-%d").date() - date.today()).days


# ---------- reads ----------

def _apply_state(qb, state):
    today = date.today()
    if state == "open":
        return qb.or_(f"last_date.is.null,last_date.gte.{today.isoformat()}")
    if state == "expired":
        return qb.lt("last_date", today.isoformat())
    if state == "closing":
        return (qb.gte("last_date", today.isoformat())
                  .lte("last_date", (today + timedelta(days=7)).isoformat()))
    return qb


def _ordered(qb):
    # dated posts first (soonest deadline first), undated last, then newest first
    return (qb.order("last_date", desc=False, nullsfirst=False)
              .order("sort_order", desc=False))


def list_posts(category=None, q="", state=None, page=1, per_page=25, edu=None, age=None):
    qb = _posts().select("*", count="exact").eq("published", True)
    if category:
        qb = qb.eq("category", category)
    if q:
        qb = qb.ilike("title", f"%{q}%")
    if edu:  # a 12th pass candidate is also eligible for 10th-level posts
        levels = EDU_ORDER[: EDU_ORDER.index(edu) + 1]
        qb = qb.in_("min_education", levels)
    if age:  # age = (lo, hi): post's range must overlap the group
        lo, hi = age
        qb = qb.lte("age_min", hi).gte("age_max", lo)
    qb = _apply_state(qb, state)
    start = (page - 1) * per_page
    res = _ordered(qb).range(start, start + per_page - 1).execute()
    return res.data, res.count or 0


def search_posts(q, limit=100):
    rows, _ = list_posts(q=q, per_page=limit)
    return rows


def home_sections(limit=6):
    """{slug: {label, rows, count}} — one request per category, run in parallel."""
    def one(slug):
        res = (_ordered(_posts().select("*", count="exact")
                        .eq("published", True).eq("category", slug))
               .limit(limit).execute())
        return slug, {"label": CATEGORIES[slug], "rows": res.data, "count": res.count or 0}
    with ThreadPoolExecutor(max_workers=5) as ex:
        return dict(ex.map(one, CATEGORIES))


def closing_soon(limit=10):
    rows, _ = list_posts(state="closing", per_page=limit)
    return rows


def get_post(post_id, published_only=True):
    qb = _posts().select("*").eq("id", post_id)
    if published_only:
        qb = qb.eq("published", True)
    res = qb.limit(1).execute()
    return res.data[0] if res.data else None


def admin_posts(status="all", limit=200):
    qb = _posts().select("*")
    if status == "hidden":
        qb = qb.eq("published", False)
    elif status == "published":
        qb = qb.eq("published", True)
    return qb.order("id", desc=True).limit(limit).execute().data


# ---------- writes ----------

def insert_post(values):
    values = {**values, "sort_order": values.get("sort_order", 0)}
    return _posts().insert(values).execute().data[0]["id"]


def update_post(post_id, values):
    _posts().update(values).eq("id", post_id).execute()


def toggle_published(post_id):
    row = get_post(post_id, published_only=False)
    if row:
        update_post(post_id, {"published": not row["published"]})


def delete_post(post_id):
    _posts().delete().eq("id", post_id).execute()


def existing_urls():
    """Every source_url already stored (used by the scraper to find new posts)."""
    urls, start, step = set(), 0, 1000
    while True:
        data = (_posts().select("source_url").not_.is_("source_url", "null")
                .order("id").range(start, start + step - 1).execute().data)
        urls.update(r["source_url"] for r in data)
        if len(data) < step:
            return urls
        start += step


def upsert_posts(rows):
    """Insert-or-skip by source_url, so re-running the scraper never duplicates."""
    if rows:
        _posts().upsert(rows, on_conflict="source_url", ignore_duplicates=True).execute()
