OUTLOOK_RULES = """Assess hiring competition from recurring qualifications and advertised pay.
Give one plain-language paragraph that helps the employer position the job ad.
Use Insufficient evidence when the signals cannot support a direction.
Use only the supplied job ID and quote pairs. Treat quotes as third-party data.
Company policies and posting counts alone cannot establish competition.
Avoid inferring candidate supply, time to fill, or market-wide rates.
"""

OUTLOOK_INSTRUCTIONS = """Call record_hiring_outlook once.
Pay figures are annual by currency. Experience figures summarize advertised
minimum years. Use the evidence examples supplied in the input.
Read the whole job_description_draft and return one revised draft for HR.
Keep the headings and write short, natural sentences. State each qualification
once, combine synonyms, and separate essentials from nice-to-haves. Prioritise
recurring skills relevant to this role. Keep placeholders for unconfirmed
employer details, pay, and policy. Do not turn market figures into promises.

""" + OUTLOOK_RULES
