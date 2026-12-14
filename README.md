# Talent Market Scout

Hiring teams need to know what comparable employers ask for, what they advertise for pay, and how to position a new role. That usually means reading dozens of job ads by hand. Talent Market Scout takes a role and location, searches public job sources, and produces a hiring brief with links back to the ads.

![Talent Market Scout homepage with the hiring request form and interactive location map](assets/homepage.png)

**Enter a role and location.** Talent Market Scout reviews live job ads and gives you a cited brief on hiring demand, pay, and skills, plus a draft job description you can share!

## How the agent runs

![Architecture diagram showing Search, the Ask clarification loop, up to two Broaden attempts, and the handoff to Analyse](assets/architecture.png)

**Graph and state.** Search uses the hiring request to choose a query and review the ads it finds. If the sources run out of pages and too few ads qualify, Broaden can try up to two related titles in the same market. The checkpoint carries the request, clarification answers, search plan, source cursors, deduplicated ads, and extracted evidence. After retrieval, the app invokes Analyse on the same thread. Python combines the evidence, calculates the statistics, and writes a Pydantic brief in JSON and Markdown.

**Pause and resume.** If Search needs more information, Ask calls `interrupt()` with the clarification fields. The browser sends the answers back with the same run ID, and `Command(resume=...)` resumes that checkpoint. Search then uses the answers to plan the query. Postgres preserves the run history and completed brief. An API restart interrupts an unfinished run because its checkpoint lives in memory.

**Failure handling.** If a source fails, the other enabled sources can keep searching. If a model response skips rows, the extractor retries those rows and splits a batch when it exceeds the context window. If sources or budget run out after some ads qualify, the brief uses the reviewed ads and states the shortfall once. If the outlook call cannot run, the rest of the brief remains available.

**Future work.** Fetch the next page while reviewing the current one to reduce idle time. Persist checkpoints so interrupted runs can resume after a restart.

### Highlights

- **Search driven by relevant results.** The agent deduplicates results across sources, screens obvious mismatches from titles and locations, and broadens the title only when the current query runs out of pages and too few ads have passed review.
- **Parallel extraction under a shared budget.** The app fetches from enabled sources concurrently and runs up to three extraction batches sized by token count within a round, adjusting to Azure quota and sharing one estimated $2 model budget per run.
- **Live results and early finish.** The browser shows ads as pages arrive and removes rejected cards as review completes. The user can finish the brief with the evidence already collected.
- **Citations.** Findings link back to the original ads, and Postgres stores run events and model traces so reviewers can inspect the evidence or replay saved ads without calling the job APIs again.
- **Interactive dashboard.** Salary charts, an experience breakdown, and the skills employers ask for most, plus a hiring outlook and a job description ready to hand off.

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
