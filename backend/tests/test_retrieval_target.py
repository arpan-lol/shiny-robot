import asyncio
from contextlib import aclosing
import json
import unittest
from uuid import UUID

from langchain_core.messages import AIMessage, AIMessageChunk

from backend.services.job_source import JobPage, JobSourceUnavailable
from backend.services.parallel_search import SearchProvider
from backend.services.retrieval_service import RetrievalService
from backend.types.retrieval import AnalyseRetrieval, Job, StartRetrieval


class SavedPages:
    def __init__(self, pages):
        self.responses = pages
        self.calls = []

    def supports_country(self, country):
        return country == "in"

    async def page(self, keywords, cohort):
        cursor = cohort["cursor"]
        self.calls.append(cursor)
        page = self.responses.get((keywords, cursor), self.responses.get(cursor))
        if isinstance(page, Exception):
            raise page
        ids, next_cursor = page
        return JobPage(
            [Job(id=f"job-{number}", title="Engineer", description=f"Description {number}. SQL required.") for number in ids],
            0,
            next_cursor,
        )


class ModelStub:
    def __init__(self, broader_queries=()):
        self.broader_queries = list(broader_queries)
        self.descriptions = []
        self.outlook_calls = 0

    def bind_tools(self, tools, *, parallel_tool_calls, strict, tool_choice):
        assert strict and tool_choice == "required" and not parallel_tool_calls
        self.tool_name = tools[0].name
        return self

    async def ainvoke(self, messages):
        payload = json.loads(messages[-1][1])
        if self.tool_name == "record_hiring_outlook":
            self.outlook_calls += 1
            assert "can_broaden" not in payload
            return AIMessage(content="", tool_calls=[{
                "id": "outlook", "name": self.tool_name, "args": {
                    "outlook": {"label": "Insufficient evidence", "reason": "No hiring friction observed.", "evidence": []},
                },
            }])
        today = payload["today"]
        return AIMessage(content="", tool_calls=[{
            "id": "plan", "name": "search_jobs", "args": {
                "keywords": "Engineer", "country": "in", "location": None,
                "start_date": today, "end_date": today,
                "broader_queries": self.broader_queries,
            },
        }])

    async def astream(self, messages):
        payload = json.loads(messages[-1][1])
        assert self.tool_name == "record_evidence"
        self.descriptions.extend(item["description"] for item in payload["postings"])
        first = payload["postings"][0]
        skill = {"label": "SQL", "evidence": [{
            "jobId": first["jobId"], "sourceSkill": "SQL", "quote": "SQL required.",
        }]}
        keys = (
            "skills", "pay", "pay_disclosures", "work_arrangements", "required_qualifications",
            "preferred_qualifications", "experience_requirements",
        )
        yield AIMessageChunk(content="", tool_call_chunks=[{
            "id": "extract", "name": "record_evidence",
            "args": json.dumps({
                "excluded_postings": [], **dict.fromkeys(keys, []), "skills": [skill], "outlook": None,
            }), "index": 0,
        }])


class RetrievalTargetTest(unittest.IsolatedAsyncioTestCase):
    async def test_model_exclusion_keeps_raw_posting_out_of_report(self):
        class MixedSource(SavedPages):
            async def page(self, keywords, cohort):
                return JobPage([
                    Job(id="junior", title="Data Analyst Apprentice", description="SQL required."),
                    Job(id="senior", title="Senior Data Analyst", description="Python required."),
                ], 0, None)

        class ScreeningModel(ModelStub):
            async def astream(self, messages):
                self.assertions = json.loads(messages[-1][1])
                yield AIMessageChunk(content="", tool_call_chunks=[{
                    "id": "extract", "name": "record_evidence", "index": 0,
                    "args": json.dumps({
                        "excluded_postings": [{"jobId": "j1", "reason": "Senior role."}],
                        "skills": [
                            {"label": "SQL", "evidence": [
                                {"jobId": "j0", "sourceSkill": "SQL", "quote": "SQL required."},
                            ]},
                            {"label": "Python", "evidence": [
                                {"jobId": "j1", "sourceSkill": "Python", "quote": "Python required."},
                            ]},
                        ],
                        "pay": [{
                            "jobId": "j1", "quote": "INR 1000000 per year", "currency": "INR",
                            "period": "year", "minimum": 1000000, "maximum": 1000000, "kind": "fixed",
                            "hours_per_week": None, "days_per_week": None,
                        }],
                        "experience_requirements": [{
                            "jobId": "j1", "quote": "5 years experience", "level": "Senior", "minimum_years": 5,
                            "maximum_years": None, "scope": "overall", "demand": "required",
                        }],
                        "pay_disclosures": [], "work_arrangements": [], "required_qualifications": [],
                        "preferred_qualifications": [], "outlook": None,
                    }),
                }])

        model = ScreeningModel()
        service = RetrievalService(model, None, additional_sources=[SearchProvider("test", MixedSource({}))])
        intake = StartRetrieval(role="Data Analyst", seniority="entry, apprentice", country="in", targetPostings=2)
        search = [item async for item in service.stream(intake)]
        self.assertEqual([payload["id"] for event, payload in search if event == "job"], ["junior", "senior"])
        thread_id = dict(search)["run"]["threadId"]
        events = [item async for item in service.stream(AnalyseRetrieval(threadId=UUID(thread_id), analyse=True))]
        exclusion = ("job_excluded", {"id": "senior", "reason": "Senior role."})
        self.assertIn(exclusion, events)
        self.assertLess(events.index(exclusion), next(index for index, (name, _) in enumerate(events) if name == "analysis"))
        report = dict(events)["analysis"]
        self.assertEqual(model.assertions["constraints"]["seniority"], "entry, apprentice")
        self.assertEqual(report["excludedPostingIds"], ["senior"])
        self.assertEqual(report["postingCount"], 1)
        self.assertEqual(report["observedDemand"]["postingCount"], 1)
        self.assertEqual(report["salary"]["annualObservations"], [])
        self.assertEqual(report["reportDimensions"]["experienceDistribution"]["postingCount"], 0)
        self.assertEqual([skill["label"] for skill in report["skills"]], ["SQL"])
        self.assertEqual([payload["label"] for event, payload in events if event == "skill"], ["SQL"])

    async def test_fast_page_streams_while_another_provider_is_waiting(self):
        release_slow_source = asyncio.Event()

        class SlowPage(SavedPages):
            async def page(self, keywords, cohort):
                await release_slow_source.wait()
                return await super().page(keywords, cohort)

        service = RetrievalService(ModelStub(), None, additional_sources=[
            SearchProvider("fast", SavedPages({None: (range(1), None)})),
            SearchProvider("slow", SlowPage({None: (range(2), None)})),
        ])
        intake = StartRetrieval(role="Engineer", country="in", targetPostings=2)
        streamed_jobs = []
        async with aclosing(service.stream(intake)) as events:
            async with asyncio.timeout(5):
                async for event, payload in events:
                    if event == "job":
                        streamed_jobs.append(payload)
                        release_slow_source.set()

        self.assertEqual(streamed_jobs[0]["providers"], ["fast"])
        self.assertEqual({job["id"] for job in streamed_jobs}, {"job-0", "job-1"})
        duplicate = next(job for job in streamed_jobs[1:] if job["id"] == "job-0")
        self.assertEqual(duplicate["providers"], ["fast", "slow"])

    async def execute(self, target, *sources, broader_queries=()):
        model = ModelStub(broader_queries)
        service = RetrievalService(model, None, additional_sources=[
            SearchProvider(str(index), source) for index, source in enumerate(sources)
        ])
        intake = StartRetrieval(role="Engineer", country="in", targetPostings=target)
        events = dict([item async for item in service.stream(intake)])
        self.assertEqual(events["end"]["status"], "retrieved")
        self.assertFalse(model.descriptions)
        request = AnalyseRetrieval(threadId=UUID(events["run"]["threadId"]), analyse=True)
        report = dict([item async for item in service.stream(request)])["analysis"]
        self.assertEqual(len(model.descriptions), report["postingCount"])
        self.assertEqual(len(set(model.descriptions)), report["postingCount"])
        return report

    async def test_pages_past_old_budget_and_keep_entire_final_page(self):
        pages = {
            (str(index) if index else None): (range(index * 60, (index + 1) * 60), str(index + 1))
            for index in range(7)
        }
        source = SavedPages(pages)
        duplicate = SavedPages({None: (range(12), None)})
        report = await self.execute(417, source, duplicate)
        self.assertEqual(source.calls, [None, "1", "2", "3", "4", "5", "6"])
        self.assertEqual(report["hiringOutlook"]["label"], "Insufficient evidence")
        self.assertEqual(report["reviewedPostingCount"], 420)
        self.assertNotIn("Partial brief", report["marketPerspective"])

    async def test_partial_brief_after_cursor_repeats_and_other_source_rejects(self):
        source = SavedPages({
            None: (range(70), "second"),
            "second": (range(70, 110), "third"),
            "third": (range(110, 137), "second"),
        })
        unavailable = SavedPages({None: JobSourceUnavailable("Provider quota exhausted.")})
        report = await self.execute(200, source, unavailable)
        self.assertEqual(source.calls, [None, "second", "third"])
        self.assertEqual(unavailable.calls, [None])
        self.assertEqual(report["reviewedPostingCount"], 137)
        self.assertIn("137 of 200", report["marketPerspective"])
        self.assertIn("137 of 200", report["markdown"])

    async def test_two_broader_queries_keep_earlier_ads_and_stop(self):
        source = SavedPages({
            ("Engineer", None): (range(2), None),
            ("Backend Engineer", None): (range(1, 3), None),
            ("Backend Developer", None): (range(2, 4), None),
        })
        report = await self.execute(
            5, source, broader_queries=["engineer", "Backend Engineer", "Backend Developer", "Software Developer"],
        )
        self.assertEqual(source.calls, [None, None, None])
        self.assertIn("4 of 5", report["marketPerspective"])
        self.assertIn("Backend Engineer, Backend Developer", " ".join(report["runNotes"]["assumptions"]))
