from __future__ import annotations

import hashlib
import copy
import hmac
import json
import logging
import os
import re
import sqlite3
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from app.applications.tracker import router as applications_router
from app.email.gmail_integration import router as email_router
from app.email.untracked import router as untracked_email_router
from pydantic import BaseModel, Field
from sqlalchemy import case, create_engine, func, or_, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.db.database import resolve_database_path
from app.ai.fit_analysis import (
    FIT_SCHEMA,
    PROMPT_VERSION as FIT_PROMPT_VERSION,
    SYSTEM_PROMPT as FIT_SYSTEM_PROMPT,
    build_prompt as build_fit_prompt,
    make_validator as make_fit_validator,
    merge_fit,
)
from app.ai.providers import get_provider
from app.api.job_filters import (  # noqa: F401 - also imported from here by scripts
    CITY_DISPLAY_NAMES,
    TARGET_COMPENSATION_FLOOR_LPA,
    _candidate_experience_years,
    _compensation_signal,
    _extract_required_experience_years,
    _extract_salary_lpa,
    _find_matching_location,
    _is_early_career_suitable,
    _is_remote_only,
    _is_target_software_role,
    _location_contains_country,
    _location_display_name,
    _location_entries,
    _matches_requested_city,
    _maximum_early_career_years,
    _normalize_city,
    _serialize_match,
)
from app.api.deps import get_db
from app.api.routes.crm import router as crm_router
from app.api.routes.documents import router as documents_router
from app.api.security import READ_ONLY_METHODS, host_allowed, origin_allowed
from app.ai.runner import run_structured
from app.services.sync_summary import build_change_summary
from app.services.job_status import CLOSED as JOB_CLOSED, OPEN as JOB_OPEN, UNKNOWN as JOB_UNKNOWN, classify_google_page, classify_job_page, decide as decide_job_status, list_only as job_list_only
from app.db.job_repository import JobRepository
from app.services import job_review, sync_runner
from app.services.company_pay import company_pay_lookup, pay_sort_value
from app.services.job_import import ImportError_, fetch_job
from app.services.job_compare import build_comparison
from app.resume.tailoring_report import FabricationError, build_tailoring_report, fabrication_check
from app.services.opportunities import ACTIONS as OPPORTUNITY_ACTIONS, score_opportunity, skill_gap_report
from app.services.source_health import (
    build_health_report,
    load_health_rows,
    load_registry_companies,
)
from app.services.target_role_policy import is_india_or_remote_eligible
from app.db.models import Company, Job, JobReview, ResumeVersion
from app.profile.candidate_profile import CANDIDATE_PROFILE
from app.ai.jd_insights import analyze_job_description_with_ollama
from app.config import OLLAMA_MODEL, USER_DATA_DIR
from app.ai.ollama_client import OllamaError, OllamaModelNotFoundError, OllamaUnavailableError
from app.services.jd_analyzer import analyze_job_description as analyze_job_description_rules
from app.resume.evidence_selector import ResumeEvidenceSelector, confirmed_skill_names, skill_key
from app.resume.evidence_store import (
    DEFAULT_STORE_PATH,
    MasterResumeEvidenceStore,
)
from app.resume.resume_builder import build_tailored_resume
from app.services.job_match_cache import (
    ensure_match_cache_table,
    load_cached_matches,
    profile_fingerprint,
    save_cached_match,
)
from app.services.job_matcher import JobMatcher
from app.services import apply_check


logger = logging.getLogger(__name__)

from app.resume.resume_pdf_builder import build_tailored_resume_pdf
from app.resume.resume_evaluator import evaluate_generated_resume


PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATABASE_PATH = resolve_database_path()

EVIDENCE_STORE_PATH = DEFAULT_STORE_PATH
GENERATED_RESUMES_DIR = USER_DATA_DIR / "generated_resumes"

engine = create_engine(
    f"sqlite:///{DATABASE_PATH.as_posix()}",
    connect_args={"check_same_thread": False},
)
SessionLocal = sessionmaker(
    bind=engine,
    autoflush=False,
    autocommit=False,
    expire_on_commit=False,
)


# Role-family, seniority, PhD and experience rules live in
# app/services/target_role_policy.py (single source of truth).


def _unique_strings(values: Any) -> tuple[str, ...]:
    if not isinstance(values, (list, tuple)):
        return ()
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        if not isinstance(value, str):
            continue
        cleaned = value.strip()
        key = cleaned.casefold()
        if cleaned and key not in seen:
            seen.add(key)
            result.append(cleaned)
    return tuple(result)


def _confirmed_skills() -> set[str] | None:
    """Skills backed by a statement you confirmed on the Resume screen. None when there is no resume evidence."""
    try:
        records = MasterResumeEvidenceStore(EVIDENCE_STORE_PATH).load().get("evidence", [])
    except (OSError, ValueError):
        return None
    return confirmed_skill_names(records) if records else None


def _with_confirmation(match_data: dict[str, Any], confirmed: set[str] | None) -> dict[str, Any]:
    """Name the skills counted from your profile that no confirmed statement backs, so screens can say so."""
    counted = [*match_data.get("matched_required_skills", []), *match_data.get("matched_preferred_skills", [])]
    unconfirmed = [] if confirmed is None else [skill for skill in counted if skill_key(skill) not in confirmed]
    return {**match_data, "unconfirmed_skills": unconfirmed}


def _candidate_profile() -> Any:
    """Use parsed facts from the reusable local profile when available.

    The code-based profile remains the fallback for older databases or when
    the user has not imported a master resume yet.
    """
    base_profile = replace(
        CANDIDATE_PROFILE,
        years_of_experience=_candidate_experience_years(),
    )

    if not DATABASE_PATH.is_file():
        return base_profile

    connection: sqlite3.Connection | None = None
    try:
        # sqlite3.Connection's context manager commits or rolls back; it does
        # not close the connection. Close explicitly so Windows can release
        # temporary SQLite files immediately after profile matching tests.
        connection = sqlite3.connect(str(DATABASE_PATH), timeout=1)
        row = connection.execute(
            "SELECT resume_facts_json FROM candidate_profile_vault WHERE id = 1"
        ).fetchone()
    except (sqlite3.Error, OSError):
        return base_profile
    finally:
        if connection is not None:
            connection.close()

    if not row or not row[0]:
        return base_profile

    try:
        facts = json.loads(row[0])
    except (TypeError, json.JSONDecodeError):
        return base_profile
    if not isinstance(facts, dict):
        return base_profile

    skills = _unique_strings(facts.get("skills")) or base_profile.technical_skills
    programming_languages = (
        _unique_strings(facts.get("programming_languages"))
        or base_profile.programming_languages
    )
    frameworks = _unique_strings(facts.get("frameworks")) or base_profile.frameworks
    tools = _unique_strings(facts.get("tools")) or base_profile.tools
    concepts = _unique_strings(facts.get("concepts")) or base_profile.concepts

    education_items: list[str] = []
    for item in facts.get("education", []) if isinstance(facts.get("education"), list) else []:
        if not isinstance(item, dict):
            continue
        text = " — ".join(
            value.strip()
            for value in (item.get("degree"), item.get("field_of_study"), item.get("institution"))
            if isinstance(value, str) and value.strip()
        )
        if not text and isinstance(item.get("raw_text"), str):
            text = item["raw_text"].strip()
        if text:
            education_items.append(text)

    certifications = _unique_strings([
        item.get("name", "")
        for item in facts.get("certifications", [])
        if isinstance(item, dict)
    ]) if isinstance(facts.get("certifications"), list) else ()

    project_skills: list[str] = []
    if isinstance(facts.get("projects"), list):
        for project in facts["projects"]:
            if isinstance(project, dict):
                project_skills.extend(
                    value for value in project.get("technologies", [])
                    if isinstance(value, str)
                )
    project_skills = list(_unique_strings(project_skills))

    experience = facts.get("experience", [])
    has_internship = any(
        isinstance(item, dict)
        and "intern" in str(item.get("role") or "").casefold()
        for item in experience
    ) if isinstance(experience, list) else False

    frontend_base = set(value.casefold() for value in base_profile.frontend_skills)
    frontend_skills = tuple(skill for skill in skills if skill.casefold() in frontend_base)
    if not frontend_skills:
        frontend_skills = base_profile.frontend_skills

    return replace(
        base_profile,
        education=_unique_strings(education_items) or base_profile.education,
        technical_skills=skills,
        programming_languages=programming_languages,
        frontend_skills=frontend_skills,
        frameworks=frameworks,
        tools=tools,
        concepts=concepts,
        project_skills=tuple(project_skills) or base_profile.project_skills,
        certifications=certifications or base_profile.certifications,
        internship_experience=has_internship or base_profile.internship_experience,
    )


app = FastAPI(
    title="JobPilot API",
    description=(
        "Local API for job discovery, candidate-job matching, "
        "resume evidence, and tailored resume generation."
    ),
    version="0.5.3",
)

app.include_router(applications_router)
app.include_router(email_router)
app.include_router(untracked_email_router)

# Optional API token. When JOBPILOT_API_TOKEN is set, every /api request must send it as
# "Authorization: Bearer <token>" (or "X-JobPilot-Token"). Unset = local single-user mode,
# unchanged. The health check and the Gmail OAuth redirect (a browser redirect from Google that
# cannot carry a header) stay open. This middleware is registered BEFORE CORS so that CORS wraps
# it and a rejected browser request still gets its CORS headers (a clear 401, not a CORS error).
API_TOKEN_ENV = "JOBPILOT_API_TOKEN"
_AUTH_EXEMPT_PREFIXES = ("/api/health", "/api/email/oauth/callback")


@app.middleware("http")
async def require_api_token(request: Request, call_next):
    token = os.getenv(API_TOKEN_ENV, "").strip()
    path = request.url.path
    if not token or request.method == "OPTIONS" or not path.startswith("/api/") or path.startswith(_AUTH_EXEMPT_PREFIXES):
        return await call_next(request)
    supplied = request.headers.get("authorization", "")
    candidate = supplied[7:].strip() if supplied.lower().startswith("bearer ") else request.headers.get("x-jobpilot-token", "").strip()
    if candidate and hmac.compare_digest(candidate.encode("utf-8"), token.encode("utf-8")):
        return await call_next(request)
    return JSONResponse(
        status_code=401,
        content={"detail": "A valid API token is required (Authorization: Bearer <token>)."},
        headers={"WWW-Authenticate": "Bearer"},
    )


@app.middleware("http")
async def refuse_other_web_pages(request: Request, call_next):
    """See app/api/security.py: unknown host names, and changes sent by another site's page, are refused."""
    host = request.headers.get("host", "")
    if not host_allowed(host):
        return JSONResponse(status_code=400, content={"detail": "This address is not allowed. See JOBPILOT_ALLOWED_HOSTS."})
    if request.method not in READ_ONLY_METHODS and not origin_allowed(request.headers.get("origin"), host, _cors_origins()):
        return JSONResponse(status_code=403, content={"detail": "Another website tried to change JobPilot data, so the request was refused."})
    return await call_next(request)


@app.middleware("http")
async def explain_unexpected_errors(request: Request, call_next):
    """Turn an unexpected server error into a readable JSON 500.

    Without this the browser only saw "Unable to reach the API" for a bug on the server (the error page
    carries no CORS headers). Registered before CORS, so CORS wraps it and the message reaches the screen.
    """
    try:
        return await call_next(request)
    except Exception as exc:  # noqa: BLE001 - last line of defence; the full traceback is logged
        logger.exception("Unhandled error in %s %s", request.method, request.url.path)
        return JSONResponse(
            status_code=500,
            content={"detail": f"The server hit an unexpected error ({type(exc).__name__}: {str(exc)[:160]}). The terminal running the API has the full details."},
        )


def _cors_origins() -> list[str]:
    configured = os.getenv("JOBPILOT_CORS_ORIGINS", "")
    origins = [item.strip().rstrip("/") for item in configured.split(",") if item.strip()]
    return origins or ["http://localhost:5173", "http://127.0.0.1:5173"]


# Text answers and the page's script and styles shrink to about a quarter, which is most of the first-load time.
app.add_middleware(GZipMiddleware, minimum_size=500)
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins(),
    allow_credentials=False,
    allow_methods=["GET", "POST", "PATCH", "DELETE"],
    allow_headers=["Content-Type", "Authorization", "X-JobPilot-Token"],
)


class EvidenceSelectionRequest(BaseModel):
    job_title: str = Field(min_length=1, max_length=255)
    job_description: str = Field(min_length=20, max_length=80000)
    required_skills: list[str] = Field(default_factory=list, max_length=100)
    preferred_skills: list[str] = Field(default_factory=list, max_length=100)
    max_projects: int = Field(default=3, ge=0, le=10)
    job_id: int | None = Field(default=None, description="Stored job this resume is generated for (links the version to it).")
    confirmed_skills: list[str] = Field(
        default_factory=list, max_length=50,
        description="Job skills the user explicitly confirms they have, although no verified evidence exists. Added to THIS resume only.")
    include_review_evidence_ids: list[str] = Field(
        default_factory=list, max_length=50,
        description="Evidence awaiting review that the user confirms is true; included in THIS resume only.")


# ---------------------------------------------------------------------
# Location and role filtering
# ---------------------------------------------------------------------


# ---------------------------------------------------------------------
# Match serialization and background cache warm-up
# ---------------------------------------------------------------------


# ---------------------------------------------------------------------
# Resume evidence helpers
# ---------------------------------------------------------------------

def _relative_display_path(path: Path) -> str:
    resolved = path.resolve()
    try:
        return str(resolved.relative_to(PROJECT_ROOT.resolve()))
    except ValueError:
        return resolved.name


def _load_evidence_store() -> dict[str, Any]:
    try:
        return MasterResumeEvidenceStore(EVIDENCE_STORE_PATH).load()
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=409,
            detail=(
                "Master resume evidence store has not been created. "
                "Run: python -m scripts.build_master_resume_store"
            ),
        ) from exc
    except (OSError, ValueError) as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Could not read the master resume evidence store: {exc}",
        ) from exc


def _enrich_selection(selection: dict[str, Any]) -> dict[str, Any]:
    """Add preferred-skill coverage next to the selector's required-skill coverage."""
    preferred = list((selection.get("signals") or {}).get("preferred_skills") or [])
    selected_keys = {str(k).casefold() for item in selection.get("selected_evidence", []) for k in item.get("matched_preferred_skills") or []}
    review_keys = {str(k).casefold() for item in selection.get("review_queue", []) for k in item.get("matched_preferred_skills") or []}
    coverage = selection.setdefault("coverage", {})
    coverage["preferred_skills"] = len(preferred)
    coverage["preferred_verified_covered"] = [x for x in preferred if x.casefold() in selected_keys]
    coverage["preferred_awaiting_evidence_review"] = [x for x in preferred if x.casefold() not in selected_keys and x.casefold() in review_keys]
    coverage["preferred_not_found_in_evidence"] = [x for x in preferred if x.casefold() not in selected_keys and x.casefold() not in review_keys]
    return selection


def _apply_resume_choices(
    selection: dict[str, Any],
    store: dict[str, Any],
    request: "EvidenceSelectionRequest",
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Apply the explicit per-resume choices made by the user. Works on copies; the master is never changed.

    - confirmed_skills: skills the job lists that the user says they really have. They become
      user-confirmed skill entries on THIS resume only and are labelled as added by the user.
    - include_review_evidence_ids: unverified evidence the user confirms is true.
    """
    job_skills = {skill.casefold(): skill for skill in list(request.required_skills) + list(request.preferred_skills)}
    unknown = [skill for skill in request.confirmed_skills if skill.casefold() not in job_skills]
    if unknown:
        raise HTTPException(status_code=422, detail="You can only confirm skills the job lists: " + ", ".join(unknown))
    if not request.confirmed_skills and not request.include_review_evidence_ids:
        return selection, store

    selection = copy.deepcopy(selection)
    store = copy.deepcopy(store)
    coverage = selection.setdefault("coverage", {})
    required_keys = {skill.casefold() for skill in request.required_skills}
    covered_keys = {x.casefold() for x in coverage.get("verified_covered", [])} | {x.casefold() for x in coverage.get("preferred_verified_covered", [])}

    def mark_covered(skill: str) -> None:
        required = skill.casefold() in required_keys
        key = "verified_covered" if required else "preferred_verified_covered"
        if skill.casefold() not in {x.casefold() for x in coverage.get(key, [])}:
            coverage.setdefault(key, []).append(skill)
        pending = ("awaiting_evidence_review", "not_found_in_evidence") if required else ("preferred_awaiting_evidence_review", "preferred_not_found_in_evidence")
        for list_name in pending:
            coverage[list_name] = [x for x in coverage.get(list_name, []) if x.casefold() != skill.casefold()]

    for skill in request.confirmed_skills:
        original = job_skills[skill.casefold()]
        if original.casefold() in covered_keys:
            continue  # already backed by verified evidence
        # The id must be unique per skill: stripping symbols alone turned both "C++" and "C#" into "c", the second
        # record replaced the first, and generation failed with "selection report is stale". A short hash of the
        # exact name keeps every skill apart.
        evidence_id = ("user-confirmed-skill-" + re.sub(r"[^a-z0-9]+", "-", original.casefold()).strip("-") + "-"
                       + hashlib.sha1(original.casefold().encode("utf-8")).hexdigest()[:8])
        record = {
            "evidence_id": evidence_id, "category": "skill", "title": original,
            "statement": f"Listed skill {original}",
            "source": {"file": "your confirmation for this resume", "section": "skills", "text": original},
            "metadata": {}, "review": {"status": "verified", "user_verified": True},
        }
        store.setdefault("evidence", []).append(record)
        required = original.casefold() in required_keys
        selection.setdefault("selected_evidence", []).append({
            **record, "score": 5, "reason": ["You confirmed you have this skill (added to this resume only)"],
            "matched_required_skills": [original] if required else [],
            "matched_preferred_skills": [] if required else [original],
            "user_verified": True, "eligible_for_resume": True, "user_confirmed": True,
        })
        mark_covered(original)

    queue = {item.get("evidence_id"): item for item in selection.get("review_queue", [])}
    store_records = {item.get("evidence_id"): item for item in store.get("evidence", [])}
    for evidence_id in request.include_review_evidence_ids:
        item, record = queue.get(evidence_id), store_records.get(evidence_id)
        if item is None or record is None:
            raise HTTPException(status_code=422, detail=f"Evidence {evidence_id} is not awaiting review for this job.")
        record["review"] = {**(record.get("review") or {}), "status": "verified", "user_verified": True}
        selection["selected_evidence"].append({**item, "user_verified": True, "eligible_for_resume": True, "user_confirmed": True})
        selection["review_queue"] = [x for x in selection["review_queue"] if x.get("evidence_id") != evidence_id]
        for skill in list(item.get("matched_required_skills") or []) + list(item.get("matched_preferred_skills") or []):
            mark_covered(skill)

    selection["counts"] = {**selection.get("counts", {}), "verified_selected": len(selection["selected_evidence"]),
                           "unverified_relevant_for_review": len(selection.get("review_queue", []))}
    return selection, store


def _select_evidence(
    request: EvidenceSelectionRequest,
) -> dict[str, Any]:
    try:
        selector = ResumeEvidenceSelector(EVIDENCE_STORE_PATH)
        return _enrich_selection(selector.select_for_job(
            job_title=request.job_title,
            job_description=request.job_description,
            required_skills=request.required_skills,
            preferred_skills=request.preferred_skills,
            max_projects=request.max_projects,
        ))
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=409,
            detail=(
                "Master resume evidence store is missing. "
                "Build it before selecting evidence."
            ),
        ) from exc
    except (OSError, ValueError) as exc:
        raise HTTPException(
            status_code=422,
            detail=f"Could not select resume evidence: {exc}",
        ) from exc


# ---------------------------------------------------------------------
# Root, health and dashboard
# ---------------------------------------------------------------------

# The web page. After `npm run build` (done by Start JobPilot.bat) the API serves it, so the whole app
# is one program at one address. Without a build, the root only describes the API.
FRONTEND_DIST = PROJECT_ROOT / "frontend" / "dist"


def _frontend_built() -> bool:
    return (FRONTEND_DIST / "index.html").is_file()


@app.get("/", response_model=None)
def root(request: Request) -> Response | dict[str, str]:
    if _frontend_built() and "text/html" in request.headers.get("accept", ""):
        return FileResponse(FRONTEND_DIST / "index.html", headers={"Cache-Control": "no-cache"})  # always check for a new build
    return {
        "application": "JobPilot",
        "status": "running",
        "docs": "/docs",
        "health": "/api/health",
    }


@app.get("/api/health")
def health(db: Session = Depends(get_db)) -> dict[str, Any]:
    try:
        db.execute(select(1))
        jobs_count = int(
            db.scalar(select(func.count()).select_from(Job)) or 0
        )
        companies_count = int(
            db.scalar(select(func.count()).select_from(Company)) or 0
        )
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=503,
            detail="The API cannot query the JobPilot database.",
        ) from exc

    return {
        "status": "ok",
        "database": "connected",
        "jobs_available": jobs_count,
        "companies_available": companies_count,
        "demo": os.getenv("JOBPILOT_DEMO") == "1",
    }


@app.get("/api/sources/health")
def source_health(db: Session = Depends(get_db)) -> dict[str, Any]:
    """Read-only coverage view: every registry company with its source state.

    States come from data/target_companies.json (what is configured and
    verified) combined with recorded fetch history. Nothing is written here.
    """
    try:
        companies = load_registry_companies()
    except (OSError, ValueError) as exc:
        raise HTTPException(
            status_code=503,
            detail="The company source registry could not be read.",
        ) from exc
    try:
        rows = load_health_rows(db)
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=503,
            detail="The API cannot read source health history.",
        ) from exc
    return build_health_report(companies, rows)


@app.get("/api/sync/summary")
def sync_summary(
    days: int = Query(7, ge=1, le=90, description="Look-back window in days (7 = weekly, 1 = daily)."),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """What changed in the stored jobs recently: new, updated, reactivated and removed.

    Read-only, computed from the job version history so each event is reported once.
    """
    try:
        return build_change_summary(db, days=days, limit=limit)
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=503,
            detail="The API cannot read the job change history.",
        ) from exc


@app.get("/api/dashboard/stats")
def dashboard_stats(db: Session = Depends(get_db)) -> dict[str, Any]:
    total_jobs = int(
        db.scalar(select(func.count()).select_from(Job)) or 0
    )
    active_jobs = int(
        db.scalar(
            select(func.count())
            .select_from(Job)
            .where(Job.is_active.is_(True), job_review.not_hidden_clause())
        ) or 0
    )
    needs_review = int(
        db.scalar(
            select(func.count())
            .select_from(Job)
            .where(Job.is_active.is_(True), job_review.scope_clause("review"))
        ) or 0
    )
    total_companies = int(
        db.scalar(select(func.count()).select_from(Company)) or 0
    )

    source_rows = db.execute(
        select(Job.source, func.count(Job.id))
        .group_by(Job.source)
        .order_by(func.count(Job.id).desc())
    ).all()

    experience_rows = db.execute(
        select(Job.experience_level, func.count(Job.id))
        .group_by(Job.experience_level)
        .order_by(func.count(Job.id).desc())
    ).all()

    return {
        "total_jobs": total_jobs,
        "active_jobs": active_jobs,
        "needs_review_jobs": needs_review,
        "inactive_jobs": total_jobs - active_jobs - needs_review,
        "total_companies": total_companies,
        "jobs_by_source": [
            {"source": source or "unknown", "count": int(count)}
            for source, count in source_rows
        ],
        "jobs_by_experience_level": [
            {
                "experience_level": level or "unknown",
                "count": int(count),
            }
            for level, count in experience_rows
        ],
    }


# ---------------------------------------------------------------------
# Searchable company directory
# ---------------------------------------------------------------------

@app.get("/api/companies/coverage")
def company_coverage(db: Session = Depends(get_db)) -> dict[str, Any]:
    """Every company JobPilot knows (all registry companies plus any with stored jobs), with an honest line
    on what you can expect: how many jobs show, how many wait for review, or why there are none.

    This feeds the Company filter, so a company never silently disappears from the list.
    """
    counts: dict[str, dict[str, int]] = {}
    rows = db.execute(
        select(Company.name, func.count(Job.id), func.sum(case((job_review.scope_clause("review"), 1), else_=0)))
        .join(Job, Job.company_id == Company.id)
        .where(Job.is_active.is_(True), job_review.confirmed_clause(db),  # the same "seen recently" rule as the job list
               job_review.not_hidden_clause() | job_review.scope_clause("review"))
        .group_by(Company.name)
    ).all()
    for name, total, review in rows:
        review = int(review or 0)
        counts[name] = {"shown": int(total or 0) - review, "review": review}

    try:
        health = {item["name"]: item for item in build_health_report(load_registry_companies(), load_health_rows(db))["items"]}
    except (OSError, ValueError, SQLAlchemyError):
        health = {}
    if os.getenv("JOBPILOT_DEMO") == "1":
        health = {}  # the demo lists only its own invented companies, not the real company list

    def note_for(name: str, shown: int, review: int) -> str:
        info = health.get(name)
        if shown or review:
            parts = [f"{shown} job{'s' if shown != 1 else ''}"]
            if review:
                parts.append(f"{review} to review")
            return ", ".join(parts)
        if info is None:
            return "No jobs stored"
        state = info["state"]
        if state == "active":
            if info["never_fetched"]:
                return "Not read yet: press Update jobs now"
            raw = info.get("raw_jobs")
            why = ", ".join(f"{item['count']} {item['label']}" for item in (info.get("why_excluded") or [])[:3])
            if raw is None:
                return "Read, but no job fits your rules"
            return f"{raw} jobs read, none fit your rules" + (f" ({why})" if why else "")
        if state in ("discovered", "awaiting_validation", "configured", "verified"):
            return "No public job list JobPilot can read yet (use Add a job by link)"
        return "Source unavailable right now"

    names = set(counts) | set(health)
    items = []
    for name in sorted(names, key=str.casefold):
        c = counts.get(name, {"shown": 0, "review": 0})
        info = health.get(name) or {}
        items.append({"name": name, "shown": c["shown"], "review": c["review"], "state": info.get("state"),
                      "in_registry": name in health, "note": note_for(name, c["shown"], c["review"]),
                      "why_excluded": info.get("why_excluded") or [], "raw_jobs": info.get("raw_jobs")})
    items.sort(key=lambda item: (-(item["shown"] + item["review"]), item["name"].casefold()))
    return {"items": items}


@app.get("/api/companies")
def list_companies(
    q: str | None = Query(default=None, max_length=200),
    active_only: bool = True,
    limit: int = Query(default=500, ge=1, le=1000),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    active_count = func.sum(
        case((Job.is_active.is_(True), 1), else_=0)
    )

    statement = (
        select(
            Company.id,
            Company.name,
            Company.website,
            Company.careers_url,
            func.count(Job.id).label("job_count"),
            active_count.label("active_job_count"),
            func.group_concat(func.distinct(Job.source)).label("sources"),
        )
        .outerjoin(Job, Job.company_id == Company.id)
        .group_by(
            Company.id,
            Company.name,
            Company.website,
            Company.careers_url,
        )
        .order_by(Company.name.asc())
    )

    if q and q.strip():
        statement = statement.where(
            Company.name.ilike(f"%{q.strip()}%")
        )

    items: list[dict[str, Any]] = []

    for row in db.execute(statement).all():
        job_count = int(row.job_count or 0)
        active_job_count = int(row.active_job_count or 0)

        if job_count == 0 or (active_only and active_job_count == 0):
            continue

        items.append(
            {
                "id": row.id,
                "name": row.name,
                "website": row.website,
                "careers_url": row.careers_url,
                "job_count": job_count,
                "active_job_count": active_job_count,
                "source_types": sorted(
                    part.strip()
                    for part in (row.sources or "").split(",")
                    if part.strip()
                ),
            }
        )

    return {
        "items": items[:limit],
        "total": len(items),
        "limit": limit,
        "active_only": active_only,
    }


# ---------------------------------------------------------------------
# Searchable location directory
# ---------------------------------------------------------------------

@app.get("/api/locations")
def list_locations(
    q: str | None = Query(default=None, max_length=200),
    active_only: bool = True,
    limit: int = Query(default=500, ge=1, le=1000),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    statement = select(Job.id, Job.location).where(job_review.not_hidden_clause())
    if active_only:
        statement = statement.where(Job.is_active.is_(True))

    rows = db.execute(statement).all()
    job_ids_by_city: dict[str, set[int]] = {}
    display_by_city: dict[str, str] = {}
    india_job_ids: set[int] = set()

    for job_id, stored_location in rows:
        if _location_contains_country(stored_location, "India"):
            india_job_ids.add(int(job_id))

        for entry in _location_entries(stored_location):
            city_key = _normalize_city(entry)
            # A job listed only as "India" is counted by the country option below.
            if not city_key or city_key.casefold() == "india":
                continue

            display = CITY_DISPLAY_NAMES.get(
                city_key,
                _location_display_name(entry),
            )
            display_by_city.setdefault(city_key, display)
            job_ids_by_city.setdefault(city_key, set()).add(int(job_id))

    items: list[dict[str, Any]] = []
    for city_key, job_ids in job_ids_by_city.items():
        name = display_by_city[city_key]

        if q and q.strip():
            needle = q.strip().casefold()
            if needle not in name.casefold() and needle not in city_key:
                continue

        items.append(
            {
                "city": name,
                "value": name,
                "job_count": len(job_ids),
            }
        )

    # Offer a country-level India option so the UI can default to India while
    # retaining the explicit "All locations" option for global searches.
    # Respect text search for directory queries such as ?q=hyderabad.
    if india_job_ids and (
        not q
        or not q.strip()
        or q.strip().casefold() in "india"
    ):
        items.append(
            {
                "city": "India",
                "value": "India",
                "job_count": len(india_job_ids),
            }
        )

    items.sort(
        key=lambda item: (
            0 if item["city"].casefold() == "india" else 1,
            -item["job_count"],
            item["city"].casefold(),
        )
    )

    return {
        "items": items[:limit],
        "total": len(items),
        "active_only": active_only,
    }


# ---------------------------------------------------------------------
# Company-aware, filter-aware job autocomplete
# ---------------------------------------------------------------------

@app.get("/api/job-suggestions")
def job_suggestions(
    q: str = Query(default="", max_length=200),
    limit: int = Query(default=8, ge=1, le=20),
    career_level: Literal["early", "all"] = Query(default="early"),
    role_scope: Literal["software_engineering", "all"] = Query(default="software_engineering"),
    company: str | None = Query(default=None, max_length=200),
    location: str | None = Query(default=None, max_length=200),
    source: str | None = Query(default=None, max_length=100),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """
    Suggest job titles by searching both job titles and company names.

    The selected company, location, source and career-level filters are
    applied before a title is presented, so autocomplete does not
    recommend a role that the corresponding filtered search will exclude.
    """
    query = q.strip()

    if len(query) < 2:
        return {"query": query, "items": []}

    pattern = f"%{query}%"
    filters = [
        Job.is_active.is_(True),
        job_review.not_hidden_clause(),
        job_review.confirmed_clause(db),
        or_(
            Job.title.ilike(pattern),
            Company.name.ilike(pattern),
        ),
    ]

    if company and company.strip():
        filters.append(Company.name.ilike(f"%{company.strip()}%"))

    if source and source.strip():
        filters.append(Job.source == source.strip())

    statement = (
        select(Job, Company)
        .join(Company, Job.company_id == Company.id)
        .where(*filters)
        .order_by(Job.title.asc(), Company.name.asc())
        .limit(5000)
    )

    grouped: dict[str, dict[str, Any]] = {}
    query_lower = query.casefold()

    for job, company_obj in db.execute(statement).all():
        if location and location.strip():
            if _find_matching_location(job.location, location) is None:
                continue

        if career_level == "early" and not _is_early_career_suitable(
            job.title,
            job.description or "",
        ):
            continue

        if role_scope == "software_engineering" and not _is_target_software_role(job.title):
            continue

        clean_title = (job.title or "").strip()
        clean_company = (company_obj.name or "").strip()

        if not clean_title:
            continue

        key = clean_title.casefold()

        if key not in grouped:
            grouped[key] = {
                "title": clean_title,
                "count": 0,
                "companies": set(),
                "matched_by": set(),
            }

        item = grouped[key]
        item["count"] += 1

        if clean_company:
            item["companies"].add(clean_company)

        # Track whether the query matched the title or company name.
        # The frontend uses this to preserve company-search intent.
        if query_lower in clean_title.casefold():
            item["matched_by"].add("title")

        if query_lower in clean_company.casefold():
            item["matched_by"].add("company")

    results = list(grouped.values())

    results.sort(
        key=lambda item: (
            not item["title"].casefold().startswith(query_lower),
            query_lower not in item["title"].casefold(),
            -item["count"],
            item["title"].casefold(),
        )
    )

    return {
        "query": query,
        "items": [
            {
                "title": item["title"],
                "count": item["count"],
                "companies": sorted(item["companies"]),
                "matched_by": sorted(item["matched_by"]),
            }
            for item in results[:limit]
        ],
    }


# ---------------------------------------------------------------------
# Job search and persistent match cache
# ---------------------------------------------------------------------

# A job counts as "new" when JobPilot first saw it in the last few days.
NEW_JOB_DAYS = 3


@app.get("/api/jobs")
def list_jobs(
    q: str | None = Query(default=None, max_length=200),
    company: str | None = Query(default=None, max_length=200),
    location: str | None = Query(default=None, max_length=200),
    source: str | None = Query(default=None, max_length=100),
    active_only: bool = True,
    career_level: Literal["early", "all"] = Query(default="early"),
    role_scope: Literal["software_engineering", "all"] = Query(default="software_engineering"),
    compensation_filter: Literal["target_or_unknown", "target_only", "all"] = Query(
        default="all", description="Optional. Pay is information only, so the default shows every salary level."),
    new_only: bool = Query(default=False, description="Only jobs first seen in the last NEW_JOB_DAYS days."),
    review_scope: Literal["main", "remote", "review", "dismissed"] = Query(
        default="main",
        description=("main = office and hybrid jobs, remote = remote-only jobs you could work from India, "
                     "review = jobs waiting for your Accept/Dismiss, dismissed = jobs you dismissed."),
    ),
    sort: Literal["match", "pay"] = Query(
        default="match", description="match = best match first, pay = highest stated or likely pay first."),
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    # Use the engine attached to this request's session; tests may override it.
    request_engine = db.get_bind()
    ensure_match_cache_table(request_engine)

    filters = [job_review.scope_clause(review_scope)]

    if active_only:
        filters.append(Job.is_active.is_(True))
        filters.append(job_review.confirmed_clause(db))

    if q and q.strip():
        pattern = f"%{q.strip()}%"
        filters.append(
            or_(
                Job.title.ilike(pattern),
                Job.description.ilike(pattern),
                Company.name.ilike(pattern),
            )
        )

    if company and company.strip():
        filters.append(Company.name.ilike(f"%{company.strip()}%"))

    if source and source.strip():
        filters.append(Job.source == source.strip())

    if new_only:
        filters.append(Job.first_seen_at >= datetime.utcnow() - timedelta(days=NEW_JOB_DAYS))

    statement = (
        select(Job, Company)
        .join(Company, Job.company_id == Company.id)
        .where(*filters)
        .order_by(Job.last_seen_at.desc(), Job.id.desc())
    )

    candidates: list[tuple[Job, Company, str | None, int]] = []

    for job, company_obj in db.execute(statement).all():
        matched_location = None

        remote_only = _is_remote_only(job.location)
        if review_scope == "remote":
            # Remote jobs have their own section: they are not tied to a city, so the location
            # filter does not apply, but foreign-only remote jobs ("Remote US") never show.
            posting = {"location": _location_entries(job.location), "title": job.title, "description": job.description}
            if not remote_only or not is_india_or_remote_eligible(posting)[0]:
                continue
            matched_location = job.location
        elif remote_only:
            continue  # kept out of the office/hybrid lists on purpose
        elif location and location.strip():
            matched_location = _find_matching_location(
                job.location,
                location,
            )
            if matched_location is None:
                continue

        if career_level == "early" and not _is_early_career_suitable(
            job.title,
            job.description or "",
        ):
            continue

        if role_scope == "software_engineering" and not _is_target_software_role(job.title):
            continue

        compensation = _compensation_signal(job.description or "")
        if compensation_filter == "target_only" and compensation["status"] not in {"target_25_to_30", "target_30_plus"}:
            continue
        if compensation_filter == "target_or_unknown" and compensation["status"] == "below_target":
            continue

        direct_title_match = int(
            bool(
                q
                and q.strip()
                and q.strip().casefold() in job.title.casefold()
            )
        )

        candidates.append(
            (job, company_obj, matched_location, direct_title_match)
        )

    total = len(candidates)
    profile = _candidate_profile()
    profile_hash = profile_fingerprint(profile)

    cached_matches = load_cached_matches(
        db,
        (row[0] for row in candidates),
        profile_hash,
    )

    # Score every job before cutting pages. Ordering page 1 by date and page 2 by score showed some jobs
    # twice and never showed others. Scores are cached, so this costs time only for new or changed jobs.
    matcher: JobMatcher | None = None
    for job, _, _, _ in candidates:
        job_id = int(job.id)
        if job_id not in cached_matches:
            matcher = matcher or JobMatcher(candidate_profile=profile)
            cached_matches[job_id] = _serialize_match(matcher.match(job))
            save_cached_match(db, job, profile_hash, cached_matches[job_id])
    if matcher is not None:
        db.commit()

    ranked = [
        (job, company_obj, matched_location, title_match, cached_matches[int(job.id)])
        for job, company_obj, matched_location, title_match in candidates
    ]
    ranked.sort(
        key=lambda row: (
            float(row[4].get("score", 0)),
            row[3],
            row[0].last_seen_at.isoformat() if row[0].last_seen_at else "",
            row[0].id or 0,
        ),
        reverse=True,
    )
    pay_lookup = company_pay_lookup()
    if sort == "pay":
        # A stable sort: jobs with the same pay stay in match order, and unknown pay goes last.
        ranked.sort(
            key=lambda row: pay_sort_value(
                _compensation_signal(row[0].description or ""), pay_lookup.get(row[1].name.casefold())
            ) or 0,
            reverse=True,
        )
    page_results = ranked[offset:offset + limit]
    confirmed = _confirmed_skills()

    items: list[dict[str, Any]] = []
    review_rows = {
        row.job_id: row
        for row in db.scalars(
            select(JobReview).where(JobReview.job_id.in_([int(row[0].id) for row in page_results]))
        ).all()
    } if page_results else {}

    for job, company_obj, matched_location, _, match_data in page_results:
        items.append(
            {
                "review": job_review.describe(review_rows.get(job.id)),
                "is_new": bool(job.first_seen_at and job.first_seen_at.replace(tzinfo=None) >= datetime.utcnow() - timedelta(days=NEW_JOB_DAYS)),
                "id": job.id,
                "external_id": job.external_id,
                "title": job.title,
                "company": {
                    "id": company_obj.id,
                    "name": company_obj.name,
                },
                "location": matched_location or job.location,
                "all_locations": job.location,
                "url": job.url,
                "description": job.description,
                "source": job.source,
                "experience_level": job.experience_level,
                "employment_type": job.employment_type,
                "compensation": _compensation_signal(job.description or ""),
                "expected_pay": pay_lookup.get(company_obj.name.casefold()),
                "posted_at": (
                    job.posted_at.isoformat() if job.posted_at else None
                ),
                "first_seen_at": (
                    job.first_seen_at.isoformat()
                    if job.first_seen_at
                    else None
                ),
                "last_seen_at": (
                    job.last_seen_at.isoformat()
                    if job.last_seen_at
                    else None
                ),
                "is_active": job.is_active,
                "match": _with_confirmation(match_data, confirmed),
            }
        )

    return {
        "items": items,
        "pagination": {
            "limit": limit,
            "offset": offset,
            "total": total,
            "has_more": offset + len(items) < total,
        },
        "filters": {
            "q": q,
            "company": company,
            "location": location,
            "location_mode": (
                (
                    "explicit_country_match"
                    if _normalize_city(location) == "india"
                    else "match_any_listed_city"
                )
                if location and location.strip()
                else None
            ),
            "source": source,
            "active_only": active_only,
            "career_level": career_level,
            "role_scope": role_scope,
            "compensation_filter": compensation_filter,
            "review_scope": review_scope,
            "target_compensation_floor_lpa": TARGET_COMPENSATION_FLOOR_LPA,
            "maximum_required_years": (
                _maximum_early_career_years()
                if career_level == "early"
                else None
            ),
            "candidate_experience_years": _candidate_experience_years(),
            "sort": "likely_pay_descending" if sort == "pay" else "candidate_match_score_descending",
        },
        "match_cache": {"ready": True, "pending_jobs": 0, "scheduled_jobs": 0},
    }


@app.get("/api/recommendations")
def recommendations(
    limit: int = Query(20, ge=1, le=50, description="How many opportunities to return."),
    sort: Literal["opportunity", "score", "newest", "company", "location", "experience", "salary"] = "opportunity",
    include_skip: bool = Query(False, description="Also list jobs whose next action is Skip."),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """The best current opportunities with a next action, plus the skill gaps they share.

    Candidates are active software jobs in India that fit the early-career policy. The rule-based
    match and eligibility decide the action; freshness, company priority and disclosed pay only rank.
    """
    ensure_match_cache_table(db.get_bind())
    rows = db.execute(
        select(Job, Company).join(Company, Company.id == Job.company_id).where(
            Job.is_active.is_(True), job_review.not_hidden_clause(), job_review.confirmed_clause(db)
        )
    ).all()
    candidates = [
        (job, company_obj, _find_matching_location(job.location, "India"))
        for job, company_obj in rows
        if _is_target_software_role(job.title)
        and _is_early_career_suitable(job.title, job.description or "")
        and _find_matching_location(job.location, "India") is not None
    ]

    profile = _candidate_profile()
    profile_hash = profile_fingerprint(profile)
    cached = load_cached_matches(db, [job for job, _, _ in candidates], profile_hash)
    matcher: JobMatcher | None = None
    try:
        priorities = {str(c.get("name")): c.get("priority") for c in load_registry_companies()}
    except (OSError, ValueError):
        priorities = {}

    items: list[dict[str, Any]] = []
    pay_lookup = company_pay_lookup()
    for job, company_obj, matched_location in candidates:
        match_data = cached.get(int(job.id))
        if match_data is None:
            matcher = matcher or JobMatcher(candidate_profile=profile)
            match_data = _serialize_match(matcher.match(job))
            save_cached_match(db, job, profile_hash, match_data)
        compensation = _compensation_signal(job.description or "")
        opportunity = score_opportunity(
            match=match_data,
            posted_at=job.posted_at,
            first_seen_at=job.first_seen_at,
            company_priority=priorities.get(company_obj.name),
            compensation=compensation,
        )
        items.append({
            "id": job.id,
            "title": job.title,
            "company": company_obj.name,
            "location": matched_location,
            "url": job.url,
            "posted_at": job.posted_at.isoformat() if job.posted_at else None,
            "first_seen_at": job.first_seen_at.isoformat() if job.first_seen_at else None,
            "match_score": match_data.get("score"),
            "match_recommendation": match_data.get("recommendation_label"),
            "required_years": match_data.get("required_years"),
            "missing_required_skills": list(match_data.get("missing_required_skills") or []),
            "matched_required_skills": list(match_data.get("matched_required_skills") or []),
            "mismatches": match_data.get("mismatches") or {},
            "eligibility": match_data.get("eligibility") or {},
            "compensation": compensation,
            "expected_pay": pay_lookup.get(company_obj.name.casefold()),
            **opportunity,
        })
    db.commit()

    by_action = {action: 0 for action in OPPORTUNITY_ACTIONS}
    for item in items:
        by_action[item["action"]] += 1
    gap = skill_gap_report(items)

    visible = items if include_skip else [item for item in items if item["action"] != "skip"]
    sort_keys: dict[str, Any] = {
        "opportunity": lambda i: (-i["opportunity_score"], i["id"]),
        "score": lambda i: (-(i["match_score"] or 0), i["id"]),
        "newest": lambda i: (i["posted_at"] or i["first_seen_at"] or "", i["id"]),
        "company": lambda i: (i["company"].lower(), -i["opportunity_score"]),
        "location": lambda i: ((i["location"] or "").lower(), -i["opportunity_score"]),
        "experience": lambda i: (i["required_years"] is None, i["required_years"] or 0, -i["opportunity_score"]),
        "salary": lambda i: (-(pay_sort_value(i["compensation"], i["expected_pay"]) or 0), -i["opportunity_score"]),
    }
    visible.sort(key=sort_keys[sort], reverse=(sort == "newest"))
    return {
        "items": visible[:limit],
        "sort": sort,
        "summary": {"considered": len(items), "by_action": by_action, "shown": min(limit, len(visible))},
        "skill_gap": gap,
    }


@app.get("/api/jobs/compare")
def compare_jobs(
    ids: str = Query(..., description="Comma-separated job ids, 2 to 4 (for example 12,15,40)."),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Compare several jobs side by side using their match data (computed and cached if missing)."""
    try:
        job_ids = list(dict.fromkeys(int(part) for part in ids.split(",") if part.strip()))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="ids must be comma-separated integers.") from exc
    if not 2 <= len(job_ids) <= 4:
        raise HTTPException(status_code=422, detail="Choose between 2 and 4 different jobs to compare.")

    ensure_match_cache_table(db.get_bind())
    jobs = {job.id: job for job in db.scalars(select(Job).where(Job.id.in_(job_ids))).all()}
    missing = [job_id for job_id in job_ids if job_id not in jobs]
    if missing:
        raise HTTPException(status_code=404, detail=f"Job(s) not found: {', '.join(map(str, missing))}.")

    profile = _candidate_profile()
    profile_hash = profile_fingerprint(profile)
    cached = load_cached_matches(db, list(jobs.values()), profile_hash)
    matcher: JobMatcher | None = None
    entries: list[dict[str, Any]] = []
    for job_id in job_ids:
        job = jobs[job_id]
        match_data = cached.get(job_id)
        if match_data is None:
            matcher = matcher or JobMatcher(candidate_profile=profile)
            match_data = _serialize_match(matcher.match(job))
            save_cached_match(db, job, profile_hash, match_data)
        company_obj = db.get(Company, job.company_id)
        entries.append({
            "id": job.id,
            "title": job.title,
            "company": company_obj.name if company_obj else None,
            "location": job.location,
            "url": job.url,
            "compensation": _compensation_signal(job.description or ""),
            "match": match_data,
        })
    db.commit()
    return build_comparison(entries)


@app.post("/api/jobs/{job_id}/verify-open")
def verify_job_open(job_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Check against the employer's own career source whether this job is still listed.

    Re-reads the job's source (list only). A job is closed only when the source answered
    normally and no longer lists it; any failure or doubtful answer leaves the job untouched.
    """
    job = db.get(Job, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job with ID {job_id} was not found.")
    company_obj = db.get(Company, job.company_id)
    entry = next((c for c in load_registry_companies() if c.get("name") == (company_obj.name if company_obj else None)), None)
    integration = (entry or {}).get("integration") or {}

    def answer(status: str, reason: str) -> dict[str, Any]:
        return {"job_id": job.id, "status": status, "reason": reason, "is_active": job.is_active,
                "last_seen_at": job.last_seen_at.isoformat() if job.last_seen_at else None,
                "checked_at": datetime.utcnow().isoformat()}

    def settle(status: str, reason: str) -> dict[str, Any]:
        repository = JobRepository(db)
        if status == JOB_OPEN:
            repository.confirm_open(job)
        elif status == JOB_CLOSED:
            repository.mark_closed(job)
        db.commit()
        return answer(status, reason)

    source = job.source or ""

    # 1. A job from a remote job board is checked against THAT board, never against the company's own career
    #    page (it is not listed there, which used to make every such job look closed).
    if source.startswith("remote_board:"):
        from app.collectors.remote_boards import COLLECTORS

        board = source.split(":", 1)[1]
        if board not in COLLECTORS:
            return answer(JOB_UNKNOWN, f"JobPilot does not know the job board '{board}', so it cannot be checked there.")
        try:
            collector = COLLECTORS[board](fetch_details=False)
            listed = collector.collect()
            found = bool(job.external_id) and any(str(item.get("external_id")) == job.external_id for item in listed)
            if not found and job.external_id and hasattr(collector, "find_listed"):
                found = collector.find_listed(job.title, job.external_id)
        except Exception as exc:  # noqa: BLE001 - any source problem must leave the job untouched
            return answer(JOB_UNKNOWN, f"The job board could not be read right now ({type(exc).__name__}: {str(exc)[:120]}); the job was left unchanged.")
        if found:
            return settle(JOB_OPEN, f"The job is still listed on {board}.")
        # A board feed holds only recent postings, so "not found" is never proof that the job closed.
        return answer(JOB_UNKNOWN, f"{board} did not show this job just now. Its feed holds only recent postings, "
                                   "so this does not prove the job closed. Open the original posting to check.")

    # 2. Google has no per-job lookup in its list feed, so read the job's own page instead.
    if source == "google_careers":
        from urllib.parse import urlparse

        import requests

        if urlparse(job.url or "").hostname not in {"www.google.com", "google.com", "careers.google.com"}:
            return answer(JOB_UNKNOWN, "This job's link is not a Google careers page, so it cannot be checked.")
        try:
            page = requests.get(job.url, timeout=30, headers={"User-Agent": "Mozilla/5.0 (JobPilot personal job check)"})
        except requests.RequestException as exc:
            return answer(JOB_UNKNOWN, f"Google's career site could not be reached ({type(exc).__name__}); the job was left unchanged.")
        return settle(*classify_google_page(page.status_code, page.text))

    # 3. A company connector, but only when it is the connector that produced this job.
    if entry is not None and integration.get("provider") and integration.get("settings"):
        from scripts.sync_target_companies import _build_collector  # lazy: keeps the API importable without the scripts folder

        try:
            fetched = _build_collector(job_list_only(entry)).collect()
        except Exception as exc:  # noqa: BLE001
            return answer(JOB_UNKNOWN, f"The source could not be read right now ({type(exc).__name__}: {str(exc)[:120]}); the job was left unchanged.")
        fetched_sources = {str(item.get("source") or integration.get("provider")) for item in fetched}
        if source in fetched_sources:
            fetched_ids = {str(item.get("external_id")) for item in fetched if item.get("external_id") not in (None, "")}
            stored_active = int(db.scalar(select(func.count()).select_from(Job).where(
                Job.company_id == job.company_id, Job.source == job.source, Job.is_active.is_(True))) or 0)
            return settle(*decide_job_status(external_id=job.external_id, fetched_ids=fetched_ids, stored_active_count=stored_active))
        # Otherwise this job did not come from the company's career connector; fall through to its own page.

    # 4. Anything else (a saved link, a job added from an email, a company with no connector): read the job's own page.
    from app.services.job_import import ImportError_, check_public_https

    import requests

    try:
        url = check_public_https(job.url or "")
        page = _page_get(url, headers={"User-Agent": "Mozilla/5.0 (JobPilot personal job check)"}, timeout=30)
    except ImportError_ as exc:
        return answer(JOB_UNKNOWN, f"This job's link cannot be checked ({exc}). Open the original posting to check.")
    except requests.RequestException as exc:
        return answer(JOB_UNKNOWN, f"The job's page could not be reached ({type(exc).__name__}); the job was left unchanged.")
    return settle(*classify_job_page(page.status_code, page.text, job.title or ""))


# Replaced in tests so no real page is fetched.
def _page_get(url: str, **kwargs: Any) -> Any:
    import requests

    return requests.get(url, **kwargs)


@app.post("/api/sync/start", status_code=202)
def start_job_update() -> dict[str, Any]:
    """Update jobs now: every company career page (closing jobs that were taken down), then the remote boards.

    Runs in the background; poll GET /api/sync/status. Only one update runs at a time.
    """
    if os.getenv("JOBPILOT_DEMO") == "1":
        raise HTTPException(status_code=409, detail="The demo does not fetch real jobs.")
    if not sync_runner.start():
        raise HTTPException(status_code=409, detail="A job update is already running.")
    return sync_runner.status()


@app.get("/api/sync/status")
def job_update_status() -> dict[str, Any]:
    return sync_runner.status()


class ImportLinkRequest(BaseModel):
    url: str = Field(min_length=8, max_length=2000)


@app.post("/api/jobs/import-link", status_code=201)
def import_job_from_link(request: ImportLinkRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Add one job from its page link (for a referral at a company with no public job list).

    Reads only that page. Returns 422 with a readable reason when the page cannot be read.
    """
    try:
        details = fetch_job(request.url)
    except ImportError_ as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return _store_imported_job(db, details)


def _store_imported_job(db: Session, details: dict[str, Any]) -> dict[str, Any]:
    repository = JobRepository(db)
    company = repository.get_or_create_company(details["company"], source_type="imported_link")
    outcome = repository.upsert_job_detailed(company, {
        "source": "imported_link", "external_id": details["external_id"], "title": details["title"],
        "location": details["location"], "url": details["url"], "description": details["description"] or details["title"],
        "employment_type": details.get("employment_type"), "posted_at": details.get("posted_at"),
    })
    db.commit()
    return {"job_id": outcome.job.id, "created": outcome.created, "title": details["title"], "company": details["company"],
            "location": details["location"], "url": details["url"]}


class ImportPageRequest(BaseModel):
    """A job read by the browser extension from the page you are viewing."""

    url: str = Field(min_length=8, max_length=2000)
    title: str = Field(min_length=2, max_length=255)
    company: str = Field(min_length=1, max_length=255)
    location: list[str] = Field(default_factory=list, max_length=20)
    description: str = Field(default="", max_length=20000)
    external_id: str | None = Field(default=None, max_length=255)
    confidence: Literal["structured", "page_text"] = "structured"


@app.post("/api/jobs/import-page", status_code=201)
def import_job_from_page(request: ImportPageRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Save a job the extension read from your open tab (works behind logins and script-rendered pages).

    Only https pages on a public host are accepted. Nothing is fetched here: the details come from the extension.
    """
    from urllib.parse import urlparse

    parsed = urlparse(request.url.strip())
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or not host or host in {"localhost"} or host.endswith(".local") or host.replace(".", "").isdigit():
        raise HTTPException(status_code=422, detail="Only an https job page on a public website can be saved.")
    import hashlib

    from app.services.job_import import clean_company

    company = clean_company(request.company) or request.company.strip()
    external_id = (request.external_id or "").strip() or hashlib.sha1(request.url.strip().encode("utf-8")).hexdigest()[:16]
    locations = [place.strip() for place in request.location if place.strip()]
    return _store_imported_job(db, {
        "title": request.title.strip(), "company": company, "location": locations, "url": request.url.strip(),
        "description": request.description.strip(), "external_id": external_id,
    })


class ReviewDecisionRequest(BaseModel):
    decision: Literal["accept", "dismiss", "reset"]


@app.post("/api/jobs/{job_id}/review-decision")
def decide_job_review(job_id: int, request: ReviewDecisionRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Accept a held job into the normal list, dismiss it, or put it back to waiting.

    Only jobs the sync flagged for review can be decided. Your decision survives later syncs.
    """
    row = db.get(JobReview, job_id)
    if row is None:
        raise HTTPException(status_code=404, detail="This job was not held for review, so there is nothing to decide.")
    row.status = job_review.DECISIONS[request.decision]
    row.decided_at = None if request.decision == "reset" else datetime.utcnow()
    db.commit()
    return {"job_id": job_id, "review": job_review.describe(row)}


@app.get("/api/jobs/{job_id}/apply-check")
def job_apply_check(job_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    """'Can I really apply?': an explainable check of the posting's hard requirements against what you have."""
    job = db.get(Job, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job with ID {job_id} was not found.")
    ensure_match_cache_table(db.get_bind())
    profile = _candidate_profile()
    profile_hash = profile_fingerprint(profile)
    cached = load_cached_matches(db, [job], profile_hash)
    match_data = cached.get(job_id) or _serialize_match(JobMatcher(candidate_profile=profile).match(job))
    try:  # only what you have confirmed counts as something you have
        records = [r for r in MasterResumeEvidenceStore(EVIDENCE_STORE_PATH).load().get("evidence", [])
                   if (r.get("review") or {}).get("status") == "verified"]
    except (OSError, ValueError):
        records = []
    evidence_text = " ".join(f"{r.get('title', '')} {r.get('statement', '')}" for r in records)
    result = apply_check.evaluate(
        title=job.title, description=job.description or "", location=job.location or "", evidence_text=evidence_text,
        missing_required=match_data.get("missing_required_skills") or [],
        required_total=len(match_data.get("required_skills") or []),
        years=round(_candidate_experience_years(), 1),
    )
    return {"job_id": job_id, **result.as_dict(), "based_on_confirmed_statements": len(records)}


@app.get("/api/jobs/{job_id}")
def get_job(
    job_id: int,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    ensure_match_cache_table(db.get_bind())

    job = db.scalar(select(Job).where(Job.id == job_id))
    if job is None:
        raise HTTPException(
            status_code=404,
            detail=f"Job with ID {job_id} was not found.",
        )

    company_obj = db.get(Company, job.company_id)
    if company_obj is None:
        raise HTTPException(
            status_code=500,
            detail="The job refers to a missing company record.",
        )

    profile = _candidate_profile()
    profile_hash = profile_fingerprint(profile)
    cached = load_cached_matches(db, [job], profile_hash)

    if job_id in cached:
        match_data = cached[job_id]
    else:
        matcher = JobMatcher(candidate_profile=profile)
        match_data = _serialize_match(matcher.match(job))
        save_cached_match(db, job, profile_hash, match_data)
        db.commit()

    return {
        "id": job.id,
        "external_id": job.external_id,
        "title": job.title,
        "company": {"id": company_obj.id, "name": company_obj.name},
        "location": job.location,
        "all_locations": job.location,
        "url": job.url,
        "description": job.description,
        "source": job.source,
        "experience_level": job.experience_level,
        "employment_type": job.employment_type,
        "posted_at": job.posted_at.isoformat() if job.posted_at else None,
        "first_seen_at": (
            job.first_seen_at.isoformat() if job.first_seen_at else None
        ),
        "last_seen_at": (
            job.last_seen_at.isoformat() if job.last_seen_at else None
        ),
        "is_active": job.is_active,
        "match": match_data,
    }


# ---------------------------------------------------------------------
# Optional local-AI job-description analysis
# ---------------------------------------------------------------------

@app.get("/api/ai/status")
def ai_status() -> dict[str, Any]:
    """Report which AI provider is selected and whether it is usable (non-throwing)."""
    try:
        return get_provider().status()
    except ValueError as exc:
        return {"provider": None, "available": False, "message": str(exc)}


@app.post("/api/jobs/{job_id}/ai-fit")
def ai_job_fit(
    job_id: int,
    refresh: bool = Query(False, description="Ignore the cached AI answer and ask the model again."),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Explain how the candidate fits this job.

    The rule-based match and eligibility are authoritative. A local model, when available,
    adds a validated opinion; without one the same structure is built from the rules alone.
    """
    ensure_match_cache_table(db.get_bind())
    job = db.scalar(select(Job).where(Job.id == job_id))
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job with ID {job_id} was not found.")
    company_obj = db.get(Company, job.company_id)

    profile = _candidate_profile()
    profile_hash = profile_fingerprint(profile)
    matcher = JobMatcher(candidate_profile=profile)
    cached = load_cached_matches(db, [job], profile_hash)
    if job_id in cached:
        match_data = cached[job_id]
    else:
        match_data = _serialize_match(matcher.match(job))
        save_cached_match(db, job, profile_hash, match_data)
        db.commit()

    description = job.description or ""
    ai_info: dict[str, Any]
    ai_fit: dict[str, Any] | None = None
    if len(description.strip()) < 40:
        ai_info = {"status": "skipped", "error": "The job description is too short for AI analysis."}
    else:
        try:
            provider = get_provider()
        except ValueError as exc:
            provider = None
            ai_info = {"status": "unavailable", "error": str(exc)}
        if provider is not None:
            skills = matcher.candidate_skill_set()
            job_text = job.title + chr(10) + description
            run = run_structured(
                task="candidate_fit",
                prompt_version=FIT_PROMPT_VERSION,
                prompt=build_fit_prompt(
                    title=job.title, company=company_obj.name if company_obj else None, description=description,
                    profile_skills=skills, candidate_years=_candidate_experience_years(), match=match_data,
                ),
                schema=FIT_SCHEMA,
                system=FIT_SYSTEM_PROMPT,
                validate=make_fit_validator(job_text=job_text, profile_skills=skills),
                cache_parts={"job": job_text, "profile": profile_hash},
                session=db,
                use_cache=not refresh,
            )
            ai_fit = run.result
            ai_info = {"status": run.status, "cached": run.cached, "provider": run.provider, "model": run.model,
                       "prompt_version": run.prompt_version, "attempts": run.attempts, "error": run.error}

    return {"job_id": job.id, "fit": merge_fit(ai_fit, match_data), "ai": ai_info}


@app.post("/api/jobs/{job_id}/ai-analysis")
def analyze_job_with_local_ai(
    job_id: int,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Run on-demand LLM extraction beside the deterministic JD analysis.

    This endpoint does not alter the job, candidate profile, match cache, or
    resume. The deterministic analyzer remains the baseline/source of truth.
    """
    job = db.scalar(select(Job).where(Job.id == job_id))
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job with ID {job_id} was not found.")
    company_obj = db.get(Company, job.company_id)
    if company_obj is None:
        raise HTTPException(status_code=500, detail="The job refers to a missing company record.")
    if not job.description or len(job.description.strip()) < 40:
        raise HTTPException(status_code=422, detail="This job does not have enough description text for AI analysis.")

    deterministic = analyze_job_description_rules(
        title=job.title,
        description=job.description,
        location=job.location,
        employment_type=job.employment_type,
    )
    try:
        ai_result = analyze_job_description_with_ollama(
            title=job.title,
            description=job.description,
            location=job.location,
            employment_type=job.employment_type,
            required_years_evidence=deterministic.required_years_min,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except OllamaModelNotFoundError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except OllamaUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except OllamaError as exc:
        logger.exception("Local AI job analysis failed for job %s", job_id)
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    return {
        "job": {
            "id": job.id,
            "title": job.title,
            "company": company_obj.name,
            "location": job.location,
            "source": job.source,
        },
        "provider": "ollama",
        "model": OLLAMA_MODEL,
        "deterministic_analysis": deterministic.to_dict(),
        "ai_analysis": ai_result["insights"],
        "input": {
            "source_characters": ai_result["source_characters"],
            "truncated": ai_result["input_truncated"],
        },
        "grounding_note": ai_result["grounding_note"],
        "persisted": False,
    }


# ---------------------------------------------------------------------
# Resume evidence endpoints
# ---------------------------------------------------------------------

@app.get("/api/evidence/summary")
def evidence_summary() -> dict[str, Any]:
    if not EVIDENCE_STORE_PATH.exists():
        return {
            "status": "not_ready",
            "record_count": 0,
            "verified_count": 0,
            "pending_count": 0,
            "counts_by_category": {},
        }

    data = _load_evidence_store()
    evidence = data.get("evidence", [])

    verified_count = sum(
        1
        for item in evidence
        if item.get("review", {}).get("user_verified") is True
    )

    counts_by_category: dict[str, int] = {}
    for item in evidence:
        category = str(item.get("category", "unknown"))
        counts_by_category[category] = (
            counts_by_category.get(category, 0) + 1
        )

    return {
        "status": "ready",
        "record_count": len(evidence),
        "verified_count": verified_count,
        "pending_count": len(evidence) - verified_count,
        "counts_by_category": dict(sorted(counts_by_category.items())),
        "source_resume": {
            "file": data.get("source_resume", {}).get("file"),
            "sha256": data.get("source_resume", {}).get("sha256"),
        },
    }


class EvidenceReviewRequest(BaseModel):
    evidence_ids: list[str] = Field(min_length=1, max_length=500)
    verified: bool = True


@app.get("/api/evidence/records")
def list_evidence_records(
    review: Literal["pending", "verified", "all"] = Query("pending"),
) -> dict[str, Any]:
    """Your resume's evidence records and whether you have confirmed each one is accurate.

    Only confirmed records can be used in a tailored resume.
    """
    if not EVIDENCE_STORE_PATH.exists():
        return {"items": [], "pending_count": 0, "verified_count": 0}
    records = _load_evidence_store().get("evidence", [])

    def verified(item: dict[str, Any]) -> bool:
        return (item.get("review") or {}).get("user_verified") is True

    chosen = [r for r in records if review == "all" or (verified(r) if review == "verified" else not verified(r))]
    return {
        "items": [
            {
                "evidence_id": r.get("evidence_id"),
                "category": r.get("category"),
                "title": r.get("title"),
                "statement": r.get("statement"),
                "verified": verified(r),
            }
            for r in chosen
        ],
        "pending_count": sum(1 for r in records if not verified(r)),
        "verified_count": sum(1 for r in records if verified(r)),
    }


@app.post("/api/evidence/review")
def review_evidence_records(request: EvidenceReviewRequest) -> dict[str, Any]:
    """Confirm (or withdraw confirmation of) the listed evidence records. Nothing is verified automatically."""
    from app.resume.evidence_store import MasterResumeEvidenceStore

    store = MasterResumeEvidenceStore(EVIDENCE_STORE_PATH)
    known = {item.get("evidence_id") for item in _load_evidence_store().get("evidence", [])}
    missing = [evidence_id for evidence_id in request.evidence_ids if evidence_id not in known]
    if missing:
        raise HTTPException(status_code=404, detail=f"Unknown evidence record(s): {', '.join(missing[:5])}")
    for evidence_id in request.evidence_ids:
        store.set_verified(evidence_id, request.verified, note="Confirmed in the app by you." if request.verified else None)
    return list_evidence_records(review="all")


@app.post("/api/evidence/select")
def select_evidence(
    request: EvidenceSelectionRequest,
) -> dict[str, Any]:
    return _select_evidence(request)


# ---------------------------------------------------------------------
# Resume generation and download
# ---------------------------------------------------------------------

@app.post("/api/resumes/generate", status_code=201)
def generate_resume(
    request: EvidenceSelectionRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    company_name: str | None = None
    if request.job_id is not None:
        linked_job = db.get(Job, request.job_id)
        if linked_job is None:
            raise HTTPException(status_code=404, detail=f"Job with ID {request.job_id} was not found.")
        linked_company = db.get(Company, linked_job.company_id)
        company_name = linked_company.name if linked_company else None

    selection = _select_evidence(request)

    if not selection.get("selected_evidence"):
        raise HTTPException(
            status_code=409,
            detail=(
                "No verified evidence was selected for this job. "
                "Review the evidence queue or select a different job "
                "before generating a resume."
            ),
        )

    store_data = _load_evidence_store()
    selection, store_data = _apply_resume_choices(selection, store_data, request)
    slug = (
        re.sub(r"[^A-Za-z0-9]+", "_", request.job_title).strip("_")[:60]
        or "Job"
    )
    # Seconds alone are not unique: two generations in the same second would share a name, and
    # cleaning up a refused one would delete the other's files. A random suffix prevents that.
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "_" + os.urandom(3).hex()
    filename = f"Tailored_{slug}_{timestamp}.docx"
    pdf_filename = f"Tailored_{slug}_{timestamp}.pdf"

    GENERATED_RESUMES_DIR.mkdir(parents=True, exist_ok=True)
    output_path = GENERATED_RESUMES_DIR / filename
    pdf_output_path = GENERATED_RESUMES_DIR / pdf_filename
    audit_path = output_path.with_suffix(".audit.json")

    try:
        build_tailored_resume(
            selection,
            store_data,
            output_path,
            audit_path=audit_path,
        )
        build_tailored_resume_pdf(
            selection,
            store_data,
            pdf_output_path,
        )
        evaluation = evaluate_generated_resume(
            docx_path=output_path,
            pdf_path=pdf_output_path,
            selection=selection,
            store=store_data,
        )
        # Fail closed: every bullet must be text of a verified, selected evidence record.
        fabrication = fabrication_check(output_path, store_data, selection)
        if not fabrication["ok"]:
            raise FabricationError(
                "the document contains text that is not backed by your verified evidence: "
                + "; ".join(fabrication["violations"][:3])
            )
    except Exception as exc:
        # Do not leave partial or unchecked outputs presented as successful files.
        for generated_path in (output_path, pdf_output_path, audit_path):
            try:
                generated_path.unlink(missing_ok=True)
            except OSError:
                pass
        raise HTTPException(
            status_code=422,
            detail=f"Could not generate and validate the tailored resume: {exc}",
        ) from exc

    report = build_tailoring_report(selection, store_data)
    ResumeVersion.__table__.create(bind=db.get_bind(), checkfirst=True)
    version = ResumeVersion(
        job_id=request.job_id,
        job_title=request.job_title,
        company_name=company_name,
        docx_filename=filename,
        pdf_filename=pdf_filename,
        audit_filename=audit_path.name,
        evidence_count=len(selection["selected_evidence"]),
        report_json=json.dumps(report, ensure_ascii=False),
        evaluation_json=json.dumps(evaluation, ensure_ascii=False, default=str),
        fabrication_json=json.dumps(fabrication, ensure_ascii=False),
    )
    db.add(version)
    db.commit()

    return {
        "status": "created",
        "version_id": version.id,
        "report": report,
        "fabrication_check": fabrication,
        "job_title": request.job_title,
        "resume_filename": filename,
        "resume_path": _relative_display_path(output_path),
        "audit_path": _relative_display_path(audit_path),
        "selected_evidence_count": len(selection["selected_evidence"]),
        "download_url": f"/api/resumes/{filename}/download",
        "pdf_filename": pdf_filename,
        "pdf_download_url": f"/api/resumes/{pdf_filename}/download",
        "evaluation": evaluation,
        "safety": {
            "verified_evidence_required": True,
            "claims_invented": False,
        },
    }


# ---------------------------------------------------------------------
# Cover letters and employer-answer library (verified facts only)
# ---------------------------------------------------------------------

app.include_router(documents_router)


# ---------------------------------------------------------------------
# Analytics, recruiter/referral contacts and interview preparation
# ---------------------------------------------------------------------

app.include_router(crm_router)


def _resume_version_summary(version: ResumeVersion) -> dict[str, Any]:
    evaluation = json.loads(version.evaluation_json or "{}")
    return {
        "id": version.id,
        "job_id": version.job_id,
        "job_title": version.job_title,
        "company_name": version.company_name,
        "created_at": version.created_at.isoformat(),
        "evidence_count": version.evidence_count,
        "readiness_label": evaluation.get("readiness_label"),
        "docx_filename": version.docx_filename,
        "pdf_filename": version.pdf_filename,
        "download_url": f"/api/resumes/{version.docx_filename}/download",
        "pdf_download_url": f"/api/resumes/{version.pdf_filename}/download",
        "files_present": {
            "docx": (GENERATED_RESUMES_DIR / version.docx_filename).is_file(),
            "pdf": (GENERATED_RESUMES_DIR / version.pdf_filename).is_file(),
        },
    }


@app.get("/api/resume-versions")
def list_resume_versions(
    job_id: int | None = Query(None, description="Only versions generated for this job."),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Generated tailored resumes, newest first (the master resume is never listed or changed)."""
    ResumeVersion.__table__.create(bind=db.get_bind(), checkfirst=True)
    statement = select(ResumeVersion).order_by(ResumeVersion.created_at.desc(), ResumeVersion.id.desc()).limit(limit)
    if job_id is not None:
        statement = statement.where(ResumeVersion.job_id == job_id)
    versions = db.scalars(statement).all()
    return {"items": [_resume_version_summary(version) for version in versions], "total": len(versions)}


@app.get("/api/resume-versions/{version_id}")
def get_resume_version(version_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    """One version with its tailoring report, quality checks and no-fabrication result."""
    ResumeVersion.__table__.create(bind=db.get_bind(), checkfirst=True)
    version = db.get(ResumeVersion, version_id)
    if version is None:
        raise HTTPException(status_code=404, detail=f"Resume version {version_id} was not found.")
    return {
        **_resume_version_summary(version),
        "report": json.loads(version.report_json),
        "evaluation": json.loads(version.evaluation_json),
        "fabrication_check": json.loads(version.fabrication_json),
    }


@app.get("/api/resumes/{filename}/download")
def download_resume(filename: str) -> FileResponse:
    suffix = Path(filename).suffix.lower()
    if (
        filename in {".", ".."}
        or Path(filename).name != filename
        or suffix not in {".docx", ".pdf"}
    ):
        raise HTTPException(
            status_code=400,
            detail="Invalid resume filename. Only generated DOCX and PDF files can be downloaded.",
        )

    output_directory = GENERATED_RESUMES_DIR.resolve()
    output_path = (output_directory / filename).resolve()

    if output_path.parent != output_directory:
        raise HTTPException(
            status_code=400,
            detail="Invalid resume path.",
        )

    if not output_path.is_file():
        raise HTTPException(
            status_code=404,
            detail="Generated resume was not found.",
        )

    media_type = (
        "application/pdf"
        if suffix == ".pdf"
        else "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )
    return FileResponse(path=output_path, filename=filename, media_type=media_type)


# ---------------------------------------------------------------------
# Web page files (last, so no API address can be shadowed)
# ---------------------------------------------------------------------

class _LongCachedFiles(StaticFiles):
    """The built files have a fingerprint in their name, so a changed file always has a new name and the
    browser can keep the old one for good instead of asking for it again on every visit."""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        if response.status_code == 200:
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


if (FRONTEND_DIST / "assets").is_dir():
    app.mount("/assets", _LongCachedFiles(directory=FRONTEND_DIST / "assets"), name="frontend-assets")


@app.get("/{filename}", include_in_schema=False, response_model=None)
def frontend_file(filename: str) -> Response:
    """A top-level file of the built page, such as the icon. Nothing else is served from here."""
    target = FRONTEND_DIST / filename
    if _frontend_built() and filename not in {"", ".", ".."} and "/" not in filename and "\\" not in filename and target.is_file():
        return FileResponse(target, headers={"Cache-Control": "public, max-age=86400"})
    raise HTTPException(status_code=404, detail="Not Found")
