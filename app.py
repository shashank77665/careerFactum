import json
import os
from datetime import datetime
from functools import wraps

from flask import (Flask, abort, flash, jsonify, redirect, render_template,
                   request, session, url_for)

import db

app = Flask(__name__)
app.secret_key = os.environ.get("CAREER_FACTUM_SECRET", "dev-only-change-me")
ADMIN_PASSWORD = os.environ.get("CAREER_FACTUM_ADMIN_PASSWORD", "admin-dev")
PER_PAGE = 25


@app.context_processor
def inject_globals():
    return {"categories": db.CATEGORIES, "now_year": datetime.now().year}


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


@app.route("/post/<int:post_id>")
def post_detail(post_id):
    row = db.get_post(post_id)
    if not row:
        abort(404)
    details = row.get("details")
    if isinstance(details, str):  # tolerate JSON stored as text
        try:
            details = json.loads(details)
        except ValueError:
            details = None
    return render_template("post.html", p=row, details=details)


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
                   items=[dict(r) | {"days_left": db.days_left(r["last_date"])} for r in rows])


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
        title = f.get("title", "").strip()
        category = f.get("category", "")
        if not title or category not in db.CATEGORIES:
            flash("Title and a valid category are required")
            return render_template("admin_form.html", p=row, categories=db.CATEGORIES,
                                   form=f)
        raw = f.get("last_date_raw", "").strip()
        iso = f.get("last_date", "").strip() or db.parse_date(raw)
        details = {"fields": parse_fields_text(f.get("fields_text")),
                   "links": parse_links_text(f.get("links_text"))}
        values = {
            "title": title,
            "category": category,
            "source_url": f.get("source_url", "").strip() or None,
            "last_date": iso or None,
            "last_date_raw": raw or None,
            "summary": f.get("summary", "").strip(),
            "published": bool(f.get("published")),
            "details": details,
        }
        if row:
            db.update_post(row["id"], values)
            pid = row["id"]
        else:
            values["created_at"] = datetime.now().isoformat(timespec="seconds")
            pid = db.insert_post(values)
        flash("Saved")
        return redirect(url_for("admin_edit", post_id=pid))
    return render_template("admin_form.html", p=row, categories=db.CATEGORIES, form=None)


@app.route("/admin/post/<int:post_id>/toggle", methods=["POST"])
@login_required
def admin_toggle(post_id):
    db.toggle_published(post_id)
    return redirect(request.referrer or url_for("admin_list"))


if __name__ == "__main__":
    app.run(debug=True, port=5000)
