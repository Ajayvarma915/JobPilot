from __future__ import annotations

import base64
import html
import json
import logging
import os
import re
import secrets
import sqlite3
import threading
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Cookie, Depends, HTTPException, Path as ApiPath, Query, status
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel, Field

from app.applications.tracker import get_application_db
from app.email import untracked
from app.db.database import resolve_database_path

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/email", tags=["email"])

GMAIL_READONLY_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
GMAIL_SCOPES = [GMAIL_READONLY_SCOPE]
PROJECT_ROOT = Path(__file__).resolve().parents[2]
OAUTH_STATE_TTL_MINUTES = 10
MAX_EMAIL_BODY_CHARS = 40_000
MAX_STORED_SNIPPET_CHARS = 1_200
MAX_GMAIL_ACCOUNTS = 5
_SYNC_RUNNING = threading.Lock()  # one read of the mailboxes at a time

EmailEventType = Literal[
    "application_confirmation",
    "assessment_invitation",
    "interview_invitation",
    "offer",
    "rejection",
]
ReviewDecision = Literal["approve", "ignore"]

APPLICATION_STATUS_ORDER = {
    "saved": 0,
    "preparing": 1,
    "ready_to_apply": 2,
    "applied": 3,
    "assessment": 4,
    "interview": 5,
    "offer": 6,
    "rejected": 6,
    "withdrawn": 6,
}
TERMINAL_APPLICATION_STATUSES = {"offer", "rejected", "withdrawn"}
# A job you track but have not yet marked as applied. Only an application CONFIRMATION email can move it
# forward (to Applied): that email is the proof that you applied.
PRE_APPLIED_STATUSES = {"saved", "preparing", "ready_to_apply"}
# A match this strong (company and role both clearly in the email) is applied without waiting for you,
# when automatic updates are on. Offers and rejections need an even stronger match.
AUTO_APPLY_MATCH = 0.90
AUTO_APPLY_MATCH_TERMINAL = 0.95
# Suggested next step and follow-up delay, applied only when the user approves an event that
# changes the status, and never over a next action or date the user already entered.
# Nothing is ever sent to a recruiter; these are reminders for the user.
SUGGESTED_FOLLOW_UPS = {
    "assessment": ("Complete the online assessment", 3),
    "interview": ("Prepare for and attend the interview", 5),
    "offer": ("Review the offer and reply to the employer", 3),
}

PROPOSED_STATUS_BY_EVENT = {
    "application_confirmation": "applied",
    "assessment_invitation": "assessment",
    "interview_invitation": "interview",
    "offer": "offer",
    "rejection": "rejected",
}


class GmailSyncRequest(BaseModel):
    days_back: int = Field(default=180, ge=1, le=365)
    max_messages: int = Field(default=100, ge=1, le=500)


class EmailEventReviewRequest(BaseModel):
    decision: ReviewDecision
    application_id: int | None = Field(default=None, ge=1)
    note: str | None = Field(default=None, max_length=1_000)


class _HTMLTextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip_depth = 0

    def handle_starttag(
        self,
        tag: str,
        attrs: list[tuple[str, str | None]],
    ) -> None:
        if tag.lower() in {"script", "style", "head", "title"}:
            self._skip_depth += 1
        elif tag.lower() in {"br", "p", "div", "li", "tr"}:
            self.parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in {"script", "style", "head", "title"} and self._skip_depth:
            self._skip_depth -= 1
        elif tag.lower() in {"p", "div", "li", "tr"}:
            self.parts.append(" ")

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0:
            self.parts.append(data)


def _database_path() -> Path:
    return resolve_database_path()


def _demo_private_dir() -> Path | None:
    """The demo keeps its own (empty) place for Gmail files, so it can never read or delete yours."""
    if os.getenv("JOBPILOT_DEMO") != "1":
        return None
    return Path(os.getenv("JOBPILOT_USER_DATA_DIR") or PROJECT_ROOT / "data" / "demo" / "user_data")


def _client_secrets_path() -> Path:
    demo = _demo_private_dir()
    if demo:
        return demo / "credentials" / "gmail_oauth_client.json"
    configured = os.getenv("JOBPILOT_GOOGLE_CLIENT_SECRETS")
    if configured:
        return Path(configured).expanduser().resolve()
    return PROJECT_ROOT / "credentials" / "gmail_oauth_client.json"


def _token_path(account_id: int = 1) -> Path:
    """Where one account's sign-in is kept. The first account keeps the original file name."""
    base = _base_token_path()
    return base if account_id == 1 else base.with_name(f"{base.stem}_{account_id}{base.suffix}")


def _base_token_path() -> Path:
    demo = _demo_private_dir()
    if demo:
        return demo / "tokens" / "gmail_token.json"
    configured = os.getenv("JOBPILOT_GMAIL_TOKEN_PATH")
    if configured:
        return Path(configured).expanduser().resolve()
    return PROJECT_ROOT / "tokens" / "gmail_token.json"


def _oauth_redirect_uri() -> str:
    configured = os.getenv("JOBPILOT_GMAIL_REDIRECT_URI")
    if configured:
        return configured.strip()
    return "http://127.0.0.1:8000/api/email/oauth/callback"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _ensure_email_schema(connection: sqlite3.Connection) -> None:
    """Create only email-integration tables; never alter job/application rows."""
    connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS email_oauth_states (
            state TEXT PRIMARY KEY,
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            code_verifier TEXT
        );

        CREATE TABLE IF NOT EXISTS email_sync_state (
            id INTEGER PRIMARY KEY,
            email_address TEXT,
            connected_at TEXT,
            last_sync_at TEXT,
            last_sync_imported INTEGER NOT NULL DEFAULT 0,
            last_sync_scanned INTEGER NOT NULL DEFAULT 0,
            last_error TEXT,
            next_page_token TEXT,
            sync_query_days_back INTEGER
        );

        CREATE TABLE IF NOT EXISTS email_settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS email_scanned_messages (
            gmail_message_id TEXT PRIMARY KEY,
            gmail_thread_id TEXT,
            processed_at TEXT NOT NULL,
            disposition TEXT NOT NULL CHECK (disposition IN ('event', 'unclassified'))
        );

        CREATE TABLE IF NOT EXISTS application_email_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            gmail_message_id TEXT NOT NULL UNIQUE,
            gmail_thread_id TEXT,
            received_at TEXT,
            sender TEXT NOT NULL DEFAULT '',
            subject TEXT NOT NULL DEFAULT '',
            snippet TEXT NOT NULL DEFAULT '',
            event_type TEXT NOT NULL CHECK (event_type IN (
                'application_confirmation',
                'assessment_invitation',
                'interview_invitation',
                'offer',
                'rejection'
            )),
            classification_confidence REAL NOT NULL,
            matched_application_id INTEGER,
            match_confidence REAL NOT NULL DEFAULT 0,
            proposed_status TEXT NOT NULL CHECK (proposed_status IN (
                'applied', 'assessment', 'interview', 'offer', 'rejected'
            )),
            review_status TEXT NOT NULL DEFAULT 'pending'
                CHECK (review_status IN ('pending', 'approved', 'ignored')),
            review_note TEXT,
            before_status TEXT,
            after_status TEXT,
            reviewed_at TEXT,
            created_at TEXT NOT NULL,
            FOREIGN KEY (matched_application_id)
                REFERENCES applications(id) ON DELETE SET NULL
        );

        CREATE INDEX IF NOT EXISTS ix_email_events_review_status
            ON application_email_events(review_status, received_at);
        CREATE INDEX IF NOT EXISTS ix_email_events_application
            ON application_email_events(matched_application_id, received_at);
        """
    )

    # Additive migration for databases created by earlier iterations of the
    # Gmail integration. CREATE TABLE IF NOT EXISTS does not add new columns.
    oauth_state_columns = {
        row[1] for row in connection.execute("PRAGMA table_info(email_oauth_states)").fetchall()
    }
    if "code_verifier" not in oauth_state_columns:
        connection.execute("ALTER TABLE email_oauth_states ADD COLUMN code_verifier TEXT")

    sync_columns = {
        row[1] for row in connection.execute("PRAGMA table_info(email_sync_state)").fetchall()
    }
    if "next_page_token" not in sync_columns:
        connection.execute("ALTER TABLE email_sync_state ADD COLUMN next_page_token TEXT")
    if "sync_query_days_back" not in sync_columns:
        connection.execute("ALTER TABLE email_sync_state ADD COLUMN sync_query_days_back INTEGER")
    _allow_more_accounts(connection)

    # Preserve idempotency for events imported before the scanned-message index existed.
    connection.execute(
        """
        INSERT OR IGNORE INTO email_scanned_messages (
            gmail_message_id, gmail_thread_id, processed_at, disposition
        )
        SELECT gmail_message_id, gmail_thread_id, created_at, 'event'
        FROM application_email_events
        """
    )

    # One-time cleanup: older classifier versions could import newsletters and
    # campus-placement advertisements as lifecycle events. Preserve those rows
    # for audit, but remove them from the actionable pending queue.
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS email_processing_migrations (
            name TEXT PRIMARY KEY,
            applied_at TEXT NOT NULL
        )
        """
    )
    # One-time: look again at recent mail that was skipped as "not classified", now that unmatched
    # application confirmations are kept as suggestions instead of being dropped.
    suggestions_migration = "untracked_application_suggestions_v1"
    if not connection.execute("SELECT 1 FROM email_processing_migrations WHERE name = ?", (suggestions_migration,)).fetchone():
        untracked.ensure_table(connection)
        connection.execute(
            "DELETE FROM email_scanned_messages WHERE disposition = 'unclassified' AND processed_at >= ?",
            ((datetime.now(timezone.utc) - timedelta(days=45)).isoformat(),),
        )
        connection.execute(
            "INSERT INTO email_processing_migrations(name, applied_at) VALUES (?, ?)", (suggestions_migration, _utc_now())
        )
    # One-time: read again the mail skipped before more confirmation wordings (LinkedIn, Workday, Indeed,
    # Naukri, company sites) and job IDs were recognised.
    wider_migration = "wider_confirmations_and_job_ids_v4"
    if not connection.execute("SELECT 1 FROM email_processing_migrations WHERE name = ?", (wider_migration,)).fetchone():
        connection.execute("DELETE FROM email_scanned_messages WHERE disposition = 'unclassified'")
        untracked.ensure_table(connection)
        connection.execute("DELETE FROM email_application_suggestions WHERE status = 'pending'")
        if connection.execute("SELECT 1 FROM sqlite_master WHERE name = 'email_sync_state'").fetchone():
            connection.execute("UPDATE email_sync_state SET next_page_token = NULL")
        connection.execute("INSERT INTO email_processing_migrations(name, applied_at) VALUES (?, ?)", (wider_migration, _utc_now()))
    # One-time: read again the mail that was skipped before rejections in LinkedIn's formatted copy and
    # LinkedIn job titles were understood. Waiting suggestions are filled in, not removed.
    linkedin_migration = "linkedin_text_and_rejections_v5"
    if not connection.execute("SELECT 1 FROM email_processing_migrations WHERE name = ?", (linkedin_migration,)).fetchone():
        connection.execute("DELETE FROM email_scanned_messages WHERE disposition = 'unclassified'")
        if connection.execute("SELECT 1 FROM sqlite_master WHERE name = 'email_sync_state'").fetchone():
            connection.execute("UPDATE email_sync_state SET next_page_token = NULL")
        connection.execute("INSERT INTO email_processing_migrations(name, applied_at) VALUES (?, ?)", (linkedin_migration, _utc_now()))
    strict_migration = "strict_submitted_application_events_v1"
    migration_done = connection.execute(
        "SELECT 1 FROM email_processing_migrations WHERE name = ?",
        (strict_migration,),
    ).fetchone()
    if not migration_done:
        connection.execute(
            """
            UPDATE application_email_events
            SET review_status = 'ignored',
                review_note = COALESCE(
                    review_note,
                    'Automatically ignored during the submitted-application-only Gmail filtering upgrade.'
                ),
                reviewed_at = COALESCE(reviewed_at, ?)
            WHERE review_status = 'pending'
            """,
            (_utc_now(),),
        )
        connection.execute(
            "INSERT INTO email_processing_migrations(name, applied_at) VALUES (?, ?)",
            (strict_migration, _utc_now()),
        )
    _remember_which_account(connection)
    connection.commit()


def _allow_more_accounts(connection: sqlite3.Connection) -> None:
    """Older databases allowed exactly one account (CHECK id = 1). Rebuild that table, keeping its row."""
    table = connection.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'email_sync_state'").fetchone()
    if not table or "CHECK (id = 1)" not in table[0]:
        return
    columns = ("id, email_address, connected_at, last_sync_at, last_sync_imported, last_sync_scanned, "
               "last_error, next_page_token, sync_query_days_back")
    connection.executescript(
        f"""
        BEGIN;
        CREATE TABLE email_sync_state_accounts (
            id INTEGER PRIMARY KEY,
            email_address TEXT,
            connected_at TEXT,
            last_sync_at TEXT,
            last_sync_imported INTEGER NOT NULL DEFAULT 0,
            last_sync_scanned INTEGER NOT NULL DEFAULT 0,
            last_error TEXT,
            next_page_token TEXT,
            sync_query_days_back INTEGER
        );
        INSERT INTO email_sync_state_accounts ({columns}) SELECT {columns} FROM email_sync_state;
        DROP TABLE email_sync_state;
        ALTER TABLE email_sync_state_accounts RENAME TO email_sync_state;
        COMMIT;
        """
    )


def _remember_which_account(connection: sqlite3.Connection) -> None:
    """Note which mailbox each email came from, so "open in Gmail" opens the right one."""
    untracked.ensure_table(connection)
    for table in ("application_email_events", "email_application_suggestions"):
        if "account_email" not in {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}:
            connection.execute(f"ALTER TABLE {table} ADD COLUMN account_email TEXT")
            # Everything read before this came from the one account there was.
            connection.execute(f"UPDATE {table} SET account_email = (SELECT email_address FROM email_sync_state WHERE id = 1)")


def _credentials_file_configured() -> bool:
    return _client_secrets_path().is_file()


def _google_flow(
    state: str | None = None,
    *,
    code_verifier: str | None = None,
) -> Any:
    secrets_path = _client_secrets_path()
    if not secrets_path.is_file():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "Gmail OAuth is not configured. Add your Google OAuth web-client "
                "JSON at credentials/gmail_oauth_client.json or set "
                "JOBPILOT_GOOGLE_CLIENT_SECRETS."
            ),
        )
    try:
        from google_auth_oauthlib.flow import Flow
    except ImportError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "Gmail dependencies are not installed. Run the documented pip "
                "install command for google-api-python-client, "
                "google-auth-httplib2, and google-auth-oauthlib."
            ),
        ) from exc

    try:
        flow = Flow.from_client_secrets_file(
            str(secrets_path),
            scopes=GMAIL_SCOPES,
            state=state,
            code_verifier=code_verifier,
            # Generate a verifier only when starting a new authorization.
            # During the callback, reuse the verifier saved with the OAuth state.
            autogenerate_code_verifier=code_verifier is None,
        )
    except (ValueError, OSError) as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=(
                "The Google OAuth client JSON could not be read. Verify that "
                "it is a valid Web application OAuth client file."
            ),
        ) from exc
    flow.redirect_uri = _oauth_redirect_uri()
    return flow


def _save_token(credentials: Any, account_id: int = 1) -> None:
    path = _token_path(account_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = path.with_suffix(path.suffix + ".tmp")
    temporary_path.write_text(credentials.to_json(), encoding="utf-8")
    try:
        os.chmod(temporary_path, 0o600)
    except OSError:
        # Windows ACLs govern access there; chmod is best-effort cross-platform.
        pass
    temporary_path.replace(path)


# Saved as the sync error when Google rejects the stored sign-in, so the app stops calling Gmail "connected".
GMAIL_RECONNECT_MESSAGE = (
    "Gmail authorization could not be refreshed. Disconnect Gmail and reconnect it."
)


def _load_credentials(account_id: int = 1) -> Any:
    path = _token_path(account_id)
    if not path.is_file():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Gmail is not connected. Open /api/email/oauth/start first.",
        )

    try:
        from google.auth.exceptions import TransportError
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
    except ImportError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "Gmail dependencies are not installed. Install the Google API "
                "client packages listed in requirements.txt."
            ),
        ) from exc

    try:
        credentials = Credentials.from_authorized_user_file(
            str(path),
            GMAIL_SCOPES,
        )
        if not credentials.has_scopes(GMAIL_SCOPES):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=(
                    "The saved Google authorization lacks Gmail read-only access. "
                    "Disconnect Gmail and authorize again."
                ),
            )
        if not credentials.valid:
            if credentials.expired and credentials.refresh_token:
                credentials.refresh(Request())
                _save_token(credentials, account_id)
            else:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail=(
                        "The saved Gmail authorization is no longer valid. "
                        "Disconnect Gmail and reconnect it."
                    ),
                )
        return credentials
    except HTTPException:
        raise
    except TransportError as exc:
        # Offline, or Google unreachable: the saved sign-in may well be fine.
        logger.warning("Could not reach Google to refresh Gmail access: %s", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Google could not be reached. Check your connection and sync again.",
        ) from exc
    except Exception as exc:
        logger.warning("Could not load Gmail credentials: %s", type(exc).__name__)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=GMAIL_RECONNECT_MESSAGE) from exc


def _gmail_service(account_id: int = 1) -> Any:
    credentials = _load_credentials(account_id)
    try:
        from googleapiclient.discovery import build
    except ImportError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "Gmail API dependencies are missing. Install the Google API "
                "client packages listed in requirements.txt."
            ),
        ) from exc

    try:
        return build("gmail", "v1", credentials=credentials, cache_discovery=False)
    except Exception as exc:
        logger.warning("Could not initialize Gmail API client: %s", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="The Gmail API client could not be initialized.",
        ) from exc


def _normalise_text(value: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", value.lower())).strip()


_CONFIRMATION_SUBJECT_RE = re.compile(
    r"application was sent to|thank(?:s| you) for (?:applying|your application)|application (?:has been |was )?(?:received|submitted)|"
    r"received your application|successfully applied|indeed application|next steps for your application",
    re.IGNORECASE,
)


# "After careful review ... we will not ..." (the text is already lower case with punctuation removed).
_AFTER_REVIEW_REJECTION_RE = re.compile(
    r"after (?:careful )?(?:review|reviewing|consideration)\b(?:(?!\bif\b).){0,160}?\b(?:do not meet|not be moving|not to move|not moving forward|"
    r"not to proceed|not be proceeding|unable to|unfortunately|other candidates|not been selected|not selected)\b"
)

# A rejection said outright ("we have decided not to proceed forward with your application"), in the many
# ways it is worded. These often open with "thank you for applying", so they are read before confirmations.
_STATED_REJECTION_RE = re.compile(
    r"\b(?:decided|chosen|elected) not to (?:proceed|move|progress|continue|go)(?: forward| ahead| further)? with (?:your|this) "
    r"(?:application|candidacy|profile)\b"
    r"|\b(?:will|are|am|shall) not (?:be )?(?:proceeding|moving|progressing|continuing|going)(?: forward| ahead| further)? with (?:your|this) "
    r"(?:application|candidacy|profile)\b"
    r"|\b(?:identified|selected|found) other (?:applicants|candidates) (?:who|whose)\b"
)


def _said_outright(text: str, pattern: re.Pattern[str]) -> bool:
    """True for a plain rejection sentence, but not for "if we have decided not to ..."."""
    return any(not re.search(r"\bif (?:we|you|your)\b", text[max(0, found.start() - 40):found.start()])
               for found in pattern.finditer(text))


def classify_email(
    *,
    subject: str = "",
    sender: str = "",
    snippet: str = "",
    body_text: str = "",
) -> dict[str, Any] | None:
    """Identify explicit application-lifecycle messages, not general job ads.

    This classifier is intentionally conservative. A message must contain a
    direct transactional phrase; generic mentions of jobs, offers, interviews,
    assessments, hiring, or recruiting are not enough. The caller additionally
    requires a matching application that has been marked as submitted in JobPilot.
    """
    text = _normalise_text(" ".join((subject, sender, snippet, body_text)))
    if not text:
        return None

    promotional_markers = (
        "placement drive",
        "campus hiring",
        "career and placement program",
        "career placement program",
        "training and mentorship",
        "internship with placement support",
        "placement support",
        "job alert",
        "job digest",
        "newsletter",
        "groww digest",
        "you may know",
        "leaving our previous mails on read",
        "gratuity",
        "foreign capital inflow",
        "register for microsoft training",
    )
    # A subject that is itself a confirmation is not an advertisement, even though job boards put
    # "job alerts" and "people you may know" in the footer of it.
    confirmation_subject = bool(_CONFIRMATION_SUBJECT_RE.search(subject or ""))
    checked = _normalise_text(" ".join((subject, sender))) if confirmation_subject else text
    if any(marker in checked for marker in promotional_markers):
        return None

    rules: tuple[tuple[str, tuple[str, ...], float], ...] = (
        (
            "offer",
            (
                "we are pleased to offer you",
                "we re pleased to offer you",
                "we are delighted to offer you",
                "we would like to offer you the position",
                "formal offer of employment for",
                "offer of employment for the",
                "employment offer for the position",
            ),
            0.98,
        ),
        (
            "rejection",
            (
                "we regret to inform you that your application",
                "we are not moving forward with your application",
                "we will not be moving forward with your application",
                "we have decided not to move forward with your application",
                "your application was not selected",
                "your application has not been selected",
                "your application was unsuccessful",
                "we have decided to move forward with other candidates for",
                "decided to move forward with other candidates",
                "decided to pursue other candidates",
                "decided not to proceed with your application",
                "we will not be proceeding with your application",
                "unfortunately we will not be moving forward",
                "unfortunately we are not moving forward",
                "you currently do not meet",
                "determined that you do not meet",
                "decided not to move forward with your",
                "we ve decided not to move forward",
                "we will not be progressing your application",
                "unable to move forward with your application",
                "not moving forward with your candidacy",
                "you have not been shortlisted",
                "chosen to move forward with other candidates",
                "chosen to pursue other candidates",
            ),
            0.97,
        ),
        (
            "assessment_invitation",
            (
                "please complete the online assessment",
                "please complete your online assessment",
                "please complete the coding assessment",
                "invitation to complete the assessment",
                "you are invited to complete the assessment",
                "we invite you to complete the assessment",
                "complete the assessment for your application",
                "take the coding assessment for",
                # Shortlisting is the step between applying and the interviews. JobPilot has no separate
                # "Shortlisted" status, so these move the application to the next stage, "Assessment".
                "you have been shortlisted",
                "your profile has been shortlisted",
                "your application has been shortlisted",
                "shortlisted for the next round",
                "selected for the next round",
                "move you to the next round",
                "complete the coding challenge",
                "take-home assignment",
                "invite you to take the online test",
                "invited to take the online test",
            ),
            0.95,
        ),
        (
            "interview_invitation",
            (
                "we would like to invite you to interview",
                "we would like to invite you for an interview",
                "invite you to interview for",
                "invitation to interview for",
                "interview invitation for",
                "schedule your interview for",
                "schedule an interview for the",
                "please select a time for your interview",
                "arrange an interview for the",
                "your interview has been scheduled",
                "your interview is scheduled",
                "interview has been scheduled for",
                "invite you for a technical interview",
                "invite you to a technical interview",
                "schedule your technical round",
            ),
            0.96,
        ),
        (
            "application_confirmation",
            (
                "thank you for applying to",
                "we have received your application for",
                "we received your application for",
                "application received for the",
                "successfully submitted your application for",
                "your application to the position has been received",
                "your application was sent to",
                "next steps for your application",
                "thanks for applying to",
                "thanks for applying at",
                "thanks for applying for",
                "thank you for applying at",
                "thank you for applying for",
                "thank you for your application",
                "thanks for your application",
                "we have received your application",
                "we ve received your application",
                "we received your application",
                "your application has been received",
                "your application has been submitted",
                "your application has been successfully submitted",
                "your application was submitted",
                "your application was successfully submitted",
                "you have successfully applied",
                "you ve successfully applied",
                "you successfully applied",
                "application submitted successfully",
                "indeed application",
            ),
            0.95,
        ),
    )

    # Many rejections open with "thank you for applying", so the verdict further down has to be read first.
    if _AFTER_REVIEW_REJECTION_RE.search(text) or _said_outright(text, _STATED_REJECTION_RE):
        return {"event_type": "rejection", "confidence": 0.96, "proposed_status": PROPOSED_STATUS_BY_EVENT["rejection"]}

    for event_type, phrases, confidence in rules:
        if event_type == "rejection":
            found = any(_said_outright(text, re.compile(re.escape(phrase))) for phrase in phrases)
        else:
            found = any(phrase in text for phrase in phrases)
        if found:
            return {
                "event_type": event_type,
                "confidence": confidence,
                "proposed_status": PROPOSED_STATUS_BY_EVENT[event_type],
            }

    return None

_LINKEDIN_EXTRAS_RE = re.compile(
    r"Top jobs looking for your skills|View similar jobs|Now, take these next steps|This email was intended for", re.IGNORECASE)


def _extract_body_text(payload: dict[str, Any] | None) -> str:
    if not payload:
        return ""
    plain_parts: list[str] = []
    html_parts: list[str] = []

    def visit(part: dict[str, Any]) -> None:
        # Never download attachments. Recruiting event detection only needs text.
        if part.get("filename"):
            return
        mime_type = str(part.get("mimeType", "")).lower()
        body = part.get("body") or {}
        data = body.get("data")
        if data and mime_type in {"text/plain", "text/html"}:
            try:
                decoded = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))
                text_value = decoded.decode("utf-8", errors="replace")
            except (ValueError, TypeError):
                text_value = ""
            if mime_type == "text/plain":
                plain_parts.append(text_value)
            else:
                html_parts.append(text_value)
        for child in part.get("parts", []) or []:
            if isinstance(child, dict):
                visit(child)

    visit(payload)
    # LinkedIn's plain-text copy leaves out what matters: a rejection says only "Your update from Acme".
    # Read its formatted copy, and stop before the list of other jobs it adds underneath.
    from_linkedin = "linkedin.com" in _message_headers(payload).get("from", "").lower()
    if from_linkedin and html_parts:
        plain_parts = []
    if plain_parts:
        raw_text = "\n".join(plain_parts)
    elif html_parts:
        parser = _HTMLTextExtractor()
        parser.feed("\n".join(html_parts))
        raw_text = " ".join(parser.parts)
    else:
        raw_text = ""
    text_value = re.sub(r"\s+", " ", html.unescape(raw_text)).strip()
    if from_linkedin:
        text_value = _LINKEDIN_EXTRAS_RE.split(text_value, maxsplit=1)[0].strip()
    return text_value[:MAX_EMAIL_BODY_CHARS]


def _message_headers(payload: dict[str, Any] | None) -> dict[str, str]:
    result: dict[str, str] = {}
    for item in (payload or {}).get("headers", []) or []:
        name = str(item.get("name", "")).strip().lower()
        if name and name not in result:
            result[name] = str(item.get("value", "")).strip()
    return result


def _received_at(message: dict[str, Any], headers: dict[str, str]) -> str | None:
    internal_date = message.get("internalDate")
    if internal_date is not None:
        try:
            return datetime.fromtimestamp(
                int(internal_date) / 1000,
                tz=timezone.utc,
            ).isoformat(timespec="seconds")
        except (TypeError, ValueError, OSError, OverflowError):
            pass
    date_header = headers.get("date")
    if date_header:
        try:
            parsed = datetime.fromisoformat(date_header.replace("Z", "+00:00"))
        except ValueError:
            try:
                parsed = parsedate_to_datetime(date_header)  # e.g. "Mon, 16 Nov 2026 10:00:00 +0530"
            except (TypeError, ValueError, IndexError):
                return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc).isoformat(timespec="seconds")
    return None


def _title_overlap(title: str, corpus: str) -> float:
    # Generic seniority/function words are not discriminative enough to link
    # two roles. Retain meaningful terms such as software, backend, Java, or data.
    stop_words = {
        "the", "and", "for", "with", "from", "your", "you", "our", "this",
        "that", "job", "role", "position", "opening", "career", "careers",
        "engineer", "engineering", "developer", "development", "analyst",
        "specialist", "manager", "architect", "designer", "consultant",
        "tester", "intern", "internship", "senior", "junior", "associate",
        "lead", "staff", "principal", "level", "apply", "application",
        "team", "remote", "hybrid", "onsite", "india", "i", "ii", "iii", "iv",
    }
    tokens = {
        token
        for token in _normalise_text(title).split()
        if len(token) > 2 and token not in stop_words
    }
    if not tokens:
        return 0.0
    corpus_tokens = set(_normalise_text(corpus).split())
    return len(tokens & corpus_tokens) / len(tokens)


def _parse_iso_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except (TypeError, ValueError, OverflowError):
        return None


def _names_another_job(code: str, external_id: str | None, url: str | None) -> bool:
    """True when the tracked job carries an ID written the same way as the email's, but a different one."""
    shape = re.sub(r"\d", lambda _: r"\d", re.escape(code))  # same letters and number of digits
    found = re.findall(rf"(?<![A-Za-z0-9]){shape}(?![0-9])", f"{external_id or ''} {url or ''}", re.IGNORECASE)
    return bool(found) and code.casefold() not in {item.casefold() for item in found}


def _application_match(
    connection: sqlite3.Connection,
    *,
    subject: str,
    sender: str,
    snippet: str,
    body_text: str,
    received_at: str | None = None,
    event_type: str | None = None,
) -> tuple[int | None, float]:
    """Match an email to one of your tracked applications.

    Interviews, assessments, offers and rejections match only applications you have marked as submitted.
    An application CONFIRMATION also matches a job you track but have not marked as applied yet, because
    that email is the proof you applied.

    Company-name presence alone is deliberately insufficient. A role-title
    overlap is mandatory, and messages substantially older than submission are
    rejected to avoid matching historical college-placement mail. A job that has
    since been taken down still matches: interviews and rejections typically
    arrive after a posting closes. A message whose date cannot be determined
    never matches, because its consistency with the submission date cannot be shown.
    """
    corpus = _normalise_text(" ".join((subject, sender, snippet, body_text)))
    if not corpus:
        return None, 0.0

    code = untracked.job_code(subject, body_text)
    job_columns = {column[1] for column in connection.execute("PRAGMA table_info(jobs)")}
    external = "j.external_id" if "external_id" in job_columns else "NULL"
    rows = connection.execute(
        f"""
        SELECT a.id AS application_id, a.status, a.applied_at, a.created_at,
               j.title AS job_title, c.name AS company_name, j.url AS job_url, {external} AS job_external_id
        FROM applications a
        JOIN jobs j ON j.id = a.job_id
        JOIN companies c ON c.id = j.company_id
        WHERE a.status IN ('saved', 'preparing', 'ready_to_apply', 'applied', 'assessment', 'interview', 'offer', 'rejected')
        ORDER BY a.updated_at DESC, a.id DESC
        """
    ).fetchall()

    message_time = _parse_iso_datetime(received_at)
    if message_time is None:
        return None, 0.0
    candidates: list[tuple[int, float, float, str]] = []
    corpus_words = set(corpus.split())

    for row in rows:
        if row["status"] in PRE_APPLIED_STATUSES:
            if event_type != "application_confirmation":
                continue
            created_time = _parse_iso_datetime(row["created_at"])
            if created_time and message_time < created_time - timedelta(days=1):
                continue  # older than the moment you started tracking it
        else:
            if not row["applied_at"]:
                continue
            applied_time = _parse_iso_datetime(row["applied_at"])
            if applied_time and message_time < applied_time - timedelta(days=3):
                continue

        company = _normalise_text(row["company_name"] or "")
        if not company:
            continue
        company_tokens = [token for token in company.split() if len(token) > 2]
        exact_company = f" {company} " in f" {corpus} "
        if exact_company:
            company_score = 0.68
        elif company_tokens and len(company_tokens) > 1:
            covered = sum(token in corpus_words for token in company_tokens) / len(company_tokens)
            if covered < 0.80:
                continue
            company_score = 0.50 * covered
        elif len(company) >= 4 and company in corpus_words:
            company_score = 0.68
        else:
            continue

        title_score = _title_overlap(row["job_title"] or "", corpus)
        if code and untracked.has_code(code, row["job_external_id"], row["job_url"]):
            candidates.append((int(row["application_id"]), 0.97, 1.0, company))  # the ID says exactly which job
            continue
        if code and _names_another_job(code, row["job_external_id"], row["job_url"]):
            continue  # the email is about a different job at this company
        # Require at least half of the distinctive role tokens. Generic company
        # mentions or generic words like "interview" cannot satisfy this rule.
        if title_score < 0.50:
            continue

        score = min(0.99, company_score + (0.32 * title_score))
        candidates.append((int(row["application_id"]), score, title_score, company))

    if not candidates:
        return None, 0.0

    candidates.sort(key=lambda item: (item[1], item[2]), reverse=True)
    best = candidates[0]
    if len(candidates) > 1:
        second = candidates[1]
        # Do not guess when two submitted applications are similarly plausible.
        if abs(best[1] - second[1]) < 0.08:
            return None, 0.0

    if best[1] < 0.78:
        return None, best[1]
    return best[0], best[1]

def _event_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "gmail_message_id": row["gmail_message_id"],
        "gmail_thread_id": row["gmail_thread_id"],
        "account_email": row["account_email"] if "account_email" in row.keys() else None,
        "received_at": row["received_at"],
        "sender": row["sender"],
        "subject": row["subject"],
        "snippet": row["snippet"],
        "event_type": row["event_type"],
        "classification_confidence": row["classification_confidence"],
        "matched_application_id": row["matched_application_id"],
        "match_confidence": row["match_confidence"],
        "proposed_status": row["proposed_status"],
        "review_status": row["review_status"],
        "review_note": row["review_note"],
        "before_status": row["before_status"],
        "after_status": row["after_status"],
        "reviewed_at": row["reviewed_at"],
        "created_at": row["created_at"],
        "matched_job": (
            {
                "application_id": row["matched_application_id"],
                "company": row["company_name"],
                "title": row["job_title"],
                "current_status": row["current_application_status"],
            }
            if row["matched_application_id"] is not None
            else None
        ),
    }


def _email_event_query(where_clause: str = "") -> str:
    return f"""
        SELECT e.*, c.name AS company_name, j.title AS job_title,
               a.status AS current_application_status
        FROM application_email_events e
        LEFT JOIN applications a ON a.id = e.matched_application_id
        LEFT JOIN jobs j ON j.id = a.job_id
        LEFT JOIN companies c ON c.id = j.company_id
        {where_clause}
    """


def _record_message(
    connection: sqlite3.Connection,
    message: dict[str, Any],
) -> str:
    message_id = str(message.get("id", "")).strip()
    if not message_id:
        return "invalid"
    exists = connection.execute(
        "SELECT 1 FROM email_scanned_messages WHERE gmail_message_id = ?",
        (message_id,),
    ).fetchone()
    if exists:
        return "duplicate"

    payload = message.get("payload") or {}
    headers = _message_headers(payload)
    subject = headers.get("subject", "")[:500]
    sender = headers.get("from", "")[:500]
    snippet = str(message.get("snippet", ""))[:MAX_STORED_SNIPPET_CHARS]
    body_text = _extract_body_text(payload)
    received_at = _received_at(message, headers)
    classification = classify_email(
        subject=subject,
        sender=sender,
        snippet=snippet,
        body_text=body_text,
    )

    matched_application_id: int | None = None
    match_confidence = 0.0
    if classification is not None:
        matched_application_id, match_confidence = _application_match(
            connection,
            subject=subject,
            sender=sender,
            snippet=snippet,
            body_text=body_text,
            received_at=received_at,
            event_type=classification["event_type"],
        )

    # The Gmail lifecycle queue is intentionally limited to confirmed JobPilot
    # submissions. Job advertisements, newsletters, unmatched events, and mail
    # for jobs not marked Applied in JobPilot are recorded as scanned but never
    # become application events. Job discovery remains the collectors' job.
    if classification is None or matched_application_id is None:
        connection.execute(
            """
            INSERT OR IGNORE INTO email_scanned_messages (
                gmail_message_id, gmail_thread_id, processed_at, disposition
            ) VALUES (?, ?, ?, 'unclassified')
            """,
            (message_id, str(message.get("threadId", ""))[:255] or None, _utc_now()),
        )
        # A confirmation for a job you are not tracking becomes a suggestion (never an automatic change).
        if classification is not None and classification["event_type"] == "application_confirmation":
            untracked.record_suggestion(
                connection, message_id=message_id, received_at=received_at, sender=sender,
                subject=subject, snippet=snippet, body_text=body_text,
            )
        return "unclassified"

    cursor = connection.execute(
        """
        INSERT INTO application_email_events (
            gmail_message_id, gmail_thread_id, received_at, sender, subject,
            snippet, event_type, classification_confidence,
            matched_application_id, match_confidence, proposed_status,
            review_status, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)
        """,
        (
            message_id,
            str(message.get("threadId", ""))[:255] or None,
            received_at,
            sender,
            subject,
            snippet,
            classification["event_type"],
            classification["confidence"],
            matched_application_id,
            match_confidence,
            classification["proposed_status"],
            _utc_now(),
        ),
    )
    connection.execute(
        """
        INSERT OR IGNORE INTO email_scanned_messages (
            gmail_message_id, gmail_thread_id, processed_at, disposition
        ) VALUES (?, ?, ?, 'event')
        """,
        (message_id, str(message.get("threadId", ""))[:255] or None, _utc_now()),
    )

    # A strong match updates the application right away (unless you turned that off). Everything is kept in the
    # Approved tab with the reason, so it can be checked and undone; anything less certain waits for you.
    needed = AUTO_APPLY_MATCH_TERMINAL if classification["event_type"] in {"offer", "rejection"} else AUTO_APPLY_MATCH
    if (
        matched_application_id is not None
        and match_confidence >= needed
        and float(classification["confidence"]) >= 0.9
        and _auto_update_enabled(connection)
    ):
        try:
            before_status, after_status = _apply_proposed_status(
                connection, int(matched_application_id), str(classification["proposed_status"]), occurred_at=received_at
            )
        except HTTPException:
            return "imported"  # not allowed for this application's stage: leave it for you to review
        connection.execute(
            """
            UPDATE application_email_events
            SET review_status = 'approved', review_note = ?, before_status = ?, after_status = ?, reviewed_at = ?
            WHERE id = ?
            """,
            ("Updated automatically: the company and role in this email clearly match your tracked job.",
             before_status, after_status, _utc_now(), cursor.lastrowid),
        )
        return "auto_applied"
    return "imported"

def _gmail_query(days_back: int) -> str:
    # Gmail search syntax is deliberately kept narrow to avoid importing the
    # entire inbox. Search is read-only and never fetches attachments.
    return (
        f"newer_than:{days_back}d "
        "{application applied applying interview assessment offer rejection recruiter hiring shortlisted \"next round\" screening}"
    )


def _account_status(row: sqlite3.Row) -> dict[str, Any]:
    signed_in = bool(_token_path(row["id"]).is_file() and row["email_address"])
    needs_reconnect = bool(signed_in and row["last_error"] == GMAIL_RECONNECT_MESSAGE)
    return {
        "id": row["id"],
        "email_address": row["email_address"],
        "connected": signed_in and not needs_reconnect,
        "needs_reconnect": needs_reconnect,
        "connected_at": row["connected_at"],
        "last_sync_at": row["last_sync_at"],
        "last_sync_imported": row["last_sync_imported"],
        "last_sync_scanned": row["last_sync_scanned"],
        "last_error": row["last_error"],
    }


@router.get("/status")
def get_email_status(
    connection: sqlite3.Connection = Depends(get_application_db),
) -> dict[str, Any]:
    _ensure_email_schema(connection)
    rows = connection.execute("SELECT * FROM email_sync_state ORDER BY id").fetchall()
    accounts = [_account_status(row) for row in rows if row["email_address"]]
    working = [account for account in accounts if account["connected"]]
    # An account never read yet counts as the oldest, so the app reads it soon.
    synced = [account["last_sync_at"] for account in working]
    last_sync_at = (min(synced) if all(synced) else None) if working else (rows[0]["last_sync_at"] if rows else None)
    return {
        "provider": "gmail",
        "oauth_configured": _credentials_file_configured(),
        "connected": bool(working),
        "needs_reconnect": any(account["needs_reconnect"] for account in accounts),
        "email_address": accounts[0]["email_address"] if accounts else None,
        "connected_at": accounts[0]["connected_at"] if accounts else None,
        "last_sync_at": last_sync_at,
        "last_sync_imported": sum(row["last_sync_imported"] for row in rows),
        "last_sync_scanned": sum(row["last_sync_scanned"] for row in rows),
        "last_error": next((row["last_error"] for row in rows if row["last_error"]), None),
        "accounts": accounts,
        "can_add_account": len(accounts) < MAX_GMAIL_ACCOUNTS,
        "requested_scope": GMAIL_READONLY_SCOPE,
        "stores_full_email_body": False,
    }


@router.get("/oauth/start")
def start_gmail_oauth(
    account_id: int | None = Query(default=None, ge=1),
    connection: sqlite3.Connection = Depends(get_application_db),
) -> RedirectResponse:
    _ensure_email_schema(connection)
    state = secrets.token_urlsafe(32)
    now = datetime.now(timezone.utc)
    created_at = now.isoformat(timespec="seconds")
    expires_at = (now + timedelta(minutes=OAUTH_STATE_TTL_MINUTES)).isoformat(timespec="seconds")
    connection.execute(
        "DELETE FROM email_oauth_states WHERE expires_at < ?",
        (created_at,),
    )
    connection.execute(
        "INSERT INTO email_oauth_states(state, created_at, expires_at) VALUES (?, ?, ?)",
        (state, created_at, expires_at),
    )
    connection.commit()

    flow = _google_flow(state)
    # "select_account" makes Google ask which account, so a second one can be added.
    options = {"access_type": "offline", "include_granted_scopes": "true", "prompt": "select_account consent"}
    if account_id:  # reconnecting: point Google at the same address
        row = connection.execute("SELECT email_address FROM email_sync_state WHERE id = ?", (account_id,)).fetchone()
        if row and row["email_address"]:
            options["login_hint"] = row["email_address"]
    authorization_url, _ = flow.authorization_url(**options)
    # google-auth-oauthlib 1.5.x generates a PKCE verifier when creating the
    # authorization URL. Persist that exact verifier for the callback request;
    # creating a new Flow in the callback must not generate a different one.
    if not flow.code_verifier:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Google OAuth did not create a PKCE verifier. Check the installed OAuth library.",
        )
    connection.execute(
        "UPDATE email_oauth_states SET code_verifier = ? WHERE state = ?",
        (flow.code_verifier, state),
    )
    connection.commit()

    response = RedirectResponse(authorization_url, status_code=302)
    response.set_cookie(
        key="jobpilot_gmail_oauth_state",
        value=state,
        httponly=True,
        secure=_oauth_redirect_uri().startswith("https://"),
        samesite="lax",
        max_age=OAUTH_STATE_TTL_MINUTES * 60,
        path="/api/email/oauth",
    )
    return response


@router.get("/oauth/callback", response_class=HTMLResponse)
def complete_gmail_oauth(
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    jobpilot_gmail_oauth_state: str | None = Cookie(default=None),
    connection: sqlite3.Connection = Depends(get_application_db),
) -> HTMLResponse:
    _ensure_email_schema(connection)
    if error:
        response = HTMLResponse(
            "<h2>JobPilot Gmail connection was not completed</h2>"
            "<p>Authorization was cancelled or denied. You can close this tab.</p>",
            status_code=400,
        )
        response.delete_cookie("jobpilot_gmail_oauth_state", path="/api/email/oauth")
        return response

    if not state or not jobpilot_gmail_oauth_state or not secrets.compare_digest(
        state,
        jobpilot_gmail_oauth_state,
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="The Gmail OAuth state could not be verified. Start the connection again.",
        )

    state_row = connection.execute(
        "SELECT expires_at, code_verifier FROM email_oauth_states WHERE state = ?",
        (state,),
    ).fetchone()
    connection.execute("DELETE FROM email_oauth_states WHERE state = ?", (state,))
    connection.commit()
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    if not state_row or state_row["expires_at"] < now:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="The Gmail OAuth request expired. Start the connection again.",
        )
    code_verifier = str(state_row["code_verifier"] or "").strip()
    if not code_verifier:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="The Gmail OAuth PKCE verifier is missing. Start the Gmail connection again.",
        )
    if not code:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Google did not return an authorization code.",
        )

    flow = _google_flow(state, code_verifier=code_verifier)
    try:
        flow.fetch_token(code=code)
        credentials = flow.credentials
        service = _service_for_credentials(credentials)
        profile = service.users().getProfile(userId="me").execute()
        email_address = str(profile.get("emailAddress", "")).strip()
        if not email_address:
            raise ValueError("Google returned no Gmail address")
        account_id = _account_slot(connection, email_address)
        _save_token(credentials, account_id)
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("Gmail OAuth callback failed: %s", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=(
                "Google authorization could not be completed. Check the OAuth "
                "redirect URI, Gmail API enablement, and client configuration."
            ),
        ) from exc

    connection.execute(
        """
        INSERT INTO email_sync_state (id, email_address, connected_at, last_error)
        VALUES (?, ?, ?, NULL)
        ON CONFLICT(id) DO UPDATE SET
            next_page_token = CASE WHEN lower(COALESCE(email_sync_state.email_address, '')) = lower(excluded.email_address)
                                   THEN email_sync_state.next_page_token END,
            last_sync_at = CASE WHEN lower(COALESCE(email_sync_state.email_address, '')) = lower(excluded.email_address)
                                THEN email_sync_state.last_sync_at END,
            email_address = excluded.email_address,
            connected_at = excluded.connected_at,
            last_error = NULL
        """,
        (account_id, email_address, _utc_now()),
    )
    connection.commit()
    safe_email = html.escape(email_address)
    response = HTMLResponse(
        "<!doctype html><html><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width, initial-scale=1'>"
        "<title>JobPilot Gmail Connected</title></head>"
        "<body style='font-family:system-ui,sans-serif;max-width:640px;"
        "margin:10vh auto;padding:24px;line-height:1.6'>"
        "<h2>Gmail connected successfully</h2>"
        f"<p>JobPilot is connected to <strong>{safe_email}</strong>.</p>"
        "<p>Only read-only Gmail access was requested. Email bodies and attachments "
        "are not stored in the JobPilot database.</p>"
        "<p>You can close this tab and return to JobPilot.</p>"
        "</body></html>"
    )
    response.delete_cookie("jobpilot_gmail_oauth_state", path="/api/email/oauth")
    return response


def _account_slot(connection: sqlite3.Connection, email_address: str) -> int:
    """The same address keeps its place; a new one takes a free place or the next number."""
    rows = connection.execute("SELECT id, email_address FROM email_sync_state ORDER BY id").fetchall()
    for row in rows:
        if (row["email_address"] or "").casefold() == email_address.casefold():
            return int(row["id"])
    free = next((int(row["id"]) for row in rows if not row["email_address"]), None)
    if free:
        return free
    if len(rows) >= MAX_GMAIL_ACCOUNTS:
        raise HTTPException(status_code=409, detail=f"JobPilot can read up to {MAX_GMAIL_ACCOUNTS} Gmail accounts. Disconnect one first.")
    return max((int(row["id"]) for row in rows), default=0) + 1


def _service_for_credentials(credentials: Any) -> Any:
    try:
        from googleapiclient.discovery import build
    except ImportError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Install google-api-python-client to use Gmail integration.",
        ) from exc
    return build("gmail", "v1", credentials=credentials, cache_discovery=False)


def _auto_update_enabled(connection: sqlite3.Connection) -> bool:
    row = connection.execute("SELECT value FROM email_settings WHERE key = 'auto_update'").fetchone()
    return row is None or str(row["value"]) != "0"  # on unless you turned it off


class EmailSettings(BaseModel):
    auto_update: bool


@router.get("/settings")
def get_email_settings(connection: sqlite3.Connection = Depends(get_application_db)) -> dict[str, Any]:
    _ensure_email_schema(connection)
    return {"auto_update": _auto_update_enabled(connection)}


@router.put("/settings")
def put_email_settings(request: EmailSettings, connection: sqlite3.Connection = Depends(get_application_db)) -> dict[str, Any]:
    """Turn automatic updates on or off. Off: every matched email waits in Pending for you to approve."""
    _ensure_email_schema(connection)
    connection.execute(
        "INSERT INTO email_settings (key, value) VALUES ('auto_update', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        ("1" if request.auto_update else "0",),
    )
    connection.commit()
    return {"auto_update": request.auto_update}


MAX_LISTED_PER_SYNC = 5000


def _sync_account(connection: sqlite3.Connection, account_id: int, request: GmailSyncRequest) -> dict[str, Any]:
    """Read one mailbox. Raises when it cannot be read, after noting why against that account."""
    try:
        service = _gmail_service(account_id)
    except HTTPException as exc:
        if exc.detail == GMAIL_RECONNECT_MESSAGE:
            connection.execute("UPDATE email_sync_state SET last_error = ? WHERE id = ?", (GMAIL_RECONNECT_MESSAGE, account_id))
            connection.commit()
        raise
    scanned = 0
    imported = 0
    duplicates = 0
    unclassified = 0
    errors = 0
    query = _gmail_query(request.days_back)

    sync_state = connection.execute(
        "SELECT next_page_token, sync_query_days_back FROM email_sync_state WHERE id = ?", (account_id,)
    ).fetchone()
    owner = connection.execute("SELECT email_address FROM email_sync_state WHERE id = ?", (account_id,)).fetchone()
    account_email = owner["email_address"] if owner else None
    stored_token: str | None = None
    if (
        sync_state
        and sync_state["sync_query_days_back"] == request.days_back
        and sync_state["next_page_token"]
    ):
        stored_token = str(sync_state["next_page_token"])
    page_token: str | None = None
    fetched = 0
    auto_applied = 0

    def scan_pages(start_token: str | None, *, stop_when_all_known: bool) -> tuple[str | None, bool]:
        """Scan Gmail result pages from start_token. Returns (token for the next older page, stopped_early).

        With stop_when_all_known the scan ends at the first page whose messages were all scanned
        before: that is where the new mail ends and the old backlog begins.
        """
        nonlocal scanned, fetched, imported, duplicates, unclassified, errors, auto_applied
        token = start_token
        # The budget limits how many NEW messages are downloaded, not how many ids are listed, so
        # messages already scanned never use it up (and a hard cap keeps one sync bounded).
        while fetched < request.max_messages and scanned < MAX_LISTED_PER_SYNC:
            page_size = min(100, request.max_messages - fetched)
            list_args: dict[str, Any] = {"userId": "me", "q": query, "maxResults": page_size}
            if token:
                list_args["pageToken"] = token

            try:
                listing = service.users().messages().list(**list_args).execute()
            except Exception:
                # Gmail page tokens can expire or become invalid as the mailbox changes.
                # Retry once from the newest page; dedupe is ID-based.
                if not token:
                    raise
                logger.info("Stored Gmail page token failed; restarting from the newest result page")
                token = None
                connection.execute("UPDATE email_sync_state SET next_page_token = NULL WHERE id = ?", (account_id,))
                connection.commit()
                list_args.pop("pageToken", None)
                listing = service.users().messages().list(**list_args).execute()

            messages = listing.get("messages", []) or []
            if not messages:
                return listing.get("nextPageToken"), False

            new_on_page = 0
            for item in messages:
                if fetched >= request.max_messages:
                    break
                scanned += 1
                message_id = str(item.get("id", "")).strip()
                if not message_id:
                    errors += 1
                    continue
                exists = connection.execute(
                    "SELECT 1 FROM email_scanned_messages WHERE gmail_message_id = ?",
                    (message_id,),
                ).fetchone()
                if exists:
                    duplicates += 1
                    continue
                new_on_page += 1
                fetched += 1
                try:
                    message = service.users().messages().get(userId="me", id=message_id, format="full").execute(num_retries=4)
                    outcome = _record_message(connection, message)
                    for table in ("application_email_events", "email_application_suggestions"):
                        connection.execute(
                            f"UPDATE {table} SET account_email = ? WHERE gmail_message_id = ? AND account_email IS NULL",
                            (account_email, message_id),
                        )
                    # Save each email at once: the database must not stay locked while the next one downloads.
                    connection.commit()
                    if outcome in ("imported", "auto_applied"):
                        imported += 1
                        if outcome == "auto_applied":
                            auto_applied += 1
                    elif outcome == "duplicate":
                        duplicates += 1
                    elif outcome == "unclassified":
                        unclassified += 1
                    else:
                        errors += 1
                except Exception as exc:
                    connection.rollback()
                    errors += 1
                    logger.warning(
                        "Skipping Gmail message after retrieval/parse error (%s)",
                        type(exc).__name__,
                    )
            connection.commit()
            token = listing.get("nextPageToken")
            if stop_when_all_known and new_on_page == 0:
                return token, True
            if not token:
                return None, False
        return token, False

    try:
        # 1) Newest first, so mail that arrived since the last sync is never skipped. (Before this,
        #    a sync resumed from the stored "older messages" position and never looked at new mail.)
        newest_next, caught_up = scan_pages(None, stop_when_all_known=True)
        if caught_up and stored_token:
            # 2) Then keep working through the older backlog where the last sync stopped.
            page_token = stored_token
            if fetched < request.max_messages:
                page_token, _ = scan_pages(stored_token, stop_when_all_known=False)
        elif caught_up:
            page_token = None  # nothing older has been left behind
        else:
            page_token = newest_next  # the budget ran out inside new mail: continue older from here
    except HTTPException:
        raise
    except Exception as exc:
        connection.rollback()
        logger.warning("Gmail sync failed: %s", type(exc).__name__)
        connection.execute(
            """
            INSERT INTO email_sync_state (id, last_error)
            VALUES (?, ?)
            ON CONFLICT(id) DO UPDATE SET last_error = excluded.last_error
            """,
            (account_id, f"Gmail sync failed ({type(exc).__name__})."),
        )
        connection.commit()
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Gmail sync failed. Check the connection and try again.",
        ) from exc

    connection.execute(
        """
        INSERT INTO email_sync_state (
            id, last_sync_at, last_sync_imported, last_sync_scanned,
            last_error, next_page_token, sync_query_days_back
        ) VALUES (?, ?, ?, ?, NULL, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            last_sync_at = excluded.last_sync_at,
            last_sync_imported = excluded.last_sync_imported,
            last_sync_scanned = excluded.last_sync_scanned,
            last_error = NULL,
            next_page_token = excluded.next_page_token,
            sync_query_days_back = excluded.sync_query_days_back
        """,
        (account_id, _utc_now(), imported, scanned, page_token, request.days_back),
    )
    connection.commit()
    return {
        "scanned": scanned, "imported": imported, "duplicates": duplicates, "unclassified": unclassified,
        "errors": errors, "auto_applied": auto_applied, "more_pages": bool(page_token),
    }


@router.post("/sync")
def sync_gmail(
    request: GmailSyncRequest,
    connection: sqlite3.Connection = Depends(get_application_db),
) -> dict[str, Any]:
    if not _SYNC_RUNNING.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="Gmail is already being read. Wait for it to finish, then press Sync again.")
    try:
        return _sync_all_accounts(connection, request)
    finally:
        _SYNC_RUNNING.release()


def _sync_all_accounts(connection: sqlite3.Connection, request: GmailSyncRequest) -> dict[str, Any]:
    _ensure_email_schema(connection)
    rows = connection.execute("SELECT id, email_address FROM email_sync_state WHERE email_address IS NOT NULL ORDER BY id").fetchall()
    accounts = [(int(row["id"]), row["email_address"]) for row in rows] or [(1, None)]
    results: list[dict[str, Any]] = []
    failures: list[tuple[str | None, HTTPException]] = []
    for account_id, email_address in accounts:
        try:
            results.append(_sync_account(connection, account_id, request))
        except HTTPException as exc:  # one broken mailbox must not stop the others
            failures.append((email_address, exc))
    if not results:
        raise failures[0][1]

    totals = {key: sum(result[key] for result in results)
              for key in ("scanned", "imported", "duplicates", "unclassified", "errors", "auto_applied")}

    # Applications made outside JobPilot: add the clear ones (unless you turned automatic updates off).
    auto_tracked = untracked.auto_track(connection) if _auto_update_enabled(connection) else 0
    if auto_tracked:
        # Interview or rejection emails for these jobs were read before the job was tracked, and matched
        # nothing. Read them once more; the next batch adds nothing new, so this cannot loop.
        connection.execute("DELETE FROM email_scanned_messages WHERE disposition = 'unclassified'")
        connection.execute("UPDATE email_sync_state SET next_page_token = NULL")
    connection.commit()
    return {
        "status": "completed",
        "query_days_back": request.days_back,
        **totals,
        "review_required": totals["imported"] - totals["auto_applied"],
        "auto_tracked": auto_tracked,
        "more_pages_pending": any(result["more_pages"] for result in results) or bool(auto_tracked),
        "account_errors": [{"email_address": email_address, "detail": str(exc.detail)} for email_address, exc in failures],
        "full_email_bodies_stored": False,
        "note": (
            "Clear matches update your applications automatically (see the Approved tab); the rest wait for you to approve or ignore. "
            "If more pages remain, run Sync again to continue scanning older messages."
        ),
    }


@router.get("/events")
def list_email_events(
    review_status: str = Query(default="pending", pattern="^(pending|approved|ignored|all)$"),
    event_type: str | None = Query(default=None, max_length=50),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    connection: sqlite3.Connection = Depends(get_application_db),
) -> dict[str, Any]:
    _ensure_email_schema(connection)
    clauses: list[str] = []
    params: list[Any] = []
    if review_status != "all":
        clauses.append("e.review_status = ?")
        params.append(review_status)
    allowed_types = set(PROPOSED_STATUS_BY_EVENT)
    if event_type is not None:
        if event_type not in allowed_types:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"event_type must be one of: {', '.join(sorted(allowed_types))}.",
            )
        clauses.append("e.event_type = ?")
        params.append(event_type)
    where_clause = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    total = connection.execute(
        f"SELECT COUNT(*) AS total FROM application_email_events e {where_clause}",
        params,
    ).fetchone()["total"]
    rows = connection.execute(
        _email_event_query(where_clause)
        + " ORDER BY COALESCE(e.received_at, e.created_at) DESC, e.id DESC LIMIT ? OFFSET ?",
        [*params, limit, offset],
    ).fetchall()
    return {
        "items": [_event_dict(row) for row in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


def _apply_proposed_status(
    connection: sqlite3.Connection,
    application_id: int,
    proposed_status: str,
    occurred_at: str | None = None,
) -> tuple[str, str]:
    application = connection.execute(
        "SELECT status, applied_at FROM applications WHERE id = ?",
        (application_id,),
    ).fetchone()
    if application is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="The selected tracked application was not found.",
        )

    current = str(application["status"])
    confirmation_of_untracked_apply = current in PRE_APPLIED_STATUSES and proposed_status == "applied"
    already_applied = current in {"applied", "assessment", "interview", "offer", "rejected"} and bool(application["applied_at"])
    if not (confirmation_of_untracked_apply or already_applied):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Only an application confirmation email can mark a tracked job as Applied. Other emails "
                "(interview, assessment, offer, rejection) can update only applications you have already applied to."
            ),
        )
    next_status = current
    if current not in TERMINAL_APPLICATION_STATUSES:
        if APPLICATION_STATUS_ORDER.get(proposed_status, -1) > APPLICATION_STATUS_ORDER.get(current, -1):
            next_status = proposed_status

    if next_status != current:
        applied_at = application["applied_at"]
        if next_status in {
            "applied", "assessment", "interview", "offer", "rejected", "withdrawn"
        } and not applied_at:
            applied_at = occurred_at or _utc_now()  # the time of the confirmation email, when we have it
        connection.execute(
            "UPDATE applications SET status = ?, applied_at = ?, updated_at = ? WHERE id = ?",
            (next_status, applied_at, _utc_now(), application_id),
        )
        suggestion = SUGGESTED_FOLLOW_UPS.get(next_status)
        if suggestion:
            action, days = suggestion
            connection.execute(
                """
                UPDATE applications
                SET next_action = COALESCE(NULLIF(TRIM(next_action), ''), ?),
                    follow_up_date = COALESCE(NULLIF(TRIM(follow_up_date), ''), ?)
                WHERE id = ?
                """,
                (action, (date.today() + timedelta(days=days)).isoformat(), application_id),
            )
    return current, next_status


@router.post("/events/{event_id}/review")
def review_email_event(
    request: EmailEventReviewRequest,
    event_id: int = ApiPath(ge=1),
    connection: sqlite3.Connection = Depends(get_application_db),
) -> dict[str, Any]:
    _ensure_email_schema(connection)
    event = connection.execute(
        "SELECT * FROM application_email_events WHERE id = ?",
        (event_id,),
    ).fetchone()
    if event is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Email event was not found.",
        )
    if event["review_status"] != "pending":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This email event has already been reviewed.",
        )

    now = _utc_now()
    if request.decision == "ignore":
        connection.execute(
            """
            UPDATE application_email_events
            SET review_status = 'ignored', review_note = ?, reviewed_at = ?
            WHERE id = ?
            """,
            (request.note, now, event_id),
        )
        connection.commit()
        return {"id": event_id, "review_status": "ignored", "application_status_changed": False}

    application_id = request.application_id or event["matched_application_id"]
    if application_id is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Select the tracked application before approving this event.",
        )

    before_status, after_status = _apply_proposed_status(
        connection,
        int(application_id),
        str(event["proposed_status"]),
        occurred_at=event["received_at"],
    )
    connection.execute(
        """
        UPDATE application_email_events
        SET review_status = 'approved',
            matched_application_id = ?,
            match_confidence = CASE WHEN ? THEN 1.0 ELSE match_confidence END,
            review_note = ?, before_status = ?, after_status = ?, reviewed_at = ?
        WHERE id = ?
        """,
        (
            int(application_id),
            1 if request.application_id is not None else 0,
            request.note,
            before_status,
            after_status,
            now,
            event_id,
        ),
    )
    connection.commit()
    return {
        "id": event_id,
        "review_status": "approved",
        "application_id": int(application_id),
        "event_type": event["event_type"],
        "proposed_status": event["proposed_status"],
        "before_status": before_status,
        "after_status": after_status,
        "application_status_changed": before_status != after_status,
        "reviewed_at": now,
    }


@router.post("/disconnect")
def disconnect_gmail(
    account_id: int | None = Query(default=None, ge=1),
    connection: sqlite3.Connection = Depends(get_application_db),
) -> dict[str, Any]:
    """Forget one account's sign-in, or every account's when none is named."""
    _ensure_email_schema(connection)
    known = [int(row["id"]) for row in connection.execute("SELECT id FROM email_sync_state")]
    for target in [account_id] if account_id else sorted({1, *known}):
        token_path = _token_path(target)
        try:
            if token_path.exists():
                token_path.unlink()
        except OSError as exc:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Could not remove the local Gmail token. Close processes using the file and retry.",
            ) from exc
        if target == 1:  # the first place is kept, empty, so its sync history stays
            connection.execute(
                "UPDATE email_sync_state SET email_address = NULL, connected_at = NULL, last_error = NULL WHERE id = 1"
            )
        else:
            connection.execute("DELETE FROM email_sync_state WHERE id = ?", (target,))
    connection.commit()
    return {
        "connected": False,
        "message": "Gmail disconnected. Previously imported event metadata was kept in JobPilot.",
    }
