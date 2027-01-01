"""Applications seen in your email that JobPilot is not tracking yet.

The Gmail sync only attaches a message to an application you already track. A confirmation for a
job you never saved (applied on LinkedIn, a company site or through a referral) is kept here. When the
email names the company and the role (or a job ID JobPilot already has), and automatic updates are on,
it is added to your tracker as Applied right away; otherwise it waits for you to check it and press Add.
Only application-confirmation emails are used; no message body is stored.
"""
from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Path as ApiPath, Query, status
from pydantic import BaseModel, Field

from app.applications.tracker import get_application_db

router = APIRouter(prefix="/api/email/suggestions", tags=["email"])

# Mail sent on an employer's behalf by an applicant tracking system: the sender's own name is the company.
_ATS_DOMAINS = {
    "myworkday.com", "greenhouse-mail.io", "greenhouse.io", "lever.co", "hire.lever.co", "ashbyhq.com",
    "smartrecruiters.com", "icims.com", "successfactors.com", "taleo.net", "jobvite.com", "workable.com",
    "eightfold.ai", "oraclecloud.com", "recruitee.com", "breezy.hr", "turbohire.co",
}
_HIRING_SOFTWARE_NAMES = {"turbohire", "greenhouse", "lever", "workday", "ashby", "smartrecruiters", "icims", "taleo", "jobvite", "workable"}
# Job boards send confirmations for other employers: their own name is never the company applied to.
_JOB_BOARD_DOMAINS = {
    "linkedin.com", "indeed.com", "indeedemail.com", "naukri.com", "instahyre.com", "hirist.com", "hirist.tech", "wellfound.com",
    "cutshort.io", "foundit.in", "glassdoor.com", "ziprecruiter.com", "unstop.com", "internshala.com",
}
# The role name ends at one of these.
_ROLE_END = r"(?=\s*(?:\(\s*(?:job\s*)?(?:id|req)\b|\(\s*(?:JR|R)[-_]?\d|\(ID|[.!|]|,? at | position\b| role\b| opening\b| has | was |$))"
_ROLE_PATTERNS = (
    re.compile(r"indeed application:\s*(?P<t>[^\n|]{3,90})", re.IGNORECASE),
    re.compile(r"(?:successfully )?applied (?:for|to) (?:the )?(?:position of |role of )?(?P<t>[^\n.!]{3,90}?) at ", re.IGNORECASE),
    re.compile(r"application (?:for|to) the (?:position|role|job|opening) (?:of )?(?P<t>.+?)(?:\s+-\s+[A-Za-z0-9_-]*\d[A-Za-z0-9_-]*)?\s*(?:\.|,| at |\(|\n|$)", re.IGNORECASE),
    re.compile(r"(?:applying|applied|application) (?:for|to) (?:the |our )?(?P<t>[A-Z][^\n.!]{2,90}?)\s*(?:\([^)]*\)\s*)?(?= position\b| role\b| opening\b)"),
    re.compile(r"interest in (?:the |our )(?P<t>[A-Z][^\n.!]{2,90}?)\s*(?:\([^)]*\)\s*)?(?= position\b| role\b| opening\b)"),
    re.compile(r"\b(?i:role|position)\s*:\s*(?P<t>[A-Z][^\n.|]{2,90}?)" + _ROLE_END),
    re.compile(r"application for (?:the )?(?P<t>[A-Z][^\n.]{3,80}?)(?:\s+-\s+[A-Za-z0-9_-]*\d[A-Za-z0-9_-]*)?\s*(?:\.|,| at |\(|\n|$)"),
)
_JOB_CODE_PATTERNS = (
    re.compile(r"\b(?:job|requisition|req|position|posting|reference|vacancy)\s*(?:id|code|number|no\.?|#|ref(?:erence)?)\s*[:#\-]?\s*"
               r"(?P<c>(?:[A-Z]{1,4}[-_]?)?\d{4,12})\b", re.IGNORECASE),
    re.compile(r"\(\s*(?:ID|Req)\s*[:#]?\s*(?P<c>\d{5,12})\s*\)", re.IGNORECASE),
    re.compile(r"\b(?P<c>(?:JR|REQ|R)[-_]?\d{5,9})\b"),
)


def job_code(subject: str, body_text: str) -> str:
    """The employer's job or requisition ID written in the message ("Job ID: 2876543", "JR1234567")."""
    for text in (subject, body_text):
        for pattern in _JOB_CODE_PATTERNS:
            found = pattern.search(text or "")
            if found:
                return found.group("c").upper()
    return ""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def ensure_table(connection: sqlite3.Connection) -> None:
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS email_application_suggestions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            gmail_message_id TEXT NOT NULL UNIQUE,
            company_guess TEXT NOT NULL DEFAULT '',
            title_guess TEXT NOT NULL DEFAULT '',
            subject TEXT NOT NULL DEFAULT '',
            sender TEXT NOT NULL DEFAULT '',
            received_at TEXT,
            status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'added', 'dismissed')),
            application_id INTEGER,
            created_at TEXT NOT NULL,
            job_code TEXT NOT NULL DEFAULT '',
            added_automatically INTEGER NOT NULL DEFAULT 0
        )
        """
    )
    columns = {row[1] for row in connection.execute("PRAGMA table_info(email_application_suggestions)")}
    if "job_code" not in columns:
        connection.execute("ALTER TABLE email_application_suggestions ADD COLUMN job_code TEXT NOT NULL DEFAULT ''")
    if "added_automatically" not in columns:
        connection.execute("ALTER TABLE email_application_suggestions ADD COLUMN added_automatically INTEGER NOT NULL DEFAULT 0")


def gmail_link(suggestion: sqlite3.Row) -> str:
    """Open the email in the mailbox it was read from."""
    account = suggestion["account_email"] if "account_email" in suggestion.keys() else None
    mailbox = f"?authuser={quote(account)}" if account else "u/0/"
    return f"https://mail.google.com/mail/{mailbox}#all/{suggestion['gmail_message_id']}"


def guess_company(sender: str) -> str:
    """Best-effort company name from the sender (an ATS address like qualcomm@myworkday.com)."""
    sender = sender.strip()
    if "<" in sender:
        display, _, address = sender.partition("<")
        display, email = display.strip().strip('"'), address.rstrip("> ").strip()
    else:
        display, email = "", sender  # a bare address has no display name
    local, _, domain = email.partition("@")
    domain = domain.lower().strip()
    registered = ".".join(domain.split(".")[-2:]) if domain else ""
    generic = r"(no[-_ ]?reply|noreply|careers?|jobs?|talent|recruiting|recruitment|hr|mailer|notifications?|team)"
    if registered in _JOB_BOARD_DOMAINS:
        return ""  # the board is not the employer
    if registered in _ATS_DOMAINS or domain in _ATS_DOMAINS:
        # an ATS sends for many companies: its own name is the company unless the sender is generic
        label = display if (re.fullmatch(generic, local, re.IGNORECASE) and display) else local
    elif display and not re.fullmatch(generic, display, re.IGNORECASE) and "@" not in display:
        label = display
    else:
        parts = domain.split(".")
        label = parts[-2] if len(parts) >= 2 else local
    label = re.sub(r"(?i)\b(no[-_ ]?reply|careers?|jobs?|talent|recruiting|recruitment|team)\b", "", label)
    label = re.sub(r"[-_.@]+", " ", label).strip()
    return label.title() if label.islower() else label


_COMPANY_IN_TEXT = re.compile(
    r"(?:[Aa]pplication was sent to|[Ii]tems were sent to|[Tt]hank(?:s| you) for applying (?:to|at|with)|[Aa]pplication (?:to|with)|[Aa]pplying (?:to|at)|"
    r"[Aa]pplied (?:for|to) [^.!\n]{3,90}? at|[Aa]pplication (?:acknowledge?ment )?for [^.!\n]{3,90}? at) (?:the )?"
    r"(?P<c>[A-Z][A-Za-z0-9&.' -]{1,40}?)(?=[!.,\n|]| for | - | as | team|$)"
)


def best_company(sender: str, subject: str, snippet: str, body_text: str) -> str:
    """The company named in the message itself ("Thank you for applying to Coinbase") if there is one,
    otherwise the one the sender suggests."""
    # LinkedIn's subject ends with the company exactly as written, even "super.money".
    sent = re.search(r"application was sent to (?P<c>[^\n!|]{2,60}?)\s*$", (subject or "").strip(), re.IGNORECASE)
    if sent and "linkedin.com" in sender.lower():
        return sent.group("c").strip()
    for text in (subject, snippet, body_text):
        found = _COMPANY_IN_TEXT.search(re.sub(r"[ \t]+", " ", text or ""))
        if found:
            name = found.group("c").strip(" -.")
            # "...applying to the Platform Engineer role at Initech" names a job, not a company
            if not re.search(r"(?i)\b(role|position|job|opening|opportunity|team|at)\b", name):
                return name
    guessed = guess_company(sender)
    return "" if guessed.casefold() in _HIRING_SOFTWARE_NAMES else guessed


def _linkedin_title(company: str, body_text: str) -> str:
    """LinkedIn writes: "... sent to Acme Acme Software Engineer Acme · Bengaluru"."""
    if not company:
        return ""
    name = re.escape(company)
    # The heading may be repeated before the title, so the title itself never contains "sent to".
    found = re.search(rf"sent to {name}(?:\s+{name})?\s+(?P<t>(?:(?!sent to ).){{3,90}}?)\s+{name}\s*[·|•]",
                      re.sub(r"\s+", " ", body_text or ""))
    return found.group("t").strip(" -:") if found else ""


def clean_title(title: str) -> str:
    title = re.sub(r"\s*\((?:job\s*)?(?:id|req)\b[^)]*\)", "", title or "", flags=re.IGNORECASE)
    title = re.sub(r"^(?:job|position|role|opening) of\s+", "", title.strip(" -:\"'"), flags=re.IGNORECASE)
    return re.sub(r"\s+(?:position|role|opening)$", "", title, flags=re.IGNORECASE).strip(" -:\"'")


def guess_title(subject: str, snippet: str, body_text: str) -> str:
    sent = re.search(r"application was sent to (?P<c>[^\n!|]{2,60}?)\s*$", (subject or "").strip(), re.IGNORECASE)
    if sent:
        title = _linkedin_title(sent.group("c").strip(), body_text) or _linkedin_title(sent.group("c").strip(), snippet)
        if title:
            return title
    for text in (body_text, snippet, subject):
        flat = re.sub(r"[ \t]+", " ", text or "")
        for pattern in _ROLE_PATTERNS:
            found = pattern.search(flat)
            if found:
                title = clean_title(found.group("t"))
                if 3 <= len(title) <= 120:
                    return title
    return ""


def record_suggestion(connection: sqlite3.Connection, *, message_id: str, received_at: str | None, sender: str, subject: str,
                      snippet: str, body_text: str) -> None:
    ensure_table(connection)
    connection.execute(
        """
        INSERT INTO email_application_suggestions
            (gmail_message_id, company_guess, title_guess, subject, sender, received_at, created_at, job_code)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(gmail_message_id) DO UPDATE SET
            company_guess = excluded.company_guess, title_guess = excluded.title_guess, job_code = excluded.job_code
        WHERE status = 'pending'
        """,
        (message_id, best_company(sender, subject, snippet, body_text)[:255], guess_title(subject, snippet, body_text)[:255], subject[:300], sender[:300],
         received_at, _utc_now(), job_code(subject, body_text)[:40]),
    )


def _insert(connection: sqlite3.Connection, table: str, values: dict[str, Any]) -> int:
    """Insert only the columns this database has (older databases lack some optional ones)."""
    columns = {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}
    kept = {key: value for key, value in values.items() if key in columns}
    names = ", ".join(kept)
    cursor = connection.execute(f"INSERT INTO {table} ({names}) VALUES ({', '.join('?' * len(kept))})", tuple(kept.values()))
    return int(cursor.lastrowid)


def _row(row: sqlite3.Row) -> dict[str, Any]:
    return {key: row[key] for key in row.keys()}


@router.get("")
def list_suggestions(
    review_status: str = Query("pending", pattern="^(pending|added|dismissed|all)$"),
    connection: sqlite3.Connection = Depends(get_application_db),
) -> dict[str, Any]:
    ensure_table(connection)
    where, params = ("", ()) if review_status == "all" else ("WHERE status = ?", (review_status,))
    rows = connection.execute(
        f"SELECT * FROM email_application_suggestions {where} ORDER BY COALESCE(received_at, created_at) DESC LIMIT 200", params
    ).fetchall()
    items = []
    for row in rows:
        item = _row(row)
        if not item["company_guess"] or "@" in item["company_guess"]:  # a guess made by an older version
            item["company_guess"] = best_company(item["sender"], item["subject"], "", "")
        # If you already track a job at this company, this email may simply be its confirmation.
        try:
            tracked = connection.execute(
                """
                SELECT a.id, a.status, j.title FROM applications a JOIN jobs j ON j.id = a.job_id JOIN companies c ON c.id = j.company_id
                WHERE lower(c.name) = lower(?) ORDER BY a.id
                """,
                (item["company_guess"],),
            ).fetchall()
        except sqlite3.OperationalError:
            tracked = []
        item["already_tracked_titles"] = [r["title"] for r in tracked]
        item["already_tracked"] = [{"application_id": r["id"], "title": r["title"], "status": r["status"]} for r in tracked]
        items.append(item)
    return {"items": items}


class AddSuggestion(BaseModel):
    company: str = Field(min_length=1, max_length=255)
    title: str = Field(min_length=1, max_length=255)
    url: str | None = Field(default=None, max_length=1000)


@router.post("/{suggestion_id}/add", status_code=status.HTTP_201_CREATED)
def add_suggestion(
    request: AddSuggestion,
    suggestion_id: int = ApiPath(ge=1),
    connection: sqlite3.Connection = Depends(get_application_db),
) -> dict[str, Any]:
    """Track this application as Applied (you confirm the company and role first)."""
    ensure_table(connection)
    suggestion = connection.execute("SELECT * FROM email_application_suggestions WHERE id = ?", (suggestion_id,)).fetchone()
    if suggestion is None:
        raise HTTPException(status_code=404, detail="Suggestion not found.")
    if suggestion["status"] == "added":
        raise HTTPException(status_code=409, detail="This application was already added to your tracker.")

    application_id, job_id = _create_application(
        connection, suggestion, request.company.strip(), request.title.strip(), url=(request.url or "").strip(),
        note="Added from your confirmation email (you confirmed the company and role).",
    )
    connection.commit()
    return {"suggestion_id": suggestion_id, "application_id": application_id, "job_id": job_id, "status": "applied"}


def _create_application(connection: sqlite3.Connection, suggestion: sqlite3.Row, company_name: str, title: str, *,
                        note: str, url: str = "", job_id: int | None = None, automatic: bool = False) -> tuple[int, int]:
    """Add one Applied application for a confirmation email, on an existing job when its ID is known."""
    now = _utc_now()
    job_now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()  # jobs store plain UTC times, without "+00:00"
    message_id = suggestion["gmail_message_id"]
    if job_id is None:
        company = connection.execute("SELECT id FROM companies WHERE name = ? COLLATE NOCASE", (company_name,)).fetchone()
        company_id = int(company["id"]) if company else _insert(connection, "companies", {"name": company_name, "source_type": "email", "created_at": now})
        external_id = f"email-{message_id}"
        url = url or gmail_link(suggestion)
        job_columns = {row[1] for row in connection.execute("PRAGMA table_info(jobs)")}
        if "external_id" in job_columns:
            job = connection.execute("SELECT id FROM jobs WHERE source = 'email_application' AND external_id = ?", (external_id,)).fetchone()
        else:
            job = connection.execute("SELECT id FROM jobs WHERE source = 'email_application' AND url = ?", (url,)).fetchone()
        job_id = int(job["id"]) if job else _insert(connection, "jobs", {
            "company_id": company_id, "external_id": external_id, "title": title, "location": None, "url": url,
            "description": "Added from an application confirmation email. Open the original email for the posting details.",
            "source": "email_application", "first_seen_at": job_now, "last_seen_at": job_now, "is_active": 1,
            "created_at": job_now, "updated_at": job_now,  # NOT NULL in the real jobs table
        })
    if connection.execute("SELECT 1 FROM applications WHERE job_id = ?", (job_id,)).fetchone():
        raise HTTPException(status_code=409, detail="This job is already tracked.")

    application_id = _insert(connection, "applications", {
        "job_id": job_id, "status": "applied", "applied_at": suggestion["received_at"] or now, "created_at": now, "updated_at": now,
        "notes": note,
    })
    connection.execute(
        "UPDATE email_application_suggestions SET status = 'added', application_id = ?, added_automatically = ? WHERE id = ?",
        (application_id, int(automatic), suggestion["id"]),
    )
    return application_id, job_id


def _words(text: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", (text or "").casefold()).split())


def company_key(name: str) -> str:
    """"Acme Technologies India Pvt. Ltd." and "Acme" are the same employer."""
    words = _words(name).split()
    while len(words) > 1 and words[-1] in {"inc", "ltd", "limited", "llp", "llc", "pvt", "private", "india", "technologies", "technology", "labs", "careers"}:
        words.pop()
    return " ".join(words)


def has_code(code: str, *texts: str | None) -> bool:
    """The ID appears as a whole number or token ("2031208" in ".../Software-Engineer_2031208-1")."""
    return bool(code) and any(re.search(rf"(?<![A-Za-z0-9]){re.escape(code)}(?![0-9])", text or "", re.IGNORECASE) for text in texts)


def auto_track(connection: sqlite3.Connection) -> int:
    """Add the clear confirmations to the tracker as Applied. Unclear ones stay for you. Returns how many."""
    ensure_table(connection)
    added = 0
    job_columns = {row[1] for row in connection.execute("PRAGMA table_info(jobs)")}
    external = "j.external_id" if "external_id" in job_columns else "NULL"
    pending = connection.execute("SELECT * FROM email_application_suggestions WHERE status = 'pending' ORDER BY received_at, id").fetchall()
    for suggestion in pending:
        company, raw_title = suggestion["company_guess"].strip(), suggestion["title_guess"].strip()
        title, code = clean_title(raw_title), suggestion["job_code"].strip() or job_code(raw_title, "")
        key = company_key(company)
        if not key or "@" in company:
            continue
        jobs = [row for row in connection.execute(
            f"SELECT j.id, j.title, j.url, {external} AS external_id, c.name AS company FROM jobs j JOIN companies c ON c.id = j.company_id")
            if company_key(row["company"]) == key]
        by_code = [row for row in jobs if has_code(code, row["external_id"], row["url"])]
        by_title = [row for row in jobs if title and _words(row["title"]) == _words(title)]
        job = by_code[0] if by_code else (by_title[0] if len(by_title) == 1 and not code else None)
        role = title or (job["title"] if job else "")
        if not role:
            continue  # nothing says which role it was

        tracked = connection.execute(
            f"SELECT a.id, a.status, j.id AS job_id, j.title, j.url, {external} AS external_id, c.name AS company FROM applications a "
            "JOIN jobs j ON j.id = a.job_id JOIN companies c ON c.id = j.company_id").fetchall()
        here = [row for row in tracked if company_key(row["company"]) == key]
        same = next((row for row in here if (job and row["job_id"] == job["id"]) or has_code(code, row["external_id"], row["url"])
                     or (not code and _words(clean_title(row["title"])) == _words(role))), None)
        if same:
            # Already in your tracker: this email is its confirmation.
            if same["status"] in ("saved", "preparing", "ready_to_apply"):
                connection.execute("UPDATE applications SET status = 'applied', applied_at = ?, updated_at = ? WHERE id = ?",
                                   (suggestion["received_at"] or _utc_now(), _utc_now(), same["id"]))
                added += 1
            connection.execute("UPDATE email_application_suggestions SET status = 'added', application_id = ?, added_automatically = 1 WHERE id = ?",
                               (same["id"], suggestion["id"]))
            continue
        if here and not code and any(set(_words(row["title"]).split()) & set(_words(role).split()) for row in here):
            continue  # could be the job you already track, worded differently: you decide
        note = "Added automatically from your confirmation email." + (f" Job ID {code}." if code else "")
        try:
            _create_application(connection, suggestion, job["company"] if job else company, role, note=note,
                                job_id=int(job["id"]) if job else None, automatic=True)
        except HTTPException:
            continue
        added += 1
    connection.commit()
    return added


class LinkSuggestion(BaseModel):
    application_id: int = Field(ge=1)


@router.post("/{suggestion_id}/link")
def link_suggestion(
    request: LinkSuggestion,
    suggestion_id: int = ApiPath(ge=1),
    connection: sqlite3.Connection = Depends(get_application_db),
) -> dict[str, Any]:
    """This email is the confirmation of a job you already track: mark it Applied, dated by the email."""
    from app.email.gmail_integration import _apply_proposed_status  # imported here: that module imports this one

    ensure_table(connection)
    suggestion = connection.execute("SELECT * FROM email_application_suggestions WHERE id = ?", (suggestion_id,)).fetchone()
    if suggestion is None:
        raise HTTPException(status_code=404, detail="Suggestion not found.")
    if suggestion["status"] != "pending":
        raise HTTPException(status_code=409, detail="This email was already handled.")
    application = connection.execute("SELECT id, status FROM applications WHERE id = ?", (request.application_id,)).fetchone()
    if application is None:
        raise HTTPException(status_code=404, detail="That application is not in your tracker.")
    before = str(application["status"])
    # Only an application you saved or prepared moves to Applied; one already past that keeps its stage.
    after = before
    if before in ("saved", "preparing", "ready_to_apply"):
        _, after = _apply_proposed_status(connection, request.application_id, "applied", occurred_at=suggestion["received_at"])
    connection.execute(
        "UPDATE email_application_suggestions SET status = 'added', application_id = ?, added_automatically = 0 WHERE id = ?",
        (request.application_id, suggestion_id),
    )
    connection.commit()
    return {"suggestion_id": suggestion_id, "application_id": request.application_id, "status_before": before, "status": after,
            "applied_at": suggestion["received_at"]}


@router.post("/{suggestion_id}/dismiss")
def dismiss_suggestion(
    suggestion_id: int = ApiPath(ge=1), connection: sqlite3.Connection = Depends(get_application_db)
) -> dict[str, Any]:
    ensure_table(connection)
    cursor = connection.execute(
        "UPDATE email_application_suggestions SET status = 'dismissed' WHERE id = ? AND status = 'pending'", (suggestion_id,)
    )
    connection.commit()
    if cursor.rowcount == 0:
        raise HTTPException(status_code=404, detail="No pending suggestion with that id.")
    return {"suggestion_id": suggestion_id, "status": "dismissed"}
