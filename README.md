# Talent Market Scout

Hiring teams need to know what comparable employers ask for, what they advertise for pay, and how to position a new role. That usually means reading dozens of job ads by hand. Talent Market Scout takes a role and location, searches public job sources, and produces a hiring brief with links back to the ads.

![Talent Market Scout homepage with the hiring request form and interactive location map](assets/homepage.png)

[Open Talent Market Scout](https://j.arpantaneja.dev/)

## How the agent runs

A LangGraph node does work. An edge moves the run to the next node, sometimes based on what the previous node found. The same run carries the hiring request, any answers, the search plan, and the deduplicated ads.

```mermaid
flowchart TD
    A[Hiring request] --> S[Search]
    S -->|Missing role or market| Q[Ask]
    Q -->|Resume with answers| S
    S -->|Too few qualifying ads and a broader query remains| B[Broaden]
    B -->|Try another broader query if still short| B
    S -->|Postings ready| X[Analyse]
    B -->|Postings ready| X
    X -->|Findings and citations| R[Market brief]
```

**Search** checks whether the request is specific enough, then fetches and reviews ads in rounds. **Ask** uses `interrupt()` to wait for answers. The app resumes the same checkpoint thread with `Command(resume=...)`. **Broaden** can try up to two title variants in the same market. Each query starts with fresh provider cursors and adds new ads to the same sample. **Analyse** turns the evidence saved during review into the brief.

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

Available in **Analyse** when findings span multiple batches and there is evidence to assess. The model gets combined skill, pay, and experience figures with selected citations. For a single batch that covers the full sample, `record_evidence` can carry the same outlook directly.

```json
{
  "outlook": {
    "label": "Insufficient evidence",
    "reason": "The ads show recurring skills but provide too little evidence to judge how hard the role will be to fill.",
    "evidence": []
  }
}
```

The tool arguments become the outlook in the brief after validation. A directional outlook needs supporting citations.

## From evidence to brief

The extractor budgets tokens for the prompt, tool schema, and descriptions. Its estimated input ceiling is 70% of the configured model context, subject to the model's input maximum and any lower deployment quota reported by Azure. Python compares returned IDs with the input and retries missing or conflicting rows without resending accepted ones. The trace records coverage and estimated input size, and the brief includes IDs that still lack a result.

Python merges the batches, counts each skill once per posting, and calculates pay disclosure and annual salary statistics by currency. It also summarizes employer activity, posting recency, and advertised experience. The brief combines those findings with recommendations, a hiring outlook, and a draft job description. A Pydantic report produces the JSON and Markdown versions. The browser receives progress and findings as server-sent events, and Postgres stores the run history and report.

Review continues until the target, provider exhaustion, or the run's exploration and estimated model-spend limits. The brief gives the unique ads explored and reports a shortfall once when applicable. A posting sample can show what employers advertise. Candidate supply and time to fill require other evidence. The live checkpoint is held in memory, so restarting the API interrupts a run waiting for an answer.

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

For the clarification path, enter **Engineer in Texas** as a hiring request. If asked for the specialty and city, answer **Civil Engineer in Austin**. The same run resumes and searches that market.
