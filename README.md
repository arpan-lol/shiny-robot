# Talent Market Scout

Hiring teams need to know what comparable employers ask for, what they advertise for pay, and how to position a new role. That usually means reading dozens of job ads by hand. Talent Market Scout takes a role and location, searches public job sources, and produces a hiring brief with links back to the ads.

![Talent Market Scout homepage with the hiring request form and interactive location map](assets/homepage.png)

Talent Market Scout is a usable hiring research product. A recruiter can start with a role and a location, inspect the original job ads behind the findings, and hand a draft job description to HR. The dashboard brings advertised pay, experience requirements, skills in demand, and hiring outlook together in one run. [Open Talent Market Scout](https://j.arpantaneja.dev/)

## How the agent runs

![Architecture diagram showing Search, the Ask clarification loop, up to two Broaden attempts, and the handoff to Analyse](assets/architecture.png)

**Graph and state.** Search turns the hiring request into a plan. A conditional edge sends unclear requests to Ask and thin searches to Broaden. The checkpoint carries the request, clarification answers, search plan, source cursors, deduplicated ads, and extracted evidence. After retrieval, the app invokes Analyse on the same thread. Python combines the evidence, calculates the statistics, and writes a Pydantic brief in JSON and Markdown.

### Human in the loop

If the role or market is unclear, the planner returns structured clarification fields and Ask calls `interrupt()`. The browser renders those fields, sends answers back with the same run ID, and the backend resumes that checkpoint with `Command(resume=...)`. Search uses the answers before requesting ads. During a search, the reviewer can pause new requests, resume the run, or ask the agent to finish the brief with the ads already reviewed.

**Remember for future runs** saves currency, work arrangement, job sources, and the posting target in the Postgres-backed LangGraph Store for that browser. Explicit choices on a new run override saved defaults. Saved preferences expire 365 days after saving, and **Forget saved preferences** clears them from Settings.

### Ingestion adapts to what qualifies

The search target measures distinct ads that pass review. Each round, the backend fetches enabled job sources concurrently and deduplicates incoming pages. A quick title and location review removes obvious mismatches. Full extraction then decides whether the remaining ads fit the requested role and seniority. The number that qualifies feeds back into the next search round. If a query runs out of pages before the target, the graph can try up to two related titles in the same market and keep the evidence already collected. This lets a broad query yield more candidates for review without letting duplicates or off-target ads fill the target.

### Extraction stays tied to each ad

The hardest part is keeping every posting accounted for when a batch partially fails. The extractor packs descriptions by token count and can run up to three calls in parallel within a round, subject to Azure quota and the shared estimated $2 model budget. Strict JSON returns one result per posting ID, with skills, pay, experience, and a decision on whether the ad qualifies. Python keeps usable rows, retries missing or ambiguous IDs, and splits a batch if it hits a context limit. Recurring canonical skill names carry into later batches to reduce duplicates. Each observation keeps its posting ID so the brief can link back to the original ad and highlight matching text.

### Backend and live updates

The Astro and React frontend starts a run through FastAPI. The backend runs LangGraph in a background task and uses server-sent events (SSE) to stream new ads, remove rejected cards, and update skill counts before the brief is ready. Postgres stores the event history, model traces, and final brief. On refresh, the browser replays saved events and then switches to live updates. The LangGraph checkpoint lives in memory, so an API restart interrupts an unfinished run.

If a source fails, the other enabled sources can keep searching. If sources or budget run out after some ads qualify, the brief uses the reviewed ads and states the shortfall once. If the outlook call cannot run, the rest of the brief remains available.

## Screenshots
![Matching roles for electrical and embedded systems engineers in India, with evidence highlighted on the job cards](assets/matching-roles.png)

![Market brief with observed demand, hiring outlook, and recommendations](assets/market-brief.png)

![Skills with citations and a breakdown of minimum experience requirements](assets/experience-brief.png)

![Annual advertised salary ranges by job posting](assets/pay-chart.png)

---

## Agent tools

The model uses strict JSON tool calls with Pydantic schemas. The examples below show the arguments and, where applicable, a shortened result. The job ads and figures are illustrative.

### `request_clarification`

Available in **Search** alongside `search_jobs`. The planner uses it when the role or market is missing or ambiguous.

```json
{
  "fields": [
    {"id": "specialty", "label": "What kind of engineer are you hiring?", "type": "text", "options": []},
    {"id": "city", "label": "Which city or region in Texas?", "type": "text", "options": []}
  ]
}
```

The tool returns the validated `fields` array. The Ask node then sends the array and its question labels to the browser. The browser posts answers by field ID to the same run.

```json
{"answers": {"specialty": "Civil engineer", "city": "Austin"}}
```

### `search_jobs`

Available in **Search** once the planner can identify the role and market. If the user selected locations in the form, the tool omits `country` and `location` and uses those selections. The target comes from Search Settings and defaults to 200.

```json
{
  "keywords": "Data Analyst",
  "country": "in",
  "location": "Bengaluru",
  "start_date": "2026-11-14",
  "end_date": "2026-12-14",
  "broader_queries": ["BI Analyst", "Reporting Analyst"],
  "naukri_experience": null,
  "internship_only": false
}
```

The tool searches the enabled sources in parallel. These can include SerpApi, Jooble, Greenhouse, Ashby, Lever, and configured Apify Actors. Each adapter receives a query, a market, and a continuation cursor when available. It returns a page of normalized jobs, the count of unreadable rows, and its next cursor. Only distinct ads accepted by full review count toward the target. Broaden reuses the same fetch logic and the alternatives from the original planner call.

The search tool returns a graph state update. Here are the plan, one retained job, and the outcome from an example first search.

```json
{
  "search_plan": {
    "keywords": "Data Analyst",
    "startDate": "2026-11-14",
    "endDate": "2026-12-14",
    "targetPostings": 200
  },
  "jobs": {
    "job-1": {
      "id": "job-1",
      "title": "Data Analyst",
      "company": "Example employer",
      "location": "Bengaluru",
      "description": "SQL required. Base salary INR 900,000 to INR 1,200,000 per year."
    }
  },
  "outcome": {"status": "retrieved", "hasMore": false}
}
```

### `record_screening`

Available after a new batch is deduplicated. The model reviews titles and advertised locations and returns only clear exclusions. Every other ad proceeds to full review, including ambiguous cases and ads from a failed screening call.

```json
{"exclusions": [{"jobId": "j0", "reason": "Senior lead role for an internship request."}]}
```

### `record_evidence`

Available to the model during full review of each batch. The input contains job descriptions with short IDs such as `j0`. The tool returns one result per ID. Empty evidence fields mean the ad was reviewed and had no evidence for those fields.

```json
{
  "results": [
    {
      "jobId": "j0",
      "disposition": "reviewed",
      "exclusion_reason": null,
      "skills": [
        {
          "name": "SQL",
          "sourceSkill": "SQL",
          "quote": "SQL required."
        }
      ],
      "pay": [
        {
          "quote": "Base salary INR 900,000 to INR 1,200,000 per year.",
          "currency": "INR",
          "period": "year",
          "minimum": 900000,
          "maximum": 1200000,
          "kind": "range",
          "hours_per_week": null,
          "days_per_week": null
        }
      ],
      "pay_disclosures": [],
      "work_arrangement": null,
      "qualifications": [
        {
          "name": "SQL",
          "demand": "required",
          "quote": "SQL required."
        }
      ],
      "experience": []
    },
    {
      "jobId": "j1",
      "disposition": "excluded",
      "exclusion_reason": "Senior role in an apprentice search.",
      "skills": [],
      "pay": [],
      "pay_disclosures": [],
      "work_arrangement": null,
      "qualifications": [],
      "experience": []
    }
  ],
  "outlook": null
}
```

The model can exclude a posting for a clear role or seniority mismatch in the same call. A `job_excluded` event removes its card when the model call completes. Excluded ads stay in the raw run history and are left out of report totals and findings. Python maps `j0` back to the original job ID. An observation stays linked to its posting if the quote differs from the source text, and the browser highlights exact matches. Experience entries can carry minimum and maximum years, role level, whether the requirement applies to the whole role or a skill, and whether it is required or preferred.

### `record_hiring_outlook`

Available in **Analyse** when there is evidence to assess. The model gets combined skill, pay, and experience figures with selected citations and the full draft job description. It can assess the outlook and revise the draft in the same call. The run reserves $0.05 of its estimated $2 model allowance for this step.

```json
{
  "outlook": {
    "label": "Insufficient evidence",
    "reason": "The ads show recurring skills but provide too little evidence to judge how hard the role will be to fill.",
    "evidence": []
  },
  "job_description": null
}
```

After validation, the outlook and any revised job description go into the brief. A directional outlook needs supporting citations.

---

## Run locally

Use Python 3.13, Node.js 22, and Postgres. Copy `.env.example` to `.env`, set `DATABASE_URL` to your Postgres database, and fill the Azure OpenAI deployment, base URL ending in `/openai/v1`, and API key. Set `SCOUT_ANALYSIS_CONTEXT_TOKENS` for a custom Azure deployment alias or an unrecognized model. GPT-5 family limits are set from Azure's published model specifications. SerpApi and Naukri are selected by default when configured. Other configured sources can be selected in Settings.

From the repository root:

```sh
python -m venv .venv
```

Activate the virtual environment, then run:

```sh
python -m pip install -r backend/requirements.txt
python frontend/scripts/prepare_geodata.py
python -m uvicorn backend.main:app --port 8000
```

In another terminal, from the repository root:

```sh
npm --prefix frontend ci
npm --prefix frontend run dev
```

Open the URL printed by Astro. To export a completed run, use its ID from the run URL and connect to the same database:

```sh
python -m backend.reviewer_export RUN_ID samples/data-analyst-bengaluru
```

This writes `brief.json` and `brief.md`, including any clarification in the run notes. The export uses saved data.

## Example

Enter **Data Analyst** and select **Bengaluru**. Talent Market Scout can start searching immediately. It collects ads for that title, then tries a related title such as **BI Analyst** if the first query falls short. The brief shows recurring skills, what employers disclosed about pay, and the suggested job description. Open a citation to read the supporting ad.

For the clarification path, enter **Engineer in India** as a hiring request. When asked for the specialty, answer **Electrical and Embedded Systems Engineer**. The same run resumes and searches India.

## Saved samples

- **Software Engineer in Delhi** went straight to search and reviewed 164 relevant ads. [Request](samples/software-engineer-delhi/request.md) · [Markdown](samples/software-engineer-delhi/brief.md) · [JSON](samples/software-engineer-delhi/brief.json)
- **Electrical and Embedded Systems Engineer in India** paused to ask for the specialty and reviewed 58 relevant ads after resuming. [Request and answer](samples/electrical-and-embedded-systems-engineer-india/request.md) · [Markdown](samples/electrical-and-embedded-systems-engineer-india/brief.md) · [JSON](samples/electrical-and-embedded-systems-engineer-india/brief.json)

## What's next

- **Continue research from the brief.** Give the reviewer a button to say what still needs more evidence. Carry forward the approved scope and completed review, then search for new ads and return an updated brief.
- **Reduce wait time between rounds.** Fetch the next page while the current page is being reviewed, with the existing spend controls.
- **Resume after a restart.** Persist checkpoints so a paused or interrupted run can pick up where it left off.
- **Measure search and extraction quality.** Replay saved postings to compare which sources contribute relevant ads and track evidence coverage, cost, and time to first finding.
- **Voice input.** Make it quicker to speak a hiring request and answer follow-up questions. This is a lower priority than continuing research from the brief.

i had planned both the Continue Research button and voice input, but ran out of time!
