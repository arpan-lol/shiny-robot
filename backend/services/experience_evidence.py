"""Read advertised experience endpoints and recover clear legacy requirements."""

import re
from math import isfinite


_NUMBER_WORDS = {
    word: value for value, word in enumerate(
        "zero one two three four five six seven eight nine ten eleven twelve thirteen "
        "fourteen fifteen sixteen seventeen eighteen nineteen twenty".split()
    )
}
_TENS = {word: value * 10 for value, word in enumerate(
    "twenty thirty forty fifty sixty seventy eighty ninety".split(), start=2
)}
_UNITS = {word: value for word, value in _NUMBER_WORDS.items() if 0 < value < 10}
_COMPOUND_WORD = rf"(?:{'|'.join(_TENS)})(?:[ -](?:{'|'.join(_UNITS)}))?"
_NUMBER = r"(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+|" + _COMPOUND_WORD + "|" + "|".join(_NUMBER_WORDS) + ")"
_YEARS = r"\s*\+?\s*(?:[-–]\s*)?(?:years?|yrs?)(?!\w)"
_RANGE = r"\s*(?:[-–—−]|\bto\b)\s*"
_YEAR_SPAN = re.compile(
    rf"(?<![\w.])(?<!\w[-–—−/])(?<!\d,)(?P<lower>{_NUMBER})(?:"
    rf"(?:{_YEARS})?{_RANGE}(?P<upper>{_NUMBER}))?{_YEARS}",
    re.IGNORECASE,
)
_MAX_ONLY = re.compile(r"\b(?:up to|maximum(?: of)?|no more than|at most)\s*$", re.IGNORECASE)
_APPROXIMATE = re.compile(r"\b(?:approximately|about|around|roughly|typically|circa)\s*$", re.IGNORECASE)
_PREFERENCE = re.compile(
    r"\b(?:ideally|preferred|preferably|desirable|nice[ -]to[ -]have|a plus|bonus)\b", re.IGNORECASE,
)
_ALTERNATIVE = re.compile(r"\bor\b|/", re.IGNORECASE)
_NEGATION = re.compile(
    r"\b(?:not (?:required|needed|necessary)|no (?:prior )?experience (?:required|needed))\b",
    re.IGNORECASE,
)
_EXPERIENCE_PREFIX = re.compile(
    r"^\s*(?:[-*•]\s*)?(?:(?:overall|total|relevant|professional|work|required)\s+)*"
    r"(?:experience|exp\.?|yoe)(?:\s+(?:required|needed|range))?\s*[:–-]?\s*"
    r"(?:(?:minimum(?:\s+of)?|at\s+least)\s+)?$",
    re.IGNORECASE,
)
_EXPERIENCE_SUFFIX = re.compile(
    r"^\s*(?:['’]\s*|of\s+)?(?:(?:overall|total)(?:\s+(?:relevant|work|professional|industry|"
    r"technical|software engineering|working))*\s+experience\b|"
    r"(?:(?:professional|relevant|related|work|working|commercial|industry)\s+)*experience\b"
    r"(?=\s*(?:$|[.;,()|]|(?:is\s+)?required\b|with\s+at\s+least\b))|"
    r"(?:of\s+)?(?:professional|relevant|related|work|commercial|industry)\s+experience\b)",
    re.IGNORECASE,
)
_OVERALL_SUFFIX = re.compile(
    r"^\s*(?:['’]\s*|of\s+)?(?:overall|total)(?:\s+(?:relevant|work|professional|industry|"
    r"technical|software engineering|working))*\s+experience\b",
    re.IGNORECASE,
)
_CREDENTIAL_PREFIX = re.compile(
    r"^\s*(?:[-*•]\s*)?(?:bachelor|master|doctor|degree|ph\.?d\.?)[^;\n]*,\s*$",
    re.IGNORECASE,
)
_PROFESSIONAL_EXPERIENCE_PREFIX = re.compile(
    r"^\s*(?:[-*•]\s*)?(?:(?:proven|relevant|professional|industry)\s+)?experience\s+of\s*$",
    re.IGNORECASE,
)
_PROFESSION_SUFFIX = re.compile(
    r"^\s+in\s+(?:(?:(?:ai|ml|artificial intelligence|machine learning)\s*(?:and|/|&)\s*)?"
    r"(?:ai|ml|artificial intelligence|machine learning)\s+(?:engineering|architecture)|"
    r"software\s+(?:engineering|development|architecture)|data\s+(?:engineering|science|architecture))"
    r"(?=\s*(?:[.,;()]|$))",
    re.IGNORECASE,
)
_CANDIDATE_PREFIX = re.compile(
    r"^\s*(?:[-*•]\s*)?(?:(?:minimum(?:\s+of)?|at\s+least|must\s+have|"
    r"you\s+(?:(?:should|must)\s+)?(?:have|bring)|(?:we|you)\s+require|requires?|with)\s+)*$",
    re.IGNORECASE,
)
_CLAUSE_SEPARATOR = re.compile(r"(?<!\d)\.(?=\s)|\.(?=\s+[^\W\d])|[;•\n]")
_SKILL_SUFFIX = re.compile(r"^\s*(?:with|using|on|of\s+hands[ -]on)\b", re.IGNORECASE)
_YEAR_ALTERNATIVE = re.compile(rf"(?<!\w){_NUMBER}\s*(?:/|\bor\b)\s*{_NUMBER}\s*{_YEARS}", re.IGNORECASE)
_PREFERRED_HEADING = re.compile(
    r"^\s*(?:[-*•]\s*)?(?:preferred(?:\s+(?:qualifications|skills|experience|requirements))?"
    r"|nice[ -]to[ -]have(?:s)?|desirable(?:\s+(?:qualifications|skills|experience))?|bonus(?:\s+points)?)"
    r"\s*:?\s*$",
    re.IGNORECASE,
)
_REQUIRED_HEADING = re.compile(
    r"^\s*(?:[-*•]\s*)?(?:(?:minimum|required|basic|essential|mandatory|must[ -]have)\s+)?"
    r"(?:qualifications|requirements|skills|experience)\s*:?\s*$",
    re.IGNORECASE,
)
_INLINE_REQUIRED_HEADING = re.compile(
    r"^\s*(?:[-*•]\s*)?(?:(?:minimum|required|basic|essential|mandatory|must[ -]have)\s+)?"
    r"(?:qualifications|requirements|skills)\s*:\s*",
    re.IGNORECASE,
)


def _number(raw: str) -> float:
    words = raw.casefold().replace("-", " ").split()
    if words[0] in _TENS:
        return float(_TENS[words[0]] + (_UNITS[words[1]] if len(words) > 1 else 0))
    if words[0] in _NUMBER_WORDS:
        return float(_NUMBER_WORDS[words[0]])
    return float(raw)


def _bounds(match: re.Match[str]) -> tuple[float, float | None] | None:
    minimum = _number(match["lower"])
    maximum = _number(match["upper"]) if match["upper"] is not None else None
    if not isfinite(minimum) or (maximum is not None and (not isfinite(maximum) or maximum < minimum)):
        return None
    return minimum, maximum


def supports_years(
    source: str, quote: str, minimum: float, maximum: float | None, *, required_overall: bool,
) -> bool:
    """Require the submitted values to be endpoints of a single quoted span."""
    quoted_years = list(_YEAR_SPAN.finditer(quote))
    if required_overall and (
        _PREFERENCE.search(quote) or _NEGATION.search(quote) or _has_alternative(quote, quoted_years)
    ):
        return False
    candidates = {item.span() for item in quoted_years if _bounds(item) == (minimum, maximum)}
    if not candidates:
        return False
    alternatives = list(_YEAR_ALTERNATIVE.finditer(source)) if required_overall else []
    full_spans = {
        item.span() for item in _YEAR_SPAN.finditer(source)
        if _bounds(item) == (minimum, maximum)
        and not _MAX_ONLY.search(source[:item.start()])
        and not (required_overall and _APPROXIMATE.search(source[:item.start()]))
        and not any(alternative.start() <= item.start() < alternative.end() for alternative in alternatives)
    }
    offset = source.find(quote)
    while offset != -1:
        if any((offset + start, offset + end) in full_spans for start, end in candidates):
            return True
        offset = source.find(quote, offset + 1)
    return False


def _has_alternative(source: str, matches: list[re.Match[str]]) -> bool:
    return bool(_YEAR_ALTERNATIVE.search(source)) or any(
        _ALTERNATIVE.search(source[left.end():right.start()])
        for left, right in zip(matches, matches[1:])
    )


def _clear_requirement(clause: str) -> tuple[float, float | None] | None:
    matches = list(_YEAR_SPAN.finditer(clause))
    if _PREFERENCE.search(clause) or _NEGATION.search(clause) or _has_alternative(clause, matches):
        return None
    for years in matches:
        before, after = clause[:years.start()], clause[years.end():]
        if _MAX_ONLY.search(before) or _APPROXIMATE.search(before):
            continue
        if _EXPERIENCE_PREFIX.fullmatch(before) and not _SKILL_SUFFIX.match(after):
            if not after.strip(" \t.,:;()|-") or _EXPERIENCE_SUFFIX.match(after):
                return _bounds(years)
        if _CANDIDATE_PREFIX.fullmatch(before) and _EXPERIENCE_SUFFIX.match(after):
            return _bounds(years)
        if _CREDENTIAL_PREFIX.fullmatch(before) and _OVERALL_SUFFIX.match(after):
            return _bounds(years)
        if _PROFESSIONAL_EXPERIENCE_PREFIX.fullmatch(before) and _PROFESSION_SUFFIX.match(after):
            return _bounds(years)
    return None


def recover_requirements(description: str) -> list[tuple[str, float, float | None]]:
    """Recover only clear standalone requirements, preserving exact source text."""
    requirements = []
    preferred_section = False
    for line in description.splitlines():
        if _PREFERRED_HEADING.fullmatch(line):
            preferred_section = True
        elif _REQUIRED_HEADING.fullmatch(line):
            preferred_section = False
        else:
            if heading := _INLINE_REQUIRED_HEADING.match(line):
                preferred_section = False
                line = line[heading.end():]
            if preferred_section:
                continue
            for clause in _CLAUSE_SEPARATOR.split(line):
                quote = clause.strip()
                if bounds := _clear_requirement(quote):
                    requirements.append((quote, *bounds))
    return requirements
