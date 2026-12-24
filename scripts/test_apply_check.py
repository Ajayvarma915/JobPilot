"""'Can I really apply?': each rule, on made-up postings (no network, no database, no personal data)."""
from __future__ import annotations

import os
from datetime import date

from app.services import apply_check as ac

TODAY = date(2026, 12, 22)  # 460 days after 2025-09-18, which is 1.3 years
EVIDENCE = "built react and node js apps with java python sql firebase rest api unit testing git data structures"


def check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def run(description: str, title: str = "Software Engineer", location: str = "Bengaluru, India", evidence: str = EVIDENCE, **extra):
    return ac.evaluate(title=title, description=description, location=location, evidence_text=evidence, today=TODAY, **extra)


def kinds(result, level=None):
    return {c.kind for c in result.checks if level is None or c.level == level}


def test_your_experience_is_counted_from_your_start_date() -> None:
    os.environ["JOBPILOT_EXPERIENCE_STARTED"] = "2025-09-18"  # a fixed date, whoever runs the test
    check(ac.years_of_experience(TODAY) == 1.3, f"1.3 years expected, got {ac.years_of_experience(TODAY)}")
    check(ac.years_of_experience(date(2025, 1, 1)) == 0.0, "never negative")


def test_an_entry_level_job_is_a_good_fit() -> None:
    result = run("Minimum qualifications: 1 year of experience building web services. Work with Java and React.")
    check(result.verdict == ac.GOOD, f"{result.verdict} {[c.text for c in result.checks]}")


def test_too_many_years_makes_it_unlikely_and_one_more_year_is_a_stretch() -> None:
    far = run("Minimum qualifications: 4 years of software development experience.")
    check(far.verdict == ac.UNLIKELY and "experience" in kinds(far, ac.BLOCK), "4 years against 1.2 is out of reach")
    near = run("Minimum qualifications: 2 years of software development experience.")
    check(near.verdict == ac.STRETCH, f"2 years against 1.2 is a stretch: {near.verdict}")


def test_a_domain_you_have_no_evidence_for_is_flagged_with_the_quote() -> None:
    posting = ("Minimum qualifications: Bachelor's degree or equivalent practical experience. "
               "1 year of experience in security or privacy software development. Experience coding in Java.")
    result = run(posting)
    domain = [c for c in result.checks if c.kind == "domain_experience"]
    check(domain and domain[0].level == ac.BLOCK, f"flagged as a minimum: {[(c.kind, c.level) for c in result.checks]}")
    check("security" in domain[0].text.lower() and "security or privacy" in domain[0].quote.lower(), "names the thing and quotes the posting")
    check(result.verdict == ac.UNLIKELY, "so the verdict is unlikely")


def test_the_real_google_security_wording_is_caught() -> None:
    posting = ("Minimum Qualifications\nBachelor's degree or equivalent practical experience.\n"
               "1 year of experience with software development in one or more programming languages (e.g., Python, C, C++, Java, JavaScript).\n"
               "1 year of experience with data structures and algorithms.\n"
               "1 year of experience building software for data privacy or security (e.g., identity and access management).\n\n"
               "Preferred Qualifications\nMaster's degree or PhD in Computer Science.\n")
    result = run(posting, title="Software Engineer, Security/Privacy")
    domain = [c for c in result.checks if c.kind == "domain_experience"]
    check(len(domain) == 1 and domain[0].level == ac.BLOCK, f"only the security line is flagged: {[(c.kind, c.text[:60]) for c in result.checks]}")
    check(result.verdict == ac.UNLIKELY, "so it is unlikely, although it asks only 1 year")


def test_a_domain_you_do_have_is_fine_and_a_preferred_one_is_ignored() -> None:
    have = run("Minimum qualifications: 1 year of experience with React and Node.js.")
    check("domain_experience" not in kinds(have), "React is in your evidence")
    preferred = run("Minimum qualifications: 1 year of experience in Java.\nPreferred qualifications: 3 years of experience in machine learning.")
    check("domain_experience" not in kinds(preferred), "a preferred list is not a requirement")


def test_without_evidence_nothing_is_guessed() -> None:
    result = run("Minimum qualifications: 1 year of experience in security software.", evidence="")
    check("domain_experience" not in kinds(result), "no evidence to compare, so no claim is made")


def test_work_rights_language_degree_and_place_rules() -> None:
    check(run("Minimum qualifications: 1 year of experience. Active security clearance required.").verdict == ac.UNLIKELY, "clearance")
    check(run("Minimum qualifications: 1 year of experience. Must be authorized to work in the United States.").verdict == ac.UNLIKELY, "US work rights")
    check(run("Minimum qualifications: 1 year of experience. Business fluency in Japanese.").verdict == ac.UNLIKELY, "another language")
    check(run("Minimum qualifications: Master's degree is required. 1 year of experience.").verdict == ac.STRETCH, "a required Master's is a stretch")
    check(run("Minimum qualifications: PhD in Computer Science.").verdict == ac.UNLIKELY, "a required PhD")
    check(run("Minimum qualifications: 1 year of experience.", location="Toronto, Canada").verdict == ac.UNLIKELY, "outside India and not remote")
    check(run("Minimum qualifications: 1 year of experience.", location="Remote").verdict == ac.GOOD, "remote is fine")


def test_missing_skills_are_reported() -> None:
    result = run("Minimum qualifications: 1 year of experience.", missing_required=["Go", "Linux", "Kafka"], required_total=4)
    check("skills" in kinds(result, ac.WARN) and result.verdict == ac.STRETCH, "3 of 4 missing is a stretch")


def test_covering_none_of_the_required_skills_is_a_warning_even_when_there_is_one() -> None:
    result = run("Minimum qualifications: 1 year of experience.", missing_required=["Kotlin"], required_total=1)
    check("skills" in kinds(result, ac.WARN), "0 of 1 is not a green tick")
    covered = run("Minimum qualifications: 1 year of experience.", missing_required=[], required_total=2)
    check("skills" in kinds(covered, ac.OK) and covered.verdict == ac.GOOD, "all covered is fine")


def test_an_unstated_experience_requirement_alone_is_not_a_stretch() -> None:
    result = run("Build backend services in Python with a friendly team.")
    check(result.verdict == ac.GOOD, f"{result.verdict}")
    check(any(c.kind == "experience" and "does not say" in c.text for c in result.checks), "but it still says so")


TESTS = [(name.replace("test_", "").replace("_", " "), fn) for name, fn in sorted(globals().items()) if name.startswith("test_")]

if __name__ == "__main__":
    failed = 0
    for name, fn in TESTS:
        try:
            fn()
            print(f"PASS - {name}")
        except Exception as exc:
            failed += 1
            print(f"FAIL - {name}: {type(exc).__name__}: {exc}")
    print(f"\nUnit tests: {len(TESTS) - failed} passed, {failed} failed")
    raise SystemExit(1 if failed else 0)
