"""Run an explicitly selected Apify job-search Actor."""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from urllib.parse import urlencode, urljoin

from backend.services.employer_feeds import country_name
from backend.services.job_source import JobPage, JobSourceError, JobSourceUnavailable
from backend.services.provider_http import link, post_json, text
from backend.types.retrieval import Cohort, Job

GOOGLE_JOBS_ACTOR = "automatic/google-jobs-scraper"
CAREER_SITE_ACTOR = "atsfeed/ats-job-search"
LINKEDIN_ACTOR = "curious_coder/linkedin-jobs-scraper"
INDEED_ACTOR = "curious_coder/indeed-scraper"
NAUKRI_ACTOR = "shahidirfan/naukri-jobs-scraper"
DIRECT_JOB_BOARD_ACTORS = frozenset({LINKEDIN_ACTOR, INDEED_ACTOR, NAUKRI_ACTOR})
SUPPORTED_ACTORS = DIRECT_JOB_BOARD_ACTORS | {GOOGLE_JOBS_ACTOR, CAREER_SITE_ACTOR}
NAUKRI_PROVIDER_MAX_JOBS = 10_000  # Actor input schema maximum.

# Indeed's Actor country enum uses "uk" for the UK.
_INDEED_COUNTRIES = frozenset((
    "ar au at bh be br ca cl cn co cr cz dk ec eg fi fr de gr hk hu in id ie il it "
    "jp kw lu my mx ma nl nz ng no om pk pa pe ph pl pt qa ro sa sg za kr es se ch "
    "tw th tr ua ae uk us uy ve vn"
).split())
_INDEED_SITE_SUBDOMAINS = {"us": "www", "my": "malaysia"}

# Keep the job fields and reported pay. These projections omit LinkedIn poster data.
_DIRECT_FIELDS = {
    LINKEDIN_ACTOR: "id,title,companyName,companyLogo,location,postedAt,link,applyUrl,descriptionText,salaryInfo",
    INDEED_ACTOR: "id,title,companyDetails,formattedLocation,pubDate,viewJobLink,originalApplyUrl,jobDescription,salary,expired",
    NAUKRI_ACTOR: "jobId,title,company,location,postedDate,url,descriptionText,logoPath,salary,currency,experience",
}


@dataclass(frozen=True)
class ApifyClient:
    api_token: str = field(repr=False)
    actor_id: str

    def supports_country(self, country: str) -> bool:
        actor_id = self.actor_id.replace("~", "/")
        if actor_id == NAUKRI_ACTOR:
            return country == "in"
        if actor_id == INDEED_ACTOR:
            return _indeed_country(country) in _INDEED_COUNTRIES
        return country.isascii() and country.isalpha() and len(country) == 2

    async def page(self, keywords: str, cohort: Cohort) -> JobPage:
        actor_id = self.actor_id.replace("~", "/")
        if not self.api_token or actor_id not in SUPPORTED_ACTORS:
            raise JobSourceUnavailable("Apify requires a token and a supported Actor.")

        country = cohort["country"]
        if not self.supports_country(country):
            raise JobSourceError("The selected Apify Actor does not support this country.")
        body = _actor_input(actor_id, keywords, country, cohort["location"])
        if actor_id == NAUKRI_ACTOR:
            if experience := cohort.get("naukri_experience"):
                body["experience"] = experience
            if cohort.get("internship_only"):
                body["jobType"] = "internship"
            if result_goal := cohort.get("naukri_result_goal"):
                body["maxJobs"] = min(result_goal, NAUKRI_PROVIDER_MAX_JOBS)
        params = {
            "restartOnError": "false",
        }
        if fields := _DIRECT_FIELDS.get(actor_id):
            params["fields"] = fields
            if actor_id == INDEED_ACTOR:
                params["omit"] = "companyDetails.ceoName,companyDetails.ceoPhotoUrl"
        options = urlencode(params)
        path = f"/v2/acts/{actor_id.replace('/', '~')}/run-sync-get-dataset-items?{options}"
        rows = await post_json("apify", "api.apify.com", path, body, secret=self.api_token, authenticated=True)
        if not isinstance(rows, list):
            raise JobSourceError("Apify did not return a usable job dataset.")
        invalid_rows = 0
        jobs = []
        for row in rows:
            if actor_id == INDEED_ACTOR and isinstance(row, dict) and row.get("expired") is True:
                continue
            job = _job_from_row(row, actor_id, country)
            if job is None:
                invalid_rows += 1
            else:
                jobs.append(job)
        return JobPage(jobs, invalid_rows, None)


def _indeed_country(country: str) -> str:
    return "uk" if country == "gb" else country


def _actor_input(actor_id: str, keywords: str, country: str, location: str | None) -> dict:
    if actor_id == CAREER_SITE_ACTOR:
        return {"titleKeywords": [keywords], "locations": [location or country.upper()]}
    if actor_id == LINKEDIN_ACTOR:
        return {
            "keywords": keywords,
            "location": ", ".join(filter(None, (location, country_name(country.upper())))),
            "scrapeCompany": False,
            "splitByLocation": False,
        }
    if actor_id == GOOGLE_JOBS_ACTOR:
        body = {"queries": [keywords], "countryCode": country}
    elif actor_id == INDEED_ACTOR:
        body = {"query": keywords, "country": _indeed_country(country)}
    else:
        # The Naukri Actor tries a proxy after a block if this setting is omitted.
        body = {"searchQuery": keywords, "proxyConfiguration": {"useApifyProxy": False}}
    if location:
        body["location"] = location
    return body


def _job_from_row(row: object, actor_id: str, country: str) -> Job | None:
    if not isinstance(row, dict) or not (title := text(row.get("title"))):
        return None
    if actor_id == INDEED_ACTOR:
        return _indeed_job(row, title, country)

    company = text(row.get("company"))
    description = text(row.get("description"))
    logo = None
    if actor_id == GOOGLE_JOBS_ACTOR:
        job_id = text(row.get("jobId"))
        url = link(row.get("applyUrl")) or link(row.get("googleJobsUrl"))
        source = text(row.get("via"))
        created = text(row.get("postedAt"))
        # Both integrations read the same Google Jobs ID.
    elif actor_id == LINKEDIN_ACTOR:
        job_id = _namespaced_id("linkedin", row.get("id"))
        url = link(row.get("link")) or link(row.get("applyUrl"))
        source = "LinkedIn"
        created = text(row.get("postedAt"))
        company = text(row.get("companyName"))
        description = text(row.get("descriptionText"))
        logo = link(row.get("companyLogo"))
    elif actor_id == NAUKRI_ACTOR:
        job_id = _namespaced_id("naukri", row.get("jobId"))
        url = link(row.get("url"))
        source = "Naukri"
        created = text(row.get("postedDate"))
        description = text(row.get("descriptionText"))
        logo = link(row.get("logoPath"))
    else:
        job_id = _namespaced_id("apify", row.get("id"))
        url = link(row.get("jobUrl")) or link(row.get("applyUrl"))
        source = text(row.get("source"))
        created = text(row.get("postedDate"))
    if not job_id:
        return None
    return Job(
        id=job_id,
        title=title,
        company=company,
        location=text(row.get("location")),
        source=source or "Apify",
        url=url,
        created=created,
        description=description,
        logo=logo,
        advertised_pay=text(row.get("salary")) if actor_id == NAUKRI_ACTOR else None,
        advertised_experience=text(row.get("experience")) if actor_id == NAUKRI_ACTOR else None,
    )


def _namespaced_id(source: str, raw_id: object) -> str | None:
    identifier = str(raw_id) if type(raw_id) is int else text(raw_id)
    return f"{source}:{identifier}" if identifier else None


def _indeed_job(row: dict, title: str, country: str) -> Job | None:
    job_id = _namespaced_id("indeed", row.get("id"))
    if not job_id:
        return None
    country = _indeed_country(country)
    subdomain = _INDEED_SITE_SUBDOMAINS.get(country, country)
    view_link = text(row.get("viewJobLink"))
    url = link(urljoin(f"https://{subdomain}.indeed.com/", view_link)) if view_link else None
    company = row.get("companyDetails")
    company = company if isinstance(company, dict) else {}
    return Job(
        id=job_id,
        title=title,
        company=text(company.get("name")),
        location=text(row.get("formattedLocation")),
        source="Indeed",
        url=link(row.get("originalApplyUrl")) or url,
        created=_date_from_milliseconds(row.get("pubDate")),
        description=text(row.get("jobDescription")),
        logo=link(company.get("logoUrl")),
    )


def _date_from_milliseconds(value: object) -> str | None:
    if type(value) is not int:
        return None
    try:
        return datetime.fromtimestamp(value / 1000, tz=timezone.utc).isoformat()
    except (ValueError, OverflowError, OSError):
        return None
