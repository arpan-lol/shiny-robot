"""Combine source rows before sending a posting to analysis."""

from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


def _identity(value: str | None) -> str:
    return " ".join((value or "").casefold().replace(",", " ").split())


def _canonical_url(value: str | None) -> str | None:
    if not value:
        return None
    try:
        parts = urlsplit(value)
    except ValueError:
        return None
    query = sorted((key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True)
                   if not key.startswith("utm_"))
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip("/"), urlencode(query), ""))


def _keys(job: dict) -> list[tuple]:
    keys = [("id", job_id) for job_id in [job["id"], *job.get("sourceIds", [])]]
    if url := _canonical_url(job.get("url")):
        keys.append(("url", url))
    values = tuple(_identity(job.get(field)) for field in ("company", "title", "location"))
    if all(values):
        keys.append(("fields", *values))
    return keys


class PostingMerge:
    def __init__(self, jobs: dict[str, dict], analysed: list[str]):
        self.jobs = jobs.copy()
        self._analysed = set(analysed)
        self._index = {key: job_id for job_id, job in jobs.items() for key in _keys(job)}

    def mark_analysed(self, posting_ids: set[str]) -> None:
        self._analysed.update(posting_ids)

    def add(self, row: dict, market: str, provider: str) -> dict | None:
        keys = _keys(row)
        canonical_id = next((self._index[key] for key in keys if key in self._index), row["id"])
        original = self.jobs.get(canonical_id, {})
        merged = {**row, **original}
        merged["id"] = canonical_id
        merged["sourceIds"] = list(dict.fromkeys([*original.get("sourceIds", []), row["id"]]))
        merged["cohorts"] = list(dict.fromkeys([*original.get("cohorts", []), market]))
        merged["providers"] = list(dict.fromkeys([*original.get("providers", []), provider]))
        if canonical_id not in self._analysed and len(row.get("description") or "") > len(original.get("description") or ""):
            merged["description"] = row["description"]
        for key in (*keys, *_keys(merged)):
            self._index[key] = canonical_id
        if merged == original:
            return None
        self.jobs[canonical_id] = merged
        return merged
