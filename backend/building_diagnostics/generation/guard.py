"""Hallucination guard — verify every number in a generated answer against the
grounded values collected at retrieval time.

After generation, extract all numeric tokens from the answer text, skip
date/time/reference/structural tokens (see the skip regexes below), then check
each against `RetrievalResult.grounded_values`. A number passes if it falls within
`max(ABS_TOL, REL_TOL * |ref|)` of a grounded value **and** — when both the claim
and that grounded value carry a unit — the units are compatible.

If any number fails, the caller regenerates with stricter instructions (one
retry). If the retry still fails, the engine declines rather than surface an
answer with unverifiable numbers.

The guard returns an empty list (disabled) only when `grounded_values` is empty —
correct for paths like equipment_info where no numeric facts were retrieved.

An earlier guard skipped all number-checking whenever the answer text merely
*looked* like a decline (`looks_declined()` early-return). That let a
hedged answer that also asserted a fabricated number escape verification. Here,
decline phrasing no longer bypasses checking: a decline with no numbers passes
trivially (nothing to extract), but any number actually present is still verified.

Point-hint and fault-window/baseline source matching are future extensions. They
need every retrieval path to tag
`GroundedValue` with point/source provenance, which the current contract does not
carry, and the point vocabulary is building-specific (false-positive risk).
"""

from __future__ import annotations

import re
from typing import Any

from building_diagnostics.retrieval.result import GroundedValue

_NUM_RE = re.compile(r"\b(\d+(?:\.\d+)?)\b")
# Date/time patterns whose numeric components should not be individually checked.
# E.g. "2025-07-24" → skip the whole token so "07" and "24" are not flagged.
# E.g. "09:58" / "07:00:00" → similarly skipped.
_MONTHS = (
    r"Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?"
    r"|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?"
)
_SKIP_RE = re.compile(
    # ISO date/times: 2025-07-24, 2025-07-24T09:58:00Z
    r"\b(?:19|20)\d\d-\d{1,2}-\d{1,2}(?:T\d{2}:\d{2}(?::\d{2})?(?:Z|[+-]\d{2}:?\d{2})?)?"
    # clock times: 09:58 / 07:00:00
    r"|\b\d{1,2}:\d{2}(?::\d{2})?\b"
    # prose dates + day ranges: "1 July 2025", "1–7 July 2025", "1 to 7 July"
    rf"|\b\d{{1,2}}(?:\s*(?:–|-|to)\s*\d{{1,2}})?\s+(?:{_MONTHS})(?:\s+\d{{4}})?\b"
    # month-first, with optional day range: "July 1", "July 1–7", "July 1-7, 2025"
    rf"|\b(?:{_MONTHS})\s+\d{{1,2}}(?:\s*(?:–|-|to)\s*\d{{1,2}})?(?:\s*,\s*\d{{4}})?\b"
    # bare 4-digit years
    r"|\b(?:19|20)\d\d\b"
    # comma-grouped counts so "10,080" isn't split into 10 and 080
    r"|\b\d{1,3}(?:,\d{3})+\b"
    # fault-event references: "event 18", "events 19" — these are event_id
    # identifiers (cross-equipment answers cite them), not sensor readings
    r"|\bevents?\s+\d+\b"
    # equipment identifiers: AHU_1-0, VAV_1-1, HW-PLANT_1, CHW-PLANT_1 — the trailing
    # digits are names, not readings, and appear in almost every answer
    r"|\b[A-Z][A-Z-]*_?\d+(?:-\d+)?\b",
    re.IGNORECASE,
)
# Structural list/ranking numbers are scaffolding, not factual claims, and must not
# be grounded: ranked causes ("#1", "#2"), parenthesised checklist markers ("(1)",
# "(5)"), and line-leading enumerations ("1.", "2)"). Each requires a delimiter
# (a hash, wrapping parens, or line-start + trailing "." / ")"), so a real sensor
# reading — which carries a unit, a decimal, or sits bare in prose — is never
# matched here and stays fully checked. The skip is positional: only the matched
# span is blanked, so the same digit used as a real value elsewhere is still checked.
_STRUCT_RE = re.compile(r"#\s*\d+|\(\s*\d+\s*\)|(?:^|\n)\s*\d+[.)]")

# Reference / domain-knowledge numbers are NOT measured data values, so the guard
# must not treat them as fabrications: fault-trigger thresholds ("> 10 %",
# "> 10% (fault trigger)"), standard instrumentation signal ranges ("4-20 mA",
# "0-10 V"), and binary status-scale definitions ("0/1", "0 = off, 1 = on"). Each
# is anchored by a comparison operator, a signal unit, or a scale-definition
# delimiter — none of which a bare sensor reading in prose carries — so real
# measured values stay fully checked. Like the others, the skip is positional.
_REFERENCE_RE = re.compile(
    # comparison thresholds: ">10%", "≥ 10 %", ">=5%", or ">10 (fault trigger/threshold)"
    r"(?:>=|<=|≥|≤|>|<)\s*\d+(?:\.\d+)?\s*%"
    r"|(?:>=|<=|≥|≤|>|<)\s*\d+(?:\.\d+)?(?=\s*\(?\s*(?:fault\s+)?(?:trigger|threshold))"
    # instrumentation signal ranges: "4-20 mA", "0-10 V", "2 to 10 VDC"
    r"|\b\d+(?:\.\d+)?\s*(?:-|–|to)\s*\d+(?:\.\d+)?\s*(?:mA|milliamps?|V|VDC|volts?)\b"
    # binary scale definitions: "0/1", "0 = off", "1 = on", "1: running"
    r"|\b[01]\s*/\s*[01]\b"
    r"|\b[01]\s*[=:]\s*[A-Za-z]",
    re.IGNORECASE,
)

_REL_TOL = 0.02   # 2 % relative tolerance
_ABS_TOL = 0.5    # absolute floor — handles 0, counts, and very small values


# ── Unit awareness ────────────────────────────────────────────────────────────
# Generic HVAC units only — nothing building-specific — so this is safe to apply
# across the merged system's VOLTTRON point set.

# A bare unit letter/word glued to a number ("15.39kW") is still a real reading;
# these are the alpha suffixes that DO denote a unit rather than an identifier.
_COMMON_ATTACHED_UNITS = {
    "c", "f", "cfm", "gpm", "kw", "kwh", "pa", "psi", "ppm", "percent",
    "v", "vdc", "ma", "hz", "rpm",
    "sec", "secs", "second", "seconds", "min", "mins", "minute", "minutes",
    "hr", "hrs", "hour", "hours", "day", "days",
    "inch", "inches", "feet",
}
_UNIT_HINT_PATTERNS = [
    ("percent", re.compile(r"(?:%|\bpercent\b|\bpct\b)", re.IGNORECASE)),
    ("temperature_f", re.compile(r"(?:deg(?:ree)?s?\s*f(?:ahrenheit)?|fahrenheit|\xb0\s*f)", re.IGNORECASE)),
    ("temperature_c", re.compile(r"(?:deg(?:ree)?s?\s*c(?:elsius)?|celsius|\xb0\s*c)", re.IGNORECASE)),
    ("airflow_cfm", re.compile(r"\b(?:cfm|cubic\s*feet\s*per\s*minute)\b", re.IGNORECASE)),
    ("pressure_inwc", re.compile(r"\b(?:in(?:ch(?:es)?)?\.?\s*(?:w\.?c\.?|h2o|wg|water)|inches?\s*of\s*water)\b", re.IGNORECASE)),
    ("pressure_pa", re.compile(r"\b(?:pa|pascal(?:s)?)\b", re.IGNORECASE)),
    ("pressure_psi", re.compile(r"\bpsi\b", re.IGNORECASE)),
    ("power_kw", re.compile(r"\b(?:kw|kilowatt(?:s)?)\b", re.IGNORECASE)),
    ("flow_gpm", re.compile(r"\b(?:gpm|gallon(?:s)?\s*per\s*minute)\b", re.IGNORECASE)),
    ("ppm", re.compile(r"\b(?:ppm|parts\s*per\s*million)\b", re.IGNORECASE)),
    ("duration", re.compile(r"\b(?:sec(?:ond)?s?|min(?:ute)?s?|hr|hrs|hour(?:s)?|day(?:s)?)\b", re.IGNORECASE)),
]


def normalize_unit(unit: Any) -> str | None:
    """Fold a raw unit string (from a GroundedValue or a claim) into a canonical
    family key. Returns None for empty/unknown so callers can treat "no unit info"
    as "cannot enforce unit" rather than "mismatch"."""
    if unit is None:
        return None
    raw = str(unit).strip()
    if not raw:
        return None
    n = re.sub(r"[^a-z0-9%]+", "", raw.lower())
    if n in {"%", "percent", "percentage", "pct"}:
        return "percent"
    if n in {"f", "degf", "degreef", "degreesf", "fahrenheit", "degreefahrenheit", "degreesfahrenheit"}:
        return "temperature_f"
    if n in {"c", "degc", "degreec", "degreesc", "celsius", "degreecelsius", "degreescelsius"}:
        return "temperature_c"
    if n in {"cfm", "cubicfeetperminute"}:
        return "airflow_cfm"
    if n in {"inwc", "inwg", "inh2o", "inchesofwater", "inchwater", "inwater"}:
        return "pressure_inwc"
    if n in {"pa", "pascal", "pascals"}:
        return "pressure_pa"
    if n == "psi":
        return "pressure_psi"
    if n in {"kw", "kilowatt", "kilowatts"}:
        return "power_kw"
    if n in {"gpm", "gallonsperminute", "gallonperminute"}:
        return "flow_gpm"
    if n in {"ppm", "partspermillion"}:
        return "ppm"
    if n in {"second", "seconds", "sec", "secs", "minute", "minutes", "min",
             "mins", "hour", "hours", "hr", "hrs", "day", "days"}:
        return "duration"
    if n in {"nounits", "none", "unitless", "boolean", "bool"}:
        return "no_unit"
    return n


def units_compatible(claim_unit: str, evidence_unit: Any) -> bool:
    """True if a claim's unit family matches a grounded value's unit family."""
    return normalize_unit(evidence_unit) == claim_unit


def _attached_unit(text: str, pos: int) -> str:
    m = re.match(r"[A-Za-z]+", text[pos:])
    return m.group(0).lower() if m else ""


def detect_unit_hint(text: str, start: int, end: int) -> str | None:
    """Best-effort unit family for the number at text[start:end], read from the
    characters immediately around it. None when no unit is expressed."""
    after = text[end : min(len(text), end + 32)]
    after_stripped = after.lstrip()
    if re.match(r"^(?:\xb0\s*)?f\b", after_stripped, re.IGNORECASE):
        return "temperature_f"
    if re.match(r"^(?:\xb0\s*)?c\b", after_stripped, re.IGNORECASE):
        return "temperature_c"
    if after_stripped.startswith("%"):
        return "percent"
    attached = _attached_unit(text, end)
    if attached:
        fam = normalize_unit(attached)
        if fam and fam != "no_unit":
            return fam
    for fam, pattern in _UNIT_HINT_PATTERNS:
        if pattern.search(after):
            return fam
    before = text[max(0, start - 20) : start]
    for fam, pattern in _UNIT_HINT_PATTERNS:
        if pattern.search(before):
            return fam
    return None


def _skip_spans(text: str) -> list[tuple[int, int]]:
    return (
        [m.span() for m in _SKIP_RE.finditer(text)]
        + [m.span() for m in _STRUCT_RE.finditer(text)]
        + [m.span() for m in _REFERENCE_RE.finditer(text)]
    )


def _iter_number_spans(text: str):
    """Yield (value, start, end) for every checkable number — i.e. excluding tokens
    inside a date/time, a structural marker, or a reference/threshold span."""
    skip = _skip_spans(text)

    def _in_skip(span: tuple[int, int]) -> bool:
        s, e = span
        return any(a <= s and e <= b for a, b in skip)

    for m in _NUM_RE.finditer(text):
        if not _in_skip(m.span()):
            yield float(m.group()), m.start(), m.end()


def extract_numbers(text: str) -> list[float]:
    """Return all checkable numeric tokens (see `_iter_number_spans`)."""
    return [v for v, _s, _e in _iter_number_spans(text)]


def is_grounded(num: float, grounded: list[GroundedValue]) -> bool:
    """True if `num` is within tolerance of at least one grounded value
    (magnitude only — unit is checked by `ungrounded_numbers`)."""
    for gv in grounded:
        ref = float(gv.value)
        tol = max(_ABS_TOL, abs(ref) * _REL_TOL)
        if abs(num - ref) <= tol:
            return True
    return False


def _claim_grounded(value: float, unit_hint: str | None, grounded: list[GroundedValue]) -> bool:
    """A number is grounded when it matches a grounded value on magnitude AND —
    only when both sides carry a unit — on unit family.

    Unit enforcement is conservative: if none of the magnitude-matching grounded
    values carries a usable unit (e.g. legacy `unit=""`), the unit check is
    skipped and magnitude alone decides. This keeps values grounded when the
    retrieval layer didn't record a unit, while still catching a claimed
    "72.5 %" against a grounded "72.5 °F"."""
    matches = [
        gv for gv in grounded
        if abs(value - float(gv.value)) <= max(_ABS_TOL, abs(float(gv.value)) * _REL_TOL)
    ]
    if not matches:
        return False
    if unit_hint is None:
        return True
    with_units = [gv for gv in matches if normalize_unit(gv.unit) not in (None, "no_unit")]
    if not with_units:
        return True  # no unit recorded on the matched evidence → can't enforce
    return any(units_compatible(unit_hint, gv.unit) for gv in with_units)


_DECLINE_RE = re.compile(
    r"cannot (?:answer|provide|determine|confirm)|can't (?:answer|provide)"
    r"|(?:does|do) not have sufficient|not enough (?:data|information)"
    r"|does not (?:specify|contain|include|record)|no matching|no data (?:on|for)"
    r"|unable to (?:answer|determine)|i don'?t have|not (?:available|recorded) in the",
    re.IGNORECASE,
)


def looks_declined(text: str) -> bool:
    """True if the answer reads as a refusal / 'I don't know'.

    NOTE: this is NO LONGER used to bypass number-checking (see module docstring).
    A genuine decline that makes no numeric claim extracts no numbers and passes
    trivially; a decline that *also* asserts an ungrounded number must still be
    caught. Kept as a helper for callers that want the signal for other reasons."""
    return bool(_DECLINE_RE.search(text or ""))


def ungrounded_numbers(text: str, grounded: list[GroundedValue]) -> list[float]:
    """Return numbers in `text` that have no magnitude/unit match in `grounded`.

    Returns an empty list (guard disabled) ONLY when `grounded` is empty — correct
    for non-numeric paths (equipment_info) where nothing was retrieved to verify
    against. Decline phrasing does not disable the check."""
    if not grounded:
        return []
    return [
        value
        for value, start, end in _iter_number_spans(text)
        if not _claim_grounded(value, detect_unit_hint(text, start, end), grounded)
    ]
