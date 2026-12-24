"""'Can I really apply?': an honest, explainable check of one job against what you actually have.

The match score says how well a job fits in general. This says whether you could realistically be hired for it,
and why not, in plain words, from the things a posting states as hard requirements:

  * years of experience, compared with yours (counted from the date your first job began)
  * "N years of experience in <something>" where nothing in your confirmed resume evidence mentions that something
  * security clearance or citizenship rules, and language you must speak fluently
  * a Master's or PhD that is required rather than preferred
  * an on-site job outside India

Every line is a deterministic rule over the posting text (no AI is asked), so each result can be checked by reading
the quoted wording. Nothing here hides a job; it only tells you what you are walking into before you spend time on it.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Iterable

from app.profile.candidate_profile import experience_started
from app.services.target_role_policy import (
    _minimum_qualification_text,
    _without_preferred,
    required_experience_years,
    requires_phd,
    _BACHELOR_ROUTE_RE,
)

# The day your first full-time job began. Experience is counted from it, so the figure stays right without editing.

GOOD, STRETCH, UNLIKELY = "good_fit", "stretch", "unlikely"
OK, WARN, BLOCK = "ok", "warn", "block"

HEADLINES = {
    GOOD: "Looks realistic: nothing in the posting rules you out.",
    STRETCH: "A stretch: possible, but check the points below first.",
    UNLIKELY: "Unlikely: the posting asks for something you do not have.",
}


@dataclass(frozen=True)
class Check:
    kind: str
    level: str  # ok / warn / block
    text: str
    quote: str = ""


@dataclass
class ApplyCheck:
    verdict: str
    headline: str
    checks: list[Check] = field(default_factory=list)
    your_years: float = 0.0

    def as_dict(self) -> dict[str, Any]:
        return {
            "verdict": self.verdict,
            "headline": self.headline,
            "your_years": self.your_years,
            "checks": [{"kind": c.kind, "level": c.level, "text": c.text, "quote": c.quote} for c in self.checks],
        }


def years_of_experience(today: date | None = None) -> float:
    """Years since your first job began, to one decimal place."""
    started = experience_started()
    if started is None:
        return 0.0
    days = ((today or date.today()) - started).days
    return round(max(days, 0) / 365.25, 1)


def _quote(text: str, match: re.Match[str], width: int = 70) -> str:
    start, end = max(match.start() - width // 2, 0), min(match.end() + width, len(text))
    snippet = re.sub(r"\s+", " ", text[start:end]).strip()
    return ("..." if start else "") + snippet + ("..." if end < len(text) else "")


# --- the individual rules -----------------------------------------------------------------------------------------

_YEARS_IN_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*\+?\s*(?:-\s*\d+\s*)?(?:years?|yrs?)\s+(?:of\s+)?(?:hands[- ]on\s+|professional\s+|relevant\s+|industry\s+|work\s+|recent\s+)*"
    r"experience\s+(?:(?:programming|coding|developing|writing\s+code)\s+(?:in|with|using)|in|with|using|of|building|developing|working\s+with|working\s+in)\s+([^.;\n]{3,90})",
    re.IGNORECASE,
)
_GENERIC_WORDS = {
    "software", "development", "developing", "engineering", "engineer", "engineers", "programming", "coding", "related", "field", "fields",
    "technical", "computer", "science", "sciences", "code", "systems", "system", "applications", "application", "languages", "language",
    "tools", "tool", "using", "industry", "professional", "relevant", "similar", "other", "equivalent", "practical", "strong", "good",
    "building", "design", "designing", "designed", "preferred", "least", "more", "with", "that", "this", "from", "have", "their", "your",
    "such", "including", "environment", "environments", "team", "teams", "plus", "years", "year", "experience", "working", "work", "based",
    "data", "solutions", "products", "product", "services", "service", "projects", "project", "technologies", "technology", "knowledge",
    "advanced", "degree", "setting", "bachelor", "master",
}
# Names too short for the word rule below, but specific enough to matter.
_SHORT_TECH_RE = re.compile(r"(?<![a-z0-9+#])(c\+\+|c#|sql|aws|ios)(?![a-z0-9+#])")
# "2 years of X or 1 year with an advanced degree": the second half is another route, not part of X.
# Also drops a trailing "is required", which reads oddly inside our own sentence.
_OTHER_ROUTE_RE = re.compile(r"\s+(?:or\s+\d+(?:\.\d+)?\s*\+?\s*(?:years?|yrs?)\b|(?:is|are)\s+(?:required|mandatory|needed|essential|a\s+must)\b).*", re.IGNORECASE)


def _key_terms(phrase: str) -> list[str]:
    words = re.findall(r"[A-Za-z][A-Za-z+#.]{2,}", phrase.lower())
    terms = [w.strip(".") for w in words if w.strip(".") not in _GENERIC_WORDS and len(w.strip(".")) >= 4]
    return terms + [name for name in _SHORT_TECH_RE.findall(phrase.lower()) if name not in terms]


def _in_corpus(term: str, corpus: str) -> bool:
    stem = term[:5] if len(term) > 5 else term
    return stem in corpus


def years_check(title: str, description: str, yours: float) -> Check:
    asked = required_experience_years(title, description)
    if asked is None:
        return Check("experience", WARN, "The posting does not say how many years of experience it wants, so ask yourself whether it reads as entry level.")
    if asked <= yours + 0.25:
        return Check("experience", OK, f"It asks for {asked:g} year{'s' if asked != 1 else ''}; you have {yours:g}.")
    if asked <= yours + 1.0:
        return Check("experience", WARN, f"It asks for {asked:g} years; you have {yours:g}. Close, but they may pass on you.")
    return Check("experience", BLOCK, f"It asks for {asked:g} years; you have {yours:g}.")


def domain_experience_checks(description: str, evidence_text: str, yours: float | None = None) -> list[Check]:
    """'N years of experience in X' where nothing in your confirmed evidence mentions X, or where N is more
    than all the years you have (mentioning X does not make up the time)."""
    minimum_text, found_section = _minimum_qualification_text(description)
    corpus = (evidence_text or "").lower()
    results: list[Check] = []
    seen: set[str] = set()
    for match in _YEARS_IN_RE.finditer(_without_preferred(description or "")):  # a "preferred" list is not a requirement
        phrase = _OTHER_ROUTE_RE.sub("", match.group(2)).strip()
        terms = _key_terms(phrase)
        if not terms:
            continue
        asked = float(match.group(1))
        short = yours is not None and asked > yours + 0.25
        unmentioned = bool(corpus) and not any(_in_corpus(term, corpus) for term in terms)
        if not (unmentioned or short):
            continue
        key = " ".join(terms)
        if key in seen:
            continue
        seen.add(key)
        in_minimum = bool(found_section) and match.group(0) in (minimum_text or "")
        required = _OTHER_ROUTE_RE.sub("", match.group(0)).rstrip(", ")
        if unmentioned:
            level = BLOCK if in_minimum else WARN
            text = f"It asks for {required}, and nothing in your confirmed resume evidence mentions {', '.join(terms[:3])}."
        else:
            level = BLOCK if in_minimum and asked > yours + 1.0 else WARN
            text = f"It asks for {required}. You have {yours:g} years in total, so you do not meet this one."
        results.append(Check(
            "domain_experience", level,
            text + (" This is listed under the minimum qualifications." if in_minimum else ""),
            _quote(_without_preferred(description or ""), match),
        ))
    return results[:3]


_CLEARANCE_RE = re.compile(
    r"(security clearance|secret clearance|top secret|ts/sci|u\.?s\.? citizen(?:ship)?|must be a citizen|citizenship (?:is )?required|"
    r"authori[sz]ed to work in the (?:u\.?s\.?|united states|uk|united kingdom|canada|eu|european union)|"
    r"(?:right|eligib\w+) to work in the (?:u\.?s\.?|united states|uk|united kingdom|canada|eu)|"
    r"no (?:visa )?sponsorship (?:is )?(?:available|provided|offered))",
    re.IGNORECASE,
)
_LANGUAGE_RE = re.compile(
    r"((?:business|professional|native|fluent|fluency|proficien\w*)[^.\n]{0,25}\b(?:japanese|german|french|spanish|mandarin|chinese|korean|portuguese|arabic|italian|dutch|russian|hebrew)\b"
    r"|\b(?:japanese|german|french|spanish|mandarin|chinese|korean|portuguese|arabic|italian|dutch|russian|hebrew)\b[^.\n]{0,20}(?:fluency|fluent|proficiency|native))",
    re.IGNORECASE,
)
_MASTERS_RE = re.compile(r"(master'?s?(?: degree)?|m\.?s\.?c?\.?|m\.?tech)\b[^.\n]{0,40}\b(required|must|mandatory|minimum)|\b(required|minimum)\b[^.\n]{0,40}master'?s?", re.IGNORECASE)
_ONSITE_RE = re.compile(r"\b(on[- ]?site|in[- ]office|in[- ]person|relocat\w+)\b", re.IGNORECASE)


def location_check(location: str, description: str) -> Check | None:
    where = (location or "").lower()
    india = any(word in where for word in ("india", "bengaluru", "bangalore", "hyderabad", "pune", "chennai", "mumbai", "delhi", "gurgaon", "gurugram", "noida", "kolkata", "remote"))
    if not where.strip() or india:
        return None
    return Check("location", BLOCK, f"The job is located in {location}, outside India, and it is not marked remote.")


def evaluate(
    *,
    title: str,
    description: str,
    location: str = "",
    evidence_text: str = "",
    missing_required: Iterable[str] = (),
    required_total: int = 0,
    years: float | None = None,
    today: date | None = None,
) -> ApplyCheck:
    """`years` is your experience; the app passes its own figure so there is one source of truth."""
    yours = years if years is not None else years_of_experience(today)
    text = description or ""
    checks: list[Check] = [years_check(title, text, yours)]
    checks.extend(domain_experience_checks(text, evidence_text, yours))

    clearance = _CLEARANCE_RE.search(text)
    if clearance:
        checks.append(Check("work_rights", BLOCK, "It mentions a clearance, citizenship or work-authorisation rule that most likely does not cover you.", _quote(text, clearance)))
    language = _LANGUAGE_RE.search(text)
    if language:
        checks.append(Check("language", BLOCK, "It asks for fluency in another language.", _quote(text, language)))
    minimum_text, found = _minimum_qualification_text(text)
    masters = _MASTERS_RE.search(minimum_text if found else "")
    if requires_phd(text):
        checks.append(Check("degree", BLOCK, "It requires a PhD."))
    elif masters and not _BACHELOR_ROUTE_RE.search(minimum_text):
        checks.append(Check("degree", WARN, "It asks for a Master's degree, with no Bachelor's route mentioned.", _quote(minimum_text, masters)))
    place = location_check(location, text)
    if place:
        checks.append(place)
    elif _ONSITE_RE.search(text) and "remote" in (location or "").lower():
        checks.append(Check("location", WARN, "It is listed as remote but the text also mentions on-site or relocation."))

    missing = [item for item in missing_required if item]
    if required_total and (len(missing) >= max(2, (required_total + 1) // 2) or len(missing) >= required_total):
        checks.append(Check("skills", WARN, f"You are missing {len(missing)} of {required_total} required skills: {', '.join(missing[:5])}."))
    elif required_total:
        checks.append(Check("skills", OK, f"You cover {required_total - len(missing)} of {required_total} required skills."))

    levels = {check.level for check in checks}
    verdict = UNLIKELY if BLOCK in levels else STRETCH if WARN in levels else GOOD
    # An unstated experience requirement alone must not turn a good job into a stretch.
    if verdict == STRETCH and all(c.level == OK or (c.kind == "experience" and "does not say" in c.text) for c in checks):
        verdict = GOOD
    return ApplyCheck(verdict, HEADLINES[verdict], checks, yours)
