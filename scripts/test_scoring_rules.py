"""Scoring rules that once gave a qualified candidate the wrong score. Offline, invented postings.

Run: python -m scripts.test_scoring_rules
"""
from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

from app.profile.candidate_profile import CandidateProfile
from app.resume.evidence_selector import confirmed_skill_names, skill_key
from app.services.apply_check import evaluate
from app.services.jd_analyzer import JobDescriptionAnalyzer
from app.services.job_matcher import JobMatcher

PROFILE = CandidateProfile(
    education=("B.Tech Computer Science",),
    degrees=("BTech",),
    technical_skills=("JavaScript", "React.js", "Python"),
    programming_languages=("JavaScript", "Python"),
    frontend_skills=("React.js",),
    frameworks=("React.js",),
    tools=(),
    concepts=(),
    project_skills=(),
    certifications=(),
    internship_skills=(),
    target_role_families=("software_engineering",),
    target_seniority=("entry",),
    target_locations=("Hyderabad, Telangana, India", "Bengaluru, Karnataka, India"),
    years_of_experience=1.0,
    internship_experience=True,
)


def match(qualifications: str, *, title: str = "Software Engineer", location: str = "Bengaluru, Karnataka, India"):
    job = SimpleNamespace(
        title=title, location=location, employment_type="Full-time",
        description=f"About the role\nHelp us build.\n\nMinimum Qualifications\n{qualifications}\n",
    )
    return JobMatcher(PROFILE).match(job)


def degrees(qualifications: str, title: str = "Software Engineer") -> list[str]:
    text = f"Minimum Qualifications\n{qualifications}\n"
    return JobDescriptionAnalyzer().analyze(title=title, description=text, location="India").required_education


def check(value: bool, message: str) -> None:
    if not value:
        raise AssertionError(message)


def test_degree_alternatives_count_as_the_lowest() -> None:
    for text in ("Bachelor's or Master's degree in Computer Science.", "BS/MS in Computer Science.",
                 "B.E., B.Tech or M.Tech.", "Bachelor’s, Master’s or PhD in a technical field."):
        result = match(f"{text}\nExperience with JavaScript and React.")
        check(result.education_score == result.weights_used["education"], f"A BTech holder qualifies: {text} gave {result.education_score}")
        check(result.score > 35.0, f"A PhD offered as one route must not cap the score: {text}")


def test_a_required_higher_degree_still_counts() -> None:
    check(match("Master's degree in Computer Science.").education_score == 0.0, "Master's only is not met.")
    check(match("PhD degree in Computer Science.").score <= 35.0, "PhD only is capped.")
    check(degrees("Bachelor's degree.", "Software Engineer, PhD") == ["phd"], "A PhD title is compulsory.")


def test_ordinary_words_are_not_degrees() -> None:
    for text in ("You will be joining us. Tell me about it.", "Keep latency under 200 ms.",
                 "Comfortable with MS Office and MS SQL.", "Master new tools quickly."):
        check(degrees(text) == [], f"No degree is asked for: {text} gave {degrees(text)}")
    check(degrees("BE in Computer Science.") == ["bachelor"], "BE is a degree when written as one.")


def test_city_spellings_match() -> None:
    for place in ("Bangalore, India", "IN, KA, Bengaluru", "IN, TS, Hyderabad", "Bangalore, IND", "Remote - India", "Remote"):
        result = match("Experience with JavaScript.", location=place)
        check(result.location_score == result.weights_used["location"], f"{place} is a target place, got {result.location_score}")
    for place in ("Gurugram, Haryana, India", "Remote - United States"):
        check(match("Experience with JavaScript.", location=place).location_score == 0.0, f"{place} is not a target place.")


def test_no_strong_match_without_skills_read() -> None:
    result = match("A curious mind and a love of building things.")
    check(result.recommendation != "strong_match", f"Nothing shows a fit, got {result.score}")
    check(any("No required skills could be read" in item for item in result.concerns), "Say why.")


def test_apply_check_accepts_the_bachelor_route() -> None:
    def degree_warnings(text: str) -> list:
        report = evaluate(title="Software Engineer", description=f"Minimum Qualifications\n{text}\n",
                          location="Bengaluru", evidence_text="JavaScript")
        return [c for c in report.checks if c.kind == "degree"]

    check(not degree_warnings("Bachelor's or Master's degree required."), "BTech meets the Bachelor's route.")
    check(bool(degree_warnings("A Master's degree is required.")), "Master's only is still flagged.")


def test_only_confirmed_statements_back_a_skill() -> None:
    records = [
        {"category": "skill", "title": "React.js", "review": {"status": "verified"}},
        {"category": "skill", "title": "Python", "review": {"status": "pending"}},
    ]
    names = confirmed_skill_names(records)
    check(skill_key("React") in names, "another spelling of a confirmed skill counts")
    check(skill_key("Python") not in names, "a statement not yet confirmed does not count")


def test_level_three_is_held_at_review_under_two_years() -> None:
    entry = match("JavaScript, React, Python and HTML.", title="Software Engineer II")
    higher = match("JavaScript, React, Python and HTML.", title="Software Engineer III")
    check(entry.total_score >= 60, "level II is still an entry-level title")
    check(higher.total_score <= 59 and higher.recommendation == "review", "level III is no higher than Review")
    experienced = JobMatcher(replace(PROFILE, years_of_experience=3.0, target_seniority=("entry", "mid")))
    job = SimpleNamespace(title="Software Engineer III", location="Bengaluru", employment_type="Full-time",
                          description="Minimum Qualifications\nJavaScript, React, Python and HTML.\n")
    check(experienced.match(job).total_score > 59, "with enough years the limit lifts")


def test_one_skill_scores_less_than_several() -> None:
    one = match("Experience with Python.")
    several = match("Experience with Python, JavaScript and React.")
    weights = one.weights_used
    check(one.skills_score < 0.75 * weights["skills"], "a single matched skill cannot take most of the skill points")
    check(any("Only 1 skill " in concern for concern in one.concerns), "the reason is shown")
    check(several.skills_score > one.skills_score, "a fuller match counts for more")


def test_years_asked_in_a_language_are_reported() -> None:
    def requirements(text: str) -> list:
        report = evaluate(title="Software Engineer III", description=f"Minimum Qualifications\n{text}\n",
                          location="Bengaluru", evidence_text="JavaScript and Python projects", years=1.3)
        return [c for c in report.checks if c.kind == "domain_experience"]

    both = requirements("2 years of experience programming in Java, C++ or Python.\n2 years of experience programming in JavaScript or TypeScript.")
    check(len(both) == 2 and all("do not meet" in c.text for c in both), "knowing the language does not make up the years")
    check(not requirements("1 year of experience programming in JavaScript."), "a requirement you meet is not listed")
    route = requirements("2 years of experience with software development or 1 year of experience with an advanced degree in an industry setting.")
    check(not route, "an advanced-degree route is not a skill you are missing")
    worded = requirements("2 years of work experience in React is required.")
    check(worded and "in React," in worded[0].text and "is required" not in worded[0].text, "a trailing 'is required' is left out of the sentence")


def main() -> None:
    tests = [value for name, value in globals().items() if name.startswith("test_")]
    for test in tests:
        test()
        print(f"PASS {test.__name__}")
    print(f"{len(tests)} passed")


if __name__ == "__main__":
    main()
