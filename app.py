import json
import os
from datetime import datetime
from functools import wraps

from flask import (Flask, abort, flash, jsonify, redirect, render_template,
                   request, session, url_for)

import canon_fields
import db

app = Flask(__name__)
app.secret_key = os.environ.get("CAREER_FACTUM_SECRET", "dev-only-change-me")
ADMIN_PASSWORD = os.environ.get("CAREER_FACTUM_ADMIN_PASSWORD", "admin-dev")
PER_PAGE = 25


@app.context_processor
def inject_globals():
    return {"categories": db.CATEGORIES, "now_year": datetime.now().year,
            "edu_buttons": [("10th", "10th pass"), ("12th", "12th pass"),
                            ("graduate", "Graduation & above")]}


@app.template_filter("pretty_date")
def pretty_date(iso):
    if not iso:
        return ""
    return datetime.strptime(iso, "%Y-%m-%d").strftime("%d %b %Y")


@app.template_filter("deadline_state")
def deadline_state(iso):
    """'expired' | 'closing' (<=7 days) | 'open' | 'none'"""
    left = db.days_left(iso)
    if left is None:
        return "none"
    if left < 0:
        return "expired"
    if left <= 7:
        return "closing"
    return "open"


def login_required(fn):
    @wraps(fn)
    def inner(*a, **kw):
        if not session.get("admin"):
            return redirect(url_for("admin_login"))
        return fn(*a, **kw)
    return inner


# ---------- public ----------

@app.route("/")
def home():
    return render_template("home.html", sections=db.home_sections(),
                           closing=db.closing_soon())


EDU_BUTTONS = [("10th", "10th pass"), ("12th", "12th pass"), ("graduate", "Graduation & above")]


@app.route("/find")
def find():
    # age_groups are the keys of db.AGE_GROUPS; validated below.
    """Vacancies by education (and optionally age group): the home page buttons land here."""
    edu = request.args.get("edu", "")
    age = request.args.get("age", "")
    if edu not in db.EDU_LABELS:
        edu = ""
    if age not in db.AGE_GROUPS:
        age = ""
    state = request.args.get("state", "open")
    page = max(1, request.args.get("page", 1, type=int))
    rows, total = db.list_posts(state=state, page=page, per_page=PER_PAGE,
                                edu=edu or None,
                                age=db.AGE_GROUPS[age] if age else None)
    pages = max(1, (total + PER_PAGE - 1) // PER_PAGE)
    return render_template("find.html", rows=rows, total=total, page=page, pages=pages,
                           edu=edu, age=age, state=state, edu_buttons=EDU_BUTTONS,
                           age_groups=list(db.AGE_GROUPS), edu_labels=db.EDU_LABELS)


@app.route("/c/<slug>")
def category(slug):
    if slug not in db.CATEGORIES:
        abort(404)
    q = request.args.get("q", "").strip()
    state = request.args.get("state", "open")
    page = max(1, request.args.get("page", 1, type=int))
    rows, total = db.list_posts(category=slug, q=q, state=state, page=page, per_page=PER_PAGE)
    pages = max(1, (total + PER_PAGE - 1) // PER_PAGE)
    return render_template("category.html", slug=slug, label=db.CATEGORIES[slug],
                           rows=rows, total=total, page=page, pages=pages,
                           q=q, state=state, categories=db.CATEGORIES)


@app.route("/search")
def search():
    q = request.args.get("q", "").strip()
    rows = db.search_posts(q) if q else []
    return render_template("search.html", q=q, rows=rows, categories=db.CATEGORIES)


HIDDEN_HOSTS = ("sarkariresult",)


def public_url(url):
    """Links to the source site are never shown to visitors or returned by the API."""
    if not url or any(h in url.lower() for h in HIDDEN_HOSTS):
        return None
    return url


def public_links(links):
    out = []
    for l in links or []:
        label = (l.get("label") or "")
        if public_url(l.get("url")) and "sarkari" not in label.lower():
            out.append(l)
    return out


def public_details(details):
    """Details as visitors may see them: source-site links and branding removed."""
    if isinstance(details, str):
        try:
            details = json.loads(details)
        except ValueError:
            return None
    if not details:
        return None
    clean_fields = {k: v for k, v in (details.get("fields") or {}).items()
                    if not any(h in str(v).lower() for h in HIDDEN_HOSTS)}
    return dict(details, fields=clean_fields, links=public_links(details.get("links")))


@app.route("/post/<int:post_id>")
def post_detail(post_id):
    row = db.get_post(post_id)
    if not row:
        abort(404)
    row = dict(row, source_url=public_url(row.get("source_url")))
    details = public_details(row.get("details")) or {"fields": {}, "links": []}
    rows = canon_fields.site_rows(details.get("fields") or {})
    return render_template("post.html", p=row, details=details, rows=rows)


@app.route("/api/posts")
def api_posts():
    cat = request.args.get("category")
    q = request.args.get("q", "").strip()
    state = request.args.get("state", "open")
    page = max(1, request.args.get("page", 1, type=int))
    if cat and cat not in db.CATEGORIES:
        return jsonify(error="unknown category"), 400
    if not cat:
        return jsonify(error="category is required"), 400
    rows, total = db.list_posts(category=cat, q=q, state=state, page=page, per_page=PER_PAGE)
    return jsonify(total=total, page=page, per_page=PER_PAGE,
                   items=[dict(r) | {"days_left": db.days_left(r["last_date"]),
                                     "source_url": public_url(r.get("source_url")),
                                     "details": public_details(r.get("details"))}
                          for r in rows])


# ---------- admin ----------

@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    if request.method == "POST":
        if request.form.get("password") == ADMIN_PASSWORD:
            session["admin"] = True
            return redirect(url_for("admin_list"))
        flash("Wrong password")
    return render_template("admin_login.html")


@app.route("/admin/logout")
def admin_logout():
    session.clear()
    return redirect(url_for("home"))


@app.route("/admin")
@login_required
def admin_list():
    status = request.args.get("status", "all")
    rows = db.admin_posts(status)
    return render_template("admin_list.html", rows=rows, status=status,
                           categories=db.CATEGORIES)


@app.route("/admin/post/new", methods=["GET", "POST"])
@login_required
def admin_new():
    return _admin_form(None)


@app.route("/admin/post/<int:post_id>", methods=["GET", "POST"])
@login_required
def admin_edit(post_id):
    row = db.get_post(post_id, published_only=False)
    if not row:
        abort(404)
    return _admin_form(row)


def parse_fields_text(text):
    """'Label: value' lines; a 'Label:' line followed by '- item' lines becomes a list."""
    fields, current = {}, None
    for raw in (text or "").splitlines():
        line = raw.rstrip()
        if not line.strip():
            continue
        if line.lstrip().startswith("- ") and current is not None:
            item = line.lstrip()[2:].strip()
            if isinstance(fields.get(current), list):
                fields[current].append(item)
            else:
                fields[current] = [item]
            continue
        if ":" in line:
            label, value = line.split(":", 1)
            label, value = label.strip(), value.strip()
            if label:
                fields[label] = value if value else []
                current = label
    # a label with no items and no value becomes an empty list: drop it
    return {k: v for k, v in fields.items() if v}


def parse_links_text(text):
    links = []
    for raw in (text or "").splitlines():
        if "|" not in raw:
            continue
        label, url = raw.split("|", 1)
        url = url.strip()
        if url.startswith("http"):
            links.append({"label": label.strip() or url, "url": url})
    return links


def _admin_form(row):
    if request.method == "POST":
        f = request.form
        kinds = {k: kind for k, _, kind in canon_fields.CANON}
        fields = {}
        for key, kind in kinds.items():
            fields[key] = canon_fields.from_text(f.get(f"f_{key}"), kind)
        # extra (non-canonical) fields the admin added by hand
        fields.update(parse_fields_text(f.get("fields_text")))
        title = f.get("title", "").strip()
        category = f.get("category", "")
        if not title or category not in db.CATEGORIES:
            flash("Title and a valid category are required")
            return render_template("admin_form.html", p=row, categories=db.CATEGORIES,
                                   form=f)
        raw = f.get("last_date_raw", "").strip()
        iso = f.get("last_date", "").strip() or db.parse_date(raw)
        details = {"fields": fields, "links": parse_links_text(f.get("links_text"))}
        values = {
            "title": title,
            "category": category,
            "source_url": f.get("source_url", "").strip() or None,
            "last_date": iso or None,
            "last_date_raw": raw or None,
            "summary": f.get("summary", "").strip(),
            "published": bool(f.get("published")),
            "details": details,
            **canon_fields.classify(fields),
        }
        if row:
            db.update_post(row["id"], values)
            pid = row["id"]
        else:
            values["created_at"] = datetime.now().isoformat(timespec="seconds")
            pid = db.insert_post(values)
        flash("Saved")
        return redirect(url_for("admin_edit", post_id=pid))
    return render_template("admin_form.html", p=row, categories=db.CATEGORIES, form=None,
                           canon=canon_fields.CANON,
                           canon_keys={k for k, _, _ in canon_fields.CANON},
                           canon_values=canon_fields.canonicalize(
                               ((row or {}).get("details") or {}).get("fields") or {}))


@app.route("/admin/post/<int:post_id>/toggle", methods=["POST"])
@login_required
def admin_toggle(post_id):
    db.toggle_published(post_id)
    return redirect(request.referrer or url_for("admin_list"))


@app.route("/admin/post/<int:post_id>/delete", methods=["POST"])
@login_required
def admin_delete(post_id):
    db.delete_post(post_id)
    flash("Post deleted")
    return redirect(url_for("admin_list"))


@app.route("/admin/post/<int:post_id>/view")
@login_required
def admin_view(post_id):
    """Preview a post exactly as visitors see it, including hidden (draft) posts."""
    row = db.get_post(post_id, published_only=False)
    if not row:
        abort(404)
    row = dict(row, source_url=public_url(row.get("source_url")))
    details = public_details(row.get("details")) or {"fields": {}, "links": []}
    rows = canon_fields.site_rows(details.get("fields") or {})
    return render_template("post.html", p=row, details=details, rows=rows, preview=True)


if __name__ == "__main__":
    app.run(debug=True, port=5000)
