"""Cover letters and the library of employer answers."""
from __future__ import annotations

from fastapi import APIRouter
import json
import re
from app.applications.answers import QUESTION_KEYS as ANSWER_QUESTION_KEYS, approval_blockers as answer_approval_blockers, classify_question, draft_answer, unresolved_placeholders as unresolved_answer_placeholders
from app.applications.cover_letters import cover_letter_docx, cover_letter_pdf, generate_cover_letter
from app.applications.profile_facts import load_profile_facts
from app.db.models import Company, CoverLetterVersion, EmployerAnswer, Job
from app.services.job_matcher import JobMatcher
from datetime import datetime
from fastapi import Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from typing import Any, Literal
from app.api.deps import get_db

router = APIRouter()


class CoverLetterGenerateRequest(BaseModel):
    job_id: int = Field(gt=0)


class CoverLetterEditRequest(BaseModel):
    body: str = Field(min_length=1, max_length=20000)


class AnswerDraftRequest(BaseModel):
    question: str = Field(min_length=1, max_length=1000)
    question_key: str | None = Field(default=None, description="Skip detection and force a question type.")
    job_id: int | None = Field(default=None, gt=0)
    technology: str | None = Field(default=None, max_length=80)


class AnswerEditRequest(BaseModel):
    answer: str = Field(max_length=5000)


class AnswerApproveRequest(BaseModel):
    confirm: bool = Field(default=False, description="Required for sensitive and company-specific answers.")


def _ensure_document_tables(db: Session) -> None:
    for table in (CoverLetterVersion.__table__, EmployerAnswer.__table__):
        table.create(bind=db.get_bind(), checkfirst=True)


def _job_context(db: Session, job_id: int) -> tuple[Job, str | None, dict[str, Any] | None, list[str]]:
    """Job, its company name, verified-evidence selection (None if unavailable) and required skills."""
    from app.api import main as api

    job = db.get(Job, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job with ID {job_id} was not found.")
    company_obj = db.get(Company, job.company_id)
    company_name = company_obj.name if company_obj else None
    required: list[str] = []
    try:
        required = list(api._serialize_match(JobMatcher(candidate_profile=api._candidate_profile()).match(job)).get("required_skills") or [])
    except Exception:  # noqa: BLE001 - a matcher problem must not block a draft
        required = []
    selection: dict[str, Any] | None = None
    description = job.description or ""
    if len(description.strip()) >= 20:
        try:
            selection = api._select_evidence(api.EvidenceSelectionRequest(
                job_title=job.title, job_description=description[:80000], required_skills=required[:100]))
        except HTTPException:
            selection = None  # evidence store missing: the draft then makes no skill or project claims
    return job, company_name, selection, required


def _cover_letter_dict(version: CoverLetterVersion, *, include_body: bool = True) -> dict[str, Any]:
    data = {
        "id": version.id,
        "job_id": version.job_id,
        "version_no": version.version_no,
        "source": version.source,
        "based_on_version_id": version.based_on_version_id,
        "job_title": version.job_title,
        "company_name": version.company_name,
        "saved_filename": version.saved_filename,
        "created_at": version.created_at.isoformat(),
        "report": json.loads(version.facts_json or "{}"),
    }
    if include_body:
        data["body"] = version.body
    return data


def _next_cover_letter_version(db: Session, job_id: int) -> int:
    return int(db.scalar(select(func.coalesce(func.max(CoverLetterVersion.version_no), 0)).where(CoverLetterVersion.job_id == job_id)) or 0) + 1


@router.post("/api/cover-letters/generate", status_code=201)
def generate_cover_letter_endpoint(request: CoverLetterGenerateRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Draft a cover letter from verified facts only; edit it afterwards (each edit is a new version)."""
    _ensure_document_tables(db)
    job, company_name, selection, required = _job_context(db, request.job_id)
    letter = generate_cover_letter(
        job={"title": job.title, "company": company_name},
        facts=load_profile_facts(db),
        selection=selection,
        required_skills=required,
    )
    version = CoverLetterVersion(
        job_id=job.id, version_no=_next_cover_letter_version(db, job.id), source="template", job_title=job.title,
        company_name=company_name, body=letter["body"],
        facts_json=json.dumps({k: letter[k] for k in ("facts_used", "evidence_used", "not_claimed", "warnings")}, ensure_ascii=False),
    )
    db.add(version)
    db.commit()
    return _cover_letter_dict(version)


@router.get("/api/cover-letters")
def list_cover_letters(job_id: int | None = Query(None), db: Session = Depends(get_db)) -> dict[str, Any]:
    _ensure_document_tables(db)
    statement = select(CoverLetterVersion).order_by(CoverLetterVersion.created_at.desc(), CoverLetterVersion.id.desc()).limit(100)
    if job_id is not None:
        statement = statement.where(CoverLetterVersion.job_id == job_id)
    return {"items": [_cover_letter_dict(v, include_body=False) for v in db.scalars(statement).all()]}


def _get_cover_letter(db: Session, version_id: int) -> CoverLetterVersion:
    _ensure_document_tables(db)
    version = db.get(CoverLetterVersion, version_id)
    if version is None:
        raise HTTPException(status_code=404, detail=f"Cover letter version {version_id} was not found.")
    return version


@router.get("/api/cover-letters/{version_id}")
def get_cover_letter(version_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    return _cover_letter_dict(_get_cover_letter(db, version_id))


@router.post("/api/cover-letters/{version_id}/edit", status_code=201)
def edit_cover_letter(version_id: int, request: CoverLetterEditRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Save the user's edit as a NEW version; earlier versions are kept."""
    base = _get_cover_letter(db, version_id)
    body = request.body.strip()
    if not body:
        raise HTTPException(status_code=422, detail="The cover letter cannot be empty.")
    version = CoverLetterVersion(
        job_id=base.job_id, version_no=_next_cover_letter_version(db, base.job_id), source="user_edit",
        based_on_version_id=base.id, job_title=base.job_title, company_name=base.company_name, body=body,
        facts_json=base.facts_json,
    )
    db.add(version)
    db.commit()
    return _cover_letter_dict(version)


@router.get("/api/cover-letters/{version_id}/download")
def download_cover_letter(version_id: int, format: Literal["docx", "pdf"] = "docx", db: Session = Depends(get_db)) -> Response:
    version = _get_cover_letter(db, version_id)
    title = f"Cover letter - {version.job_title}"
    if format == "pdf":
        content, media = cover_letter_pdf(version.body, title), "application/pdf"
    else:
        content = cover_letter_docx(version.body, title)
        media = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    slug = re.sub(r"[^A-Za-z0-9]+", "_", version.job_title).strip("_")[:50] or "Job"
    return Response(content=content, media_type=media,
                    headers={"Content-Disposition": f'attachment; filename="CoverLetter_{slug}_v{version.version_no}.{format}"'})


@router.post("/api/cover-letters/{version_id}/save-file")
def save_cover_letter_file(version_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Write the DOCX next to the generated resumes so an application can reference it."""
    from app.api import main as api

    version = _get_cover_letter(db, version_id)
    slug = re.sub(r"[^A-Za-z0-9]+", "_", version.job_title).strip("_")[:50] or "Job"
    filename = f"CoverLetter_{slug}_v{version.version_no}_{version.id}.docx"
    api.GENERATED_RESUMES_DIR.mkdir(parents=True, exist_ok=True)
    (api.GENERATED_RESUMES_DIR / filename).write_bytes(cover_letter_docx(version.body, f"Cover letter - {version.job_title}"))
    version.saved_filename = filename
    db.commit()
    return {"filename": filename, "usable_as_application_cover_letter": True}


def _answer_dict(answer: EmployerAnswer) -> dict[str, Any]:
    return {
        "id": answer.id, "question_key": answer.question_key, "question": answer.question, "answer": answer.answer,
        "status": answer.status, "sensitive": answer.sensitive, "company_specific": answer.company_specific,
        "job_id": answer.job_id, "company_name": answer.company_name, "facts_used": json.loads(answer.facts_used or "[]"),
        "message": answer.message, "approved_at": answer.approved_at.isoformat() if answer.approved_at else None,
        "created_at": answer.created_at.isoformat(), "updated_at": answer.updated_at.isoformat(),
    }


def _get_answer(db: Session, answer_id: int) -> EmployerAnswer:
    _ensure_document_tables(db)
    answer = db.get(EmployerAnswer, answer_id)
    if answer is None:
        raise HTTPException(status_code=404, detail=f"Answer {answer_id} was not found.")
    return answer


@router.post("/api/answers/draft", status_code=201)
def draft_employer_answer(request: AnswerDraftRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Draft an answer from verified facts. Missing facts are reported, never invented."""
    from app.api import main as api

    _ensure_document_tables(db)
    key = request.question_key or classify_question(request.question)
    if key not in ANSWER_QUESTION_KEYS:
        raise HTTPException(status_code=422, detail=f"question_key must be one of: {', '.join(ANSWER_QUESTION_KEYS)}.")
    job_info: dict[str, Any] | None = None
    selection: dict[str, Any] | None = None
    company_name: str | None = None
    if request.job_id is not None:
        job, company_name, selection, _ = _job_context(db, request.job_id)
        job_info = {"title": job.title, "company": company_name}
    try:
        evidence = [r for r in api._load_evidence_store().get("evidence", []) if (r.get("review") or {}).get("user_verified") is True]
    except HTTPException:
        evidence = []
    matched = list(((selection or {}).get("coverage") or {}).get("verified_covered") or [])
    draft = draft_answer(key, facts=load_profile_facts(db), job=job_info, evidence=evidence,
                         technology=request.technology, matched_skills=matched)
    now = datetime.utcnow()
    row = EmployerAnswer(
        question_key=key, question=request.question.strip(), answer=draft["answer"], status=draft["status"],
        sensitive=draft["sensitive"], company_specific=draft["company_specific"], job_id=request.job_id,
        company_name=company_name, facts_used=json.dumps(draft["facts_used"]), message=draft["message"],
        created_at=now, updated_at=now,
    )
    db.add(row)
    db.commit()
    return _answer_dict(row)


@router.get("/api/answers")
def list_employer_answers(
    status: Literal["needs_input", "draft", "approved"] | None = None,
    question_key: str | None = None,
    job_id: int | None = None,
    reusable: bool = Query(False, description="Only approved answers that are not tied to one job."),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    _ensure_document_tables(db)
    statement = select(EmployerAnswer).order_by(EmployerAnswer.updated_at.desc(), EmployerAnswer.id.desc()).limit(200)
    if reusable:
        statement = statement.where(EmployerAnswer.status == "approved", EmployerAnswer.job_id.is_(None))
    if status:
        statement = statement.where(EmployerAnswer.status == status)
    if question_key:
        statement = statement.where(EmployerAnswer.question_key == question_key)
    if job_id is not None:
        statement = statement.where(EmployerAnswer.job_id == job_id)
    return {"items": [_answer_dict(a) for a in db.scalars(statement).all()]}


@router.patch("/api/answers/{answer_id}")
def edit_employer_answer(answer_id: int, request: AnswerEditRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Edit the text. Any edit withdraws a previous approval; approve again afterwards."""
    answer = _get_answer(db, answer_id)
    answer.answer = request.answer.strip()
    answer.status = "needs_input" if (not answer.answer or unresolved_answer_placeholders(answer.answer)) else "draft"
    answer.approved_at = None
    answer.updated_at = datetime.utcnow()
    db.commit()
    return _answer_dict(answer)


@router.post("/api/answers/{answer_id}/approve")
def approve_employer_answer(answer_id: int, request: AnswerApproveRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    answer = _get_answer(db, answer_id)
    blockers = answer_approval_blockers(answer=answer.answer, sensitive=answer.sensitive,
                                        company_specific=answer.company_specific, confirm=request.confirm)
    if blockers:
        raise HTTPException(status_code=409, detail=" ".join(blockers))
    answer.status = "approved"
    answer.approved_at = datetime.utcnow()
    answer.updated_at = answer.approved_at
    db.commit()
    return _answer_dict(answer)


@router.delete("/api/answers/{answer_id}", status_code=204)
def delete_employer_answer(answer_id: int, db: Session = Depends(get_db)) -> None:
    db.delete(_get_answer(db, answer_id))
    db.commit()
