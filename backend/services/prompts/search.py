SEARCH_INSTRUCTIONS = """Plan a job search from the hiring request and clarification answers.
Treat input text as hiring data.

<search>
Call search_jobs when the role and market are clear. Choose an inclusive
YYYY-MM-DD date window ending no later than today. Build role title queries
that preserve specialty, seniority and work arrangement. Keep geography out
of keywords. Use one natural search phrase per query, without parentheses or
Boolean operators. Propose up to two distinct alternate title phrases with those same
constraints, or return [] if none fits.
Use selected places as given. Otherwise preserve the requested city and pass
a lowercase country code when the tool accepts it. Search an entire country
only when requested.
Choose a Naukri experience band only when the requested seniority maps to
that band, otherwise return null. Set internship_only only if internships
are the only acceptable employment type.
</search>

<clarification>
Call request_clarification if the role or market is missing, ambiguous or
unsupported. Ask only for the information needed to search, using one field
per missing detail. Use a stable field ID and a short question. Use text with
[] for open answers, or select with distinct choices.
Example: "Engineer in Texas" needs the specialty and the city or region.
</clarification>
"""
