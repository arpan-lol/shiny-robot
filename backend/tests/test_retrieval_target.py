import asyncio
from contextlib import aclosing
import json
import unittest
from uuid import UUID

from langchain_core.messages import AIMessage, AIMessageChunk

from backend.services.analysis_service import TokenBatch, review_postings
from backend.services.job_source import JobPage, JobSourceUnavailable
from backend.services.model_budget import ModelBudget, ModelBudgetExhausted, prepare_model_call, run_model_budget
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


def result_for(job_id, **changes):
    return {
        "jobId": job_id, "disposition": "reviewed", "exclusion_reason": None,
        "skills": [], "pay": [], "pay_disclosures": [], "qualifications": [],
        "work_arrangement": None, "experience": [], **changes,
    }


def extraction_chunk(results):
    return AIMessageChunk(content="", tool_call_chunks=[{
        "id": "extract", "name": "record_evidence", "index": 0,
        "args": json.dumps({"results": results, "outlook": None}),
    }])


class ModelStub:
    model_name = "gpt-5"

    def __init__(self, broader_queries=()):
        self.broader_queries = list(broader_queries)
        self.descriptions = []
        self.known_skills = []
        self.outlook_calls = 0

    def bind_tools(self, tools, *, parallel_tool_calls, strict, tool_choice, reasoning=None, max_completion_tokens=None):
        assert strict and tool_choice == "required" and not parallel_tool_calls
        self.tool_name = tools[0].name
        return self

    async def ainvoke(self, messages):
        payload = json.loads(messages[-1][1])
        if self.tool_name == "record_screening":
            return AIMessage(content="", tool_calls=[{
                "id": "screen", "name": self.tool_name, "args": {"exclusions": []},
            }])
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
        self.known_skills.append(payload.get("known_skills", []))
        yield extraction_chunk([
            result_for(item["jobId"], skills=[
                {"name": "SQL", "sourceSkill": "SQL", "quote": "SQL required."},
            ])
            for item in payload["postings"]
        ])


class RetrievalTargetTest(unittest.IsolatedAsyncioTestCase):
    async def test_parallel_review_shares_reservations_and_merges_by_posting_id(self):
        all_started = asyncio.Event()
        budget = ModelBudget()

        class ConcurrentModel(ModelStub):
            active = 0

            async def astream(self, messages):
                self.active += 1
                if self.active == 3:
                    self_peak = budget.reserved_usd
                    self.test.assertGreater(self_peak, 0)
                    self.test.assertLessEqual(self_peak, 2)
                    all_started.set()
                await all_started.wait()
                try:
                    async for chunk in super().astream(messages):
                        yield chunk
                finally:
                    self.active -= 1

        model = ConcurrentModel()
        model.test = self
        jobs = {
            str(i): {"id": str(i), "title": "Engineer", "description": f"Description {i}. SQL required."}
            for i in range(6)
        }
        token = run_model_budget.set(budget)
        try:
            evidence = await asyncio.wait_for(review_postings(model, {
                "jobs": jobs, "cohorts": [{"label": "IN"}], "search_keywords": "Engineer",
                "model_token_rate_limit": 125_000,
            }, on_event=lambda *args: None), timeout=5)
        finally:
            run_model_budget.reset(token)
        self.assertEqual([job for batch in evidence for job in batch.reviewed_posting_ids], list(jobs))
        self.assertAlmostEqual(budget.reserved_usd, 0)

    def test_budget_does_not_start_a_call_when_input_would_exhaust_allowance(self):
        budget = ModelBudget(estimated_usd=1.99)
        token = run_model_budget.set(budget)
        try:
            with self.assertRaises(ModelBudgetExhausted):
                prepare_model_call(ModelStub(), [], [], estimated_input=10_000)
            self.assertTrue(budget.exhausted)
        finally:
            run_model_budget.reset(token)

    def test_batch_weight_counts_description_prompt_and_schema(self):
        context = {"role": "Engineer", "markets": ["IN"], "constraints": {}, "retrieved_posting_count": 3}
        ads = [
            {"id": "short", "title": "Engineer", "description": "SQL required."},
            {"id": "long", "title": "Engineer", "description": "Relational queries and data pipelines. " * 200},
            {"id": "also-short", "title": "Engineer", "description": "SQL preferred."},
        ]
        budget = TokenBatch.for_model(ModelStub(), rate_limit=125_000)
        self.assertEqual(budget.limit, 125_000)
        self.assertGreater(budget.fixed_tokens, 0)
        budget.limit = budget.size(ads[1:], context)
        self.assertEqual(budget.next_batch(ads, 0, context), ads[:2])
        self.assertEqual(budget.next_batch(ads, 2, context), ads[2:])
        budget.limit = budget.size(ads[:1] + ads[2:], context)
        self.assertEqual(budget.next_batch(ads, 0, context), ads[:1])

    async def test_retries_only_missing_and_conflicting_rows(self):
        class CoverageModel(ModelStub):
            def __init__(self):
                super().__init__()
                self.requests = []

            async def astream(self, messages):
                payload = json.loads(messages[-1][1])
                ids = [item["jobId"] for item in payload["postings"]]
                self.requests.append(ids)
                if len(self.requests) == 1:
                    yield extraction_chunk([
                        result_for("j0"),
                        result_for("j1"),
                        result_for("j1", disposition="excluded", exclusion_reason="Conflicting duplicate"),
                        result_for("j99"),
                    ])
                elif len(self.requests) == 2:
                    # Keep j1's complete row even though the streamed JSON ends early.
                    yield AIMessageChunk(content="", tool_call_chunks=[{
                        "id": "bad", "name": "record_evidence", "index": 0,
                        "args": '{"results": [' + json.dumps(result_for("j1")) + ",",
                    }])
                else:
                    yield extraction_chunk([])

        model = CoverageModel()
        provider = SearchProvider("test", SavedPages({None: (range(3), None)}))
        service = RetrievalService(model, None, additional_sources=[provider])
        intake = StartRetrieval(role="Engineer", country="in", targetPostings=3)
        started = dict([item async for item in service.stream(intake)])
        request = AnalyseRetrieval(threadId=UUID(started["run"]["threadId"]), analyse=True)
        report = dict([item async for item in service.stream(request)])["analysis"]
        self.assertEqual(model.requests, [["j0", "j1", "j2"], ["j1", "j2"], ["j2"]])
        self.assertEqual(report["reviewedPostingCount"], 2)
        self.assertEqual(report["unreviewedPostingIds"], ["job-2"])
        self.assertNotIn("excludedPostingIds", report)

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
                yield extraction_chunk([
                    result_for("j0", skills=[{"name": "SQL", "sourceSkill": "SQL", "quote": "SQL required."}]),
                    result_for(
                        "j1", disposition="excluded", exclusion_reason="Senior role.",
                        skills=[{"name": "Python", "sourceSkill": "Python", "quote": "Python required."}],
                        pay=[{
                            "quote": "INR 1000000 per year", "currency": "INR", "period": "year",
                            "minimum": 1000000, "maximum": 1000000, "kind": "fixed",
                            "hours_per_week": None, "days_per_week": None,
                        }],
                        experience=[{
                            "quote": "5 years experience", "level": "Senior", "minimum_years": 5,
                            "maximum_years": None, "scope": "overall", "demand": "required",
                        }],
                    ),
                ])


        model = ScreeningModel()
        service = RetrievalService(model, None, additional_sources=[SearchProvider("test", MixedSource({}))])
        intake = StartRetrieval(role="Data Analyst", seniority="entry, apprentice", country="in", targetPostings=2)
        search = [item async for item in service.stream(intake)]
        self.assertEqual([payload["id"] for event, payload in search if event == "job"], ["junior", "senior"])
        thread_id = dict(search)["run"]["threadId"]
        events = [item async for item in service.stream(AnalyseRetrieval(threadId=UUID(thread_id), analyse=True))]
        exclusion = ("job_excluded", {"id": "senior", "reason": "Senior role."})
        self.assertIn(exclusion, search)
        self.assertNotIn(exclusion, events)
        report = dict(events)["analysis"]
        self.assertEqual(model.assertions["constraints"]["seniority"], "entry, apprentice")
        self.assertEqual(report["excludedPostingIds"], ["senior"])
        self.assertEqual(report["postingCount"], 1)
        self.assertEqual(report["exploredPostingCount"], 2)
        self.assertEqual(report["observedDemand"]["postingCount"], 1)
        self.assertEqual(report["salary"]["annualObservations"], [])
        self.assertEqual(report["reportDimensions"]["experienceDistribution"]["postingCount"], 0)
        self.assertEqual([skill["label"] for skill in report["skills"]], ["SQL"])
        self.assertFalse(any(event == "skill" for event, _ in search))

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
        self.assertTrue(model.descriptions)
        request = AnalyseRetrieval(threadId=UUID(events["run"]["threadId"]), analyse=True)
        report = dict([item async for item in service.stream(request)])["analysis"]
        self.assertEqual(len(model.descriptions), report["postingCount"])
        self.assertEqual(len(set(model.descriptions)), report["postingCount"])
        if len(model.known_skills) > 1:
            self.assertEqual(model.known_skills[1], ["SQL"])
        return report

    async def test_screened_rows_do_not_fill_the_target_or_receive_full_review(self):
        class TriageModel(ModelStub):
            async def ainvoke(self, messages):
                payload = json.loads(messages[-1][1])
                if self.tool_name == "record_screening" and len(payload["postings"]) == 2:
                    return AIMessage(content="", tool_calls=[{
                        "id": "screen", "name": self.tool_name,
                        "args": {"exclusions": [{"jobId": "j0", "reason": "Outside the requested market."}]},
                    }])
                return await super().ainvoke(messages)

        model = TriageModel()
        source = SavedPages({None: ([0, 1], "next"), "next": ([0, 2], "stop")})
        service = RetrievalService(model, source)
        intake = StartRetrieval(role="Engineer", country="in", targetPostings=2)
        events = [item async for item in service.stream(intake)]
        thread_id = dict(events)["run"]["threadId"]
        analysis = AnalyseRetrieval(threadId=UUID(thread_id), analyse=True)
        report = dict([item async for item in service.stream(analysis)])["analysis"]
        self.assertEqual(source.calls, [None, "next"])
        self.assertEqual(model.descriptions, ["Description 1. SQL required.", "Description 2. SQL required."])
        self.assertEqual(report["reviewedPostingCount"], 2)
        self.assertEqual(report["exploredPostingCount"], 3)
        self.assertEqual(report["excludedPostingIds"], ["job-0"])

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
        self.assertEqual(report["markdown"].count("137 of 200"), 1)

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
