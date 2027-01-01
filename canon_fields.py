"""Canonical detail fields shared by scraper, admin and the public post page.

Every post has every slot below. Names are generic on purpose, so the same slots
work for a vacancy, an answer key, a result or an admit card.

In the admin, a slot that does not apply is saved as NA. The public page shows only
slots that have real values; NA and empty slots are hidden.

Stored shape (JSONB `details.fields`): canonical slots use their key as the dict key
(for example "total_posts"); any other scraped label is kept under its own label.
"""

NA = "NA"

# (key, label shown to visitors and admins, kind) ; kind: "text" or "list"
CANON = [
    ("organization", "Organization", "text"),
    ("post_name", "Post / exam name", "text"),
    ("advt_no", "Advt. / notification no.", "text"),
    ("total_posts", "Total posts", "text"),
    ("important_dates", "Important dates", "list"),
    ("application_fee", "Application fee", "list"),
    ("age_limit", "Age limit", "list"),
    ("eligibility", "Eligibility", "list"),
    ("vacancy_breakdown", "Vacancy breakdown", "list"),
    ("pay_scale", "Pay scale", "text"),
    ("selection_process", "Selection process", "list"),
    ("how_to_apply", "How to apply", "list"),
    ("correction_window", "Correction / edit window", "text"),
    ("document_upload", "Document upload", "text"),
    ("exam_date", "Exam date", "text"),
    ("admit_card", "Admit card", "text"),
    ("answer_key", "Answer key", "text"),
    ("result", "Result", "text"),
    ("cut_off", "Cut off / marks", "text"),
    ("syllabus", "Syllabus", "text"),
]
KIND = {key: kind for key, _, kind in CANON}
LABEL = {key: label for key, label, _ in CANON}

# Rules for mapping a scraped label to a slot. First match wins, so the order matters
# (for example "total post" must be checked before "post name").
ALIASES = [
    ("total_posts", ("total post", "total vacanc", "total seat")),
    ("organization", ("organization", "organisation", "department", "conducted by")),
    ("advt_no", ("advt", "advertisement no", "notification no")),
    ("post_name", ("name of post", "post name", "exam name")),
    ("important_dates", ("important date", "key date", "significant date")),
    ("application_fee", ("application fee", "exam fee", "fee")),
    ("age_limit", ("age limit", "maximum age", "minimum age")),
    ("eligibility", ("eligib", "qualification")),
    ("vacancy_breakdown", ("category wise", "category-wise", "vacancy details", "vacancy")),
    ("pay_scale", ("pay scale", "salary", "pay level")),
    ("selection_process", ("selection process", "selection procedure")),
    ("how_to_apply", ("how to apply", "how to fill")),
    ("correction_window", ("correction", "edit form", "modify")),
    ("document_upload", ("document upload", "document uploading")),
    ("exam_date", ("exam date", "examination date")),
    ("admit_card", ("admit card",)),
    ("answer_key", ("answer key",)),
    ("result", ("result",)),
    ("cut_off", ("cut off", "cutoff")),
    ("syllabus", ("syllabus",)),
]


def is_na(value):
    return isinstance(value, str) and value.strip().upper() in ("NA", "N/A")


def _match_key(label):
    if label in KIND:  # already a canonical key
        return label
    low = label.lower()
    for key, needles in ALIASES:
        if any(n in low for n in needles):
            return key
    return None


def _coerce(value, kind):
    if kind == "list" and isinstance(value, str):
        return [value]
    if kind == "text" and isinstance(value, list):
        return "; ".join(value)
    return value


def canonicalize(fields):
    """Map scraped labels onto canonical slots. Unmatched labels are kept as they are."""
    out, extras = {}, {}
    for label, value in (fields or {}).items():
        if not value:
            continue
        key = _match_key(label)
        if key and key not in out:
            out[key] = _coerce(value, KIND[key])
        else:
            extras.setdefault(label, value)
    out.update(extras)
    return out


def to_text(value, kind):
    """Value -> text for the admin textarea/input."""
    if value is None:
        return ""
    if isinstance(value, list):
        return "\n".join(value)
    return str(value)


def from_text(text, kind):
    """Admin text -> stored value. Blank becomes NA; list items are one per line."""
    lines = []
    for raw in (text or "").splitlines():
        line = raw.strip()
        if line.startswith("- "):
            line = line[2:].strip()
        if line:
            lines.append(line)
    if not lines or (len(lines) == 1 and is_na(lines[0])):
        return NA
    if kind == "list":
        return lines
    return "; ".join(lines)


def site_rows(fields):
    """Rows for the public page: canonical slots in order (real values only), then extras."""
    rows = []
    for key, label, kind in CANON:
        value = fields.get(key)
        if value and not is_na(value):
            rows.append({"label": label, "value": value, "is_list": isinstance(value, list)})
    for label, value in fields.items():
        if label in KIND or not value or is_na(value):
            continue
        rows.append({"label": label, "value": value, "is_list": isinstance(value, list)})
    return rows
