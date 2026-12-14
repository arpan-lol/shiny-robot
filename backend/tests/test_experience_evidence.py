from unittest import TestCase

from backend.services.analysis_service import (
    ExperienceObservation,
    Extraction,
    ExtractionArguments,
    _findings,
    _overall_experience,
    _salary,
    _verify_extraction,
    public_analysis,
)
from backend.services.experience_evidence import recover_requirements, supports_years


class ExperienceEvidenceTests(TestCase):
    def test_unmatched_quotes_keep_posting_linked_evidence(self):
        job = {"id": "posting-1", "description": "SQL expected. Pay: INR 600,000 per year. 1-2 years experience."}
        raw = ExtractionArguments.model_validate({
            "excluded_postings": [],
            "skills": [{"label": "SQL", "evidence": [
                {"jobId": "j0", "quote": "SQL is expected.", "sourceSkill": "SQL"},
            ]}],
            "pay": [{
                "jobId": "j0", "quote": "Salary INR 600,000 annually.", "currency": "INR",
                "period": "year", "minimum": 600000, "maximum": 600000, "kind": "fixed",
                "hours_per_week": None, "days_per_week": None,
            }],
            "experience_requirements": [{
                "jobId": "j0", "quote": "1–2 years of experience.", "level": None, "minimum_years": 1,
                "maximum_years": 2, "scope": "overall", "demand": "required",
            }],
            "pay_disclosures": [], "work_arrangements": [], "required_qualifications": [],
            "preferred_qualifications": [], "outlook": None,
        })
        extracted = _verify_extraction(raw, {"j0": job})
        jobs = {job["id"]: job}
        self.assertEqual(_findings(extracted.skills, jobs, skills=True)[0].posting_count, 1)
        self.assertEqual(len(_salary(extracted.pay, extracted.pay_disclosures, jobs).annual_observations), 1)
        self.assertIn(job["id"], _overall_experience([extracted], jobs))

    def test_numeric_bounds_must_match_the_entire_source_span(self):
        source = "8–12 years of professional experience"

        self.assertTrue(supports_years(source, source, 8, 12, required_overall=True))
        self.assertFalse(supports_years(source, source, 8, None, required_overall=True))
        self.assertFalse(supports_years(source, source, 8, 10, required_overall=True))
        self.assertFalse(supports_years(
            source, "12 years of professional experience", 12, None, required_overall=True,
        ))

    def test_legacy_recovery_discriminates_between_requirements_and_mentions(self):
        examples = [
            ("Requirements: twenty-five years of professional experience.", (25, None)),
            ("Must have 8–12 years of overall work experience.", (8, 12)),
            ("Bachelor’s degree, 18+ years of overall work experience, including 8+ years in Go.", (18, None)),
            ("Preferred qualifications\n5 years of overall experience", None),
            ("Ideally 8 years of related experience.", None),
            ("Typically 8 years of overall experience.", None),
            ("8 years of experience with Python.", None),
            ("25 years as an engineering services provider.", None),
            ("8 years of experience or 5 years of relevant experience.", None),
            ("Up to 8 years of overall experience.", None),
        ]
        for source, bounds in examples:
            with self.subTest(source=source):
                recovered = recover_requirements(source)
                self.assertEqual([entry[1:] for entry in recovered], [bounds] if bounds else [])
                self.assertTrue(all(quote in source for quote, *_ in recovered))

    def test_overall_distribution_deduplicates_and_excludes_conflicts(self):
        source = "8 years of experience\n5 years of experience\n2 years of Python preferred"
        first = ExperienceObservation(
            jobId="a", quote="8 years of experience", minimum_years=8, scope="overall", demand="required",
        )
        conflicting = first.model_copy(update={"quote": "5 years of experience", "minimum_years": 5})
        preferred = first.model_copy(update={
            "quote": "2 years of Python preferred", "minimum_years": 2, "demand": "preferred",
            "scope": "skill_specific",
        })
        jobs = {"a": {"description": source}}
        repeated = Extraction(skills=[], pay=[], experience_requirements=[first, first, preferred])
        self.assertEqual(_overall_experience([repeated], jobs), {"a": first})
        second = Extraction(skills=[], pay=[], experience_requirements=[conflicting])
        self.assertEqual(_overall_experience([repeated, second], jobs), {})

    def test_saved_distribution_is_ephemeral_and_requires_a_matching_snapshot(self):
        payload = {
            "postingCount": 2, "reviewedPostingCount": 1, "brief": "Sample market report",
            "hiringDifficulty": {"status": "insufficient", "message": "Limited evidence"},
            "salary": {"status": "insufficient", "groups": [], "annualObservations": []}, "skills": [],
            "markdown": "## Summary\n\nSample market report\n\n## Observed demand\n",
        }
        jobs = {
            "a": {"description": "8 years of work experience"},
            "b": {"description": "Preferred qualifications\n4 years of overall experience"},
        }
        public = public_analysis(payload, "Engineer", saved_jobs=jobs)
        self.assertEqual(public["reportDimensions"]["experienceDistribution"], {
            "reviewedPostingCount": 2, "postingCount": 1, "medianMinimumYears": 8,
            "groups": [{"minimumYears": 8, "postingCount": 1, "evidence": [
                {"jobId": "a", "quote": "8 years of work experience"},
            ]}],
        })
        self.assertIn("### Advertised experience", public["markdown"])
        self.assertNotIn("reportDimensions", payload)
        self.assertNotIn("reportDimensions", public_analysis(payload, "Engineer", saved_jobs={"a": jobs["a"]}))
