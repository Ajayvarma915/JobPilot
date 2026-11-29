from __future__ import annotations

from unittest.mock import patch

from app.collectors.ashby import AshbyCollector
from app.collectors.greenhouse import GreenhouseCollector
from app.collectors.lever import LeverCollector
from app.collectors.oracle_hcm import OracleHCMCollector
from app.collectors.smartrecruiters import SmartRecruitersCollector
from app.collectors.workday import WorkdayCollector
from app.services.target_role_policy import is_india_or_remote_eligible


class FakeResponse:
    def __init__(self, payload: object) -> None:
        self.payload = payload

    def raise_for_status(self) -> None:
        return None

    def json(self) -> object:
        return self.payload


def check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def test_greenhouse_normalization() -> None:
    payload = {
        "jobs": [
            {
                "id": 12345,
                "title": "Software Engineer",
                "absolute_url": (
                    "https://boards.greenhouse.io/example/jobs/12345"
                ),
                "location": {"name": "Bengaluru, India"},
                "offices": [
                    {
                        "name": "Hyderabad Office",
                        "location": "Hyderabad, India",
                    }
                ],
                "content": (
                    "&lt;p&gt;Build APIs.&lt;/p&gt;"
                    "&lt;ul&gt;&lt;li&gt;Write tests.&lt;/li&gt;&lt;/ul&gt;"
                ),
            },
            {
                "id": 12345,
                "title": "Duplicate result",
                "absolute_url": (
                    "https://boards.greenhouse.io/example/jobs/12345"
                ),
                "location": {"name": "Bengaluru, India"},
                "content": "Duplicate.",
            },
        ]
    }

    collector = GreenhouseCollector(
        board_token="example",
        company_name="Example Inc",
        website="https://example.com",
        careers_url="https://example.com/careers",
    )

    with patch.object(
        collector.session,
        "get",
        return_value=FakeResponse(payload),
    ):
        jobs = collector.collect()

    check(len(jobs) == 1, "Greenhouse duplicate jobs were not removed.")

    job = jobs[0]

    check(
        job["external_id"] == "12345",
        "Greenhouse ID was not normalized.",
    )
    check(
        job["company"] == "Example Inc",
        "Greenhouse company mismatch.",
    )
    check(
        job["source"] == "greenhouse:example",
        "Board-specific source is missing.",
    )
    check(
        job["location"] == [
            "Bengaluru, India",
            "Hyderabad, India",
        ],
        "Greenhouse office locations were not retained.",
    )
    check(
        "Build APIs." in job["description"],
        "Greenhouse HTML content was not parsed.",
    )
    check(
        "Write tests." in job["description"],
        "Greenhouse list content was not parsed.",
    )


def test_lever_normalization() -> None:
    payload = [
        {
            "id": "posting-123",
            "text": "Backend Engineer",
            "hostedUrl": (
                "https://jobs.lever.co/example/posting-123"
            ),
            "applyUrl": (
                "https://jobs.lever.co/example/posting-123/apply"
            ),
            "categories": {
                "location": "Hyderabad, India",
                "commitment": "Full-time",
                "team": "Engineering",
            },
            "workplaceType": "onsite",
            "description": (
                "&lt;p&gt;Build reliable services.&lt;/p&gt;"
            ),
            "lists": [
                {
                    "text": "Requirements",
                    "content": (
                        "&lt;ul&gt;&lt;li&gt;Know Python.&lt;/li&gt;&lt;/ul&gt;"
                    ),
                }
            ],
        },
        {
            "id": "posting-123",
            "text": "Duplicate",
            "hostedUrl": (
                "https://jobs.lever.co/example/posting-123"
            ),
        },
    ]

    collector = LeverCollector(
        site="example",
        company_name="Example Inc",
    )

    with patch.object(
        collector.session,
        "get",
        return_value=FakeResponse(payload),
    ):
        jobs = collector.collect()

    check(len(jobs) == 1, "Lever duplicate jobs were not removed.")

    job = jobs[0]

    check(
        job["external_id"] == "posting-123",
        "Lever ID was not normalized.",
    )
    check(
        job["company"] == "Example Inc",
        "Lever company mismatch.",
    )
    check(
        job["source"] == "lever:global:example",
        "Site-specific source is missing.",
    )
    check(
        job["location"] == ["Hyderabad, India"],
        "Lever location is missing.",
    )
    check(
        job["employment_type"] == "Full-time",
        "Lever commitment was not mapped.",
    )
    check(
        "Build reliable services." in job["description"],
        "Lever description is missing.",
    )
    check(
        "Know Python." in job["description"],
        "Lever list content is missing.",
    )


def test_workday_filter_and_page_limit() -> None:
    """Regression: NVIDIA's board is far larger than the page limit, so collection stopped at 500 silently."""

    def collector_for(**kwargs: object) -> tuple[WorkdayCollector, list[dict]]:
        collector = WorkdayCollector("example", "Careers", "Example Inc", host="example.wd1.myworkdayjobs.com",
                                     page_size=2, fetch_details=False, **kwargs)
        sent: list[dict] = []

        def post(url: str, json: dict, timeout: int) -> FakeResponse:
            sent.append(json)
            offset = json["offset"]
            return FakeResponse({"total": 5 if offset == 0 else 0, "jobPostings": [
                {"title": f"Software Engineer {n}", "externalPath": f"/job/{n}", "locationsText": "Bengaluru, India"}
                for n in range(offset, min(offset + 2, 5))]})

        collector.session.post = post  # type: ignore[method-assign]
        return collector, sent

    facets = {"locationHierarchy1": ["india-id"]}
    complete, sent = collector_for(max_pages=3, applied_facets=facets)
    jobs = complete.collect()
    check(len(jobs) == 5 and jobs.partial_note is None, f"all five read: {len(jobs)}, {jobs.partial_note}")
    check(all(body["appliedFacets"] == facets for body in sent), "the site's filter is sent with every page")

    capped, _ = collector_for(max_pages=2)
    jobs = capped.collect()
    check(len(jobs) == 4 and "4 of 5" in str(jobs.partial_note), f"hitting the limit is reported: {jobs.partial_note}")


def test_workday_picks_matching_offices_each_run() -> None:
    collector = WorkdayCollector("example", "Careers", "Example Inc", host="example.wd1.myworkdayjobs.com", fetch_details=False,
                                 facet_match={"parameter": "locations", "pattern": r"\b(?:india|bengaluru|pune)\b"})
    offices = [{"id": "a", "descriptor": "Pune, India"}, {"id": "b", "descriptor": "Indianapolis, Indiana"},
               {"id": "c", "descriptor": "India - Bangalore"}, {"id": "d", "descriptor": "Dublin, Ireland"}]
    facets = [{"facetParameter": "jobFamilyGroup", "values": [{"id": "x", "descriptor": "India Sales"}]},
              {"facetParameter": "locationMainGroup", "values": [{"facetParameter": "locations", "values": offices}]}]
    sent: list[dict] = []

    def post(url: str, json: dict, timeout: int) -> FakeResponse:
        sent.append(json["appliedFacets"])
        return FakeResponse({"total": 0, "facets": facets, "jobPostings": []})

    collector.session.post = post  # type: ignore[method-assign]
    collector.collect()
    check(sent == [{}, {"locations": ["a", "c"]}], f"only the matching offices of that filter are asked for: {sent}")

    offices[:] = [{"id": "d", "descriptor": "Dublin, Ireland"}]
    try:
        collector.collect()
    except ValueError as exc:
        check("no 'locations' filter value" in str(exc), str(exc))
    else:
        raise AssertionError("no matching office must fail loudly, not read every country")


def test_smartrecruiters_links_to_the_page_a_person_can_open() -> None:
    """Regression: the job link was the posting's JSON data address."""
    job = SmartRecruitersCollector("ExampleCo", "Example Inc")._normalise(
        {"id": "744000000001", "name": "Software Engineer", "ref": "https://api.smartrecruiters.com/v1/companies/ExampleCo/postings/744000000001"})
    check(job is not None and job["url"] == "https://jobs.smartrecruiters.com/ExampleCo/744000000001", str(job and job["url"]))


def test_ashby_hybrid_office_abroad_is_not_remote() -> None:
    """Regression: hybrid jobs in Berlin and Zurich are flagged isRemote, so they passed the India rule."""
    collector = AshbyCollector("example", "Example Inc")

    def normalise(**fields: object) -> dict:
        return collector._normalise({"id": "1", "title": "Software Engineer", "jobUrl": "https://jobs.ashbyhq.com/example/1", **fields})

    berlin = normalise(location="DE-Berlin-Trion Building", isRemote=True, workplaceType="Hybrid",
                       address={"postalAddress": {"addressCountry": "Germany"}})
    check(berlin["workplace_type"] is None and berlin["location"] == ["DE-Berlin-Trion Building, Germany"], str(berlin["location"]))
    check(not is_india_or_remote_eligible(berlin)[0], str(is_india_or_remote_eligible(berlin)))
    pune = normalise(location="IN-Pune-Tower", isRemote=True, workplaceType="Hybrid", address={"postalAddress": {"addressCountry": "India"}})
    check(is_india_or_remote_eligible(pune) == (True, "india_location"), str(is_india_or_remote_eligible(pune)))
    check(normalise(location="Remote", isRemote=True, workplaceType="Remote")["workplace_type"] == "remote", "truly remote stays remote")
    check(normalise(location="Remote", isRemote=True)["workplace_type"] == "remote", "without a stated type, isRemote is used")


def test_oracle_summary_line_does_not_replace_the_full_description() -> None:
    """Regression: a one-line teaser counted as the description, so requirements were never fetched."""
    collector = OracleHCMCollector("https://example.fa.oraclecloud.com", "CX_1", "Example Inc", fetch_details=True)
    listing = {"items": [{"requisitionList": [{"Id": "7", "Title": "Software Developer", "ShortDescriptionStr": "Join our team.",
                                                "PrimaryLocation": "India", "PrimaryLocationCountry": "IN"}]}]}
    detail = {"items": [{"ExternalDescriptionStr": "<p>Build services.</p>", "ExternalQualificationsStr": "<p>3+ years of experience.</p>"}]}
    answers = iter([listing, detail])
    with patch.object(collector.session, "get", side_effect=lambda *a, **k: FakeResponse(next(answers))):
        jobs = collector.collect()
    check("3+ years of experience." in jobs[0]["description"], jobs[0]["description"])

    answers = iter([listing, {"items": [{}]}])
    with patch.object(collector.session, "get", side_effect=lambda *a, **k: FakeResponse(next(answers))):
        jobs = collector.collect()
    check(jobs[0]["description"] == "Join our team.", "an empty detail keeps the summary")


def main() -> int:
    tests = [
        (
            "Greenhouse mapping, multi-location, HTML and deduplication",
            test_greenhouse_normalization,
        ),
        (
            "Lever mapping, description, metadata and deduplication",
            test_lever_normalization,
        ),
        (
            "Workday sends the site filter and reports a cut-off collection",
            test_workday_filter_and_page_limit,
        ),
        (
            "Workday picks the matching offices on each run",
            test_workday_picks_matching_offices_each_run,
        ),
        (
            "SmartRecruiters links to the page a person can open",
            test_smartrecruiters_links_to_the_page_a_person_can_open,
        ),
        (
            "An Ashby hybrid office abroad is not treated as remote",
            test_ashby_hybrid_office_abroad_is_not_remote,
        ),
        (
            "An Oracle summary line does not replace the full description",
            test_oracle_summary_line_does_not_replace_the_full_description,
        ),
    ]

    print("=" * 72)
    print("JobPilot Multi-Source Collector Tests")
    print("=" * 72)

    passed = 0
    failed = 0

    for index, (name, test) in enumerate(tests, start=1):
        try:
            test()
            passed += 1
            print(f"Test {index}: PASS - {name}")
        except Exception as exc:
            failed += 1
            print(
                f"Test {index}: FAIL - {name}\n"
                f"  {type(exc).__name__}: {exc}"
            )

    print(f"\nUnit tests: {passed} passed, {failed} failed")

    if failed:
        print("FAILURE: Multi-source collector tests failed.")
        return 1

    print("SUCCESS: Multi-source collector tests passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())