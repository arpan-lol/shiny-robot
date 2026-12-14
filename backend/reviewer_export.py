"""Export a saved market brief as reviewer JSON and Markdown."""

from argparse import ArgumentParser
import os
from pathlib import Path
from uuid import UUID

from backend.services.analysis_service import reviewer_analysis
from backend.services.run_service import RunNotFound, RunStore


def main() -> None:
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("run_id", type=UUID)
    parser.add_argument("directory", type=Path, help="Output directory for brief.json and brief.md")
    args = parser.parse_args()
    if not (database_url := os.getenv("DATABASE_URL")):
        parser.error("Set DATABASE_URL to the database containing the run.")
    store = RunStore(database_url)
    try:
        run = store.get(args.run_id)
    except RunNotFound:
        parser.error("Run not found in the configured database.")
    event = store.latest_analysis(args.run_id)
    if event is None:
        parser.error("This run has no saved market brief.")
    jobs = store.jobs_through(args.run_id, event.id)
    for job_id in event.payload.get("excludedPostingIds", []):
        if jobs.pop(job_id, None) is None:
            parser.error("The saved posting snapshot does not contain an excluded posting.")
    if len(jobs) != event.payload.get("postingCount"):
        parser.error("The saved posting snapshot does not match the analysis.")
    role, _, _ = run["title"].rpartition(" in ")
    report = reviewer_analysis(
        event.payload, jobs, role=role or run["title"], currency=run["intake"].get("currency"),
    )
    args.directory.mkdir(parents=True, exist_ok=True)
    json_path, markdown_path = (args.directory / name for name in ("brief.json", "brief.md"))
    if json_path.exists() or markdown_path.exists():
        parser.error("The output directory already contains a brief.")
    with json_path.open("x", encoding="utf-8") as output:
        output.write(report.model_dump_json(by_alias=True, indent=2) + "\n")
    with markdown_path.open("x", encoding="utf-8") as output:
        output.write(report.markdown)


if __name__ == "__main__":
    main()
