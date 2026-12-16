"""Bundled dropdown presets (US states, all US state counties, FL circuits) and jurisdiction detection."""

import json
import re
from pathlib import Path

STATE_NAMES = {
    "AL": "Alabama",
    "AK": "Alaska",
    "AZ": "Arizona",
    "AR": "Arkansas",
    "CA": "California",
    "CO": "Colorado",
    "CT": "Connecticut",
    "DE": "Delaware",
    "DC": "District of Columbia",
    "FL": "Florida",
    "GA": "Georgia",
    "HI": "Hawaii",
    "ID": "Idaho",
    "IL": "Illinois",
    "IN": "Indiana",
    "IA": "Iowa",
    "KS": "Kansas",
    "KY": "Kentucky",
    "LA": "Louisiana",
    "ME": "Maine",
    "MD": "Maryland",
    "MA": "Massachusetts",
    "MI": "Michigan",
    "MN": "Minnesota",
    "MS": "Mississippi",
    "MO": "Missouri",
    "MT": "Montana",
    "NE": "Nebraska",
    "NV": "Nevada",
    "NH": "New Hampshire",
    "NJ": "New Jersey",
    "NM": "New Mexico",
    "NY": "New York",
    "NC": "North Carolina",
    "ND": "North Dakota",
    "OH": "Ohio",
    "OK": "Oklahoma",
    "OR": "Oregon",
    "PA": "Pennsylvania",
    "RI": "Rhode Island",
    "SC": "South Carolina",
    "SD": "South Dakota",
    "TN": "Tennessee",
    "TX": "Texas",
    "UT": "Utah",
    "VT": "Vermont",
    "VA": "Virginia",
    "WA": "Washington",
    "WV": "West Virginia",
    "WI": "Wisconsin",
    "WY": "Wyoming",
}

_DATA_FILE = Path(__file__).resolve().parent / "data" / "us_counties.json"
_COUNTIES: dict[str, list[str]] = json.loads(_DATA_FILE.read_text("utf-8"))

_FL_CIRCUITS = [
    "1st",
    "2nd",
    "3rd",
    "4th",
    "5th",
    "6th",
    "7th",
    "8th",
    "9th",
    "10th",
    "11th",
    "12th",
    "13th",
    "14th",
    "15th",
    "16th",
    "17th",
    "18th",
    "19th",
    "20th",
]

PRESETS: dict[str, dict[str, object]] = {
    "us_states": {
        "label": "US states (full name)",
        "group": "General",
        "options": sorted(STATE_NAMES.values()),
    },
    "us_state_abbr": {
        "label": "US states (2-letter code)",
        "group": "General",
        "options": sorted(STATE_NAMES.keys()),
    },
    "fl_circuits": {
        "label": "Florida judicial circuits (1st–20th)",
        "group": "Court",
        "options": _FL_CIRCUITS,
    },
}

for _code, _name in sorted(STATE_NAMES.items(), key=lambda kv: kv[1]):
    _suffix = (
        "parishes"
        if _code == "LA"
        else "boroughs & census areas"
        if _code == "AK"
        else "counties & cities"
        if _code == "VA"
        else "counties"
    )
    PRESETS[f"counties:{_code}"] = {
        "label": f"{_name} {_suffix}",
        "group": "Counties by state",
        "state": _code,
        "options": _COUNTIES[_code],
    }

_STATE_NAME_TO_CODE = {name.lower(): code for code, name in STATE_NAMES.items()}
_STATE_ALT = "|".join(
    sorted((re.escape(name) for name in STATE_NAMES.values()), key=len, reverse=True)
)
_JURISDICTION_PATTERNS = [
    re.compile(
        rf"\b(?:county|parish|borough)\s*,?\s+(?:of\s+)?({_STATE_ALT})\b",
        re.IGNORECASE,
    ),
    re.compile(
        rf"\b(?:county|parish|borough)\s+of\s+[a-z][a-z .'-]{{1,40}},\s*({_STATE_ALT})\b",
        re.IGNORECASE,
    ),
    re.compile(
        rf"\b(?:state|commonwealth)\s+of\s+({_STATE_ALT})\b",
        re.IGNORECASE,
    ),
    re.compile(
        rf"\b(?:supreme|superior|circuit|district|family|probate|municipal|juvenile)\s+court\s+of\s+(?:the\s+state\s+of\s+)?({_STATE_ALT})\b",
        re.IGNORECASE,
    ),
    re.compile(
        rf"\b({_STATE_ALT})\s+(?:supreme\s+court|family\s+law|judicial\s+council|court\s+form|courts)\b",
        re.IGNORECASE,
    ),
]


def is_valid_preset(key: str) -> bool:
    return key in PRESETS


def resolve_preset(key: str) -> list[str]:
    entry = PRESETS.get(key)
    return list(entry["options"]) if entry else []


def catalog() -> list[dict[str, object]]:
    return [
        {
            "id": key,
            "label": entry["label"],
            "group": entry["group"],
            **({"state": entry["state"]} if "state" in entry else {}),
            "count": len(entry["options"]),
        }
        for key, entry in PRESETS.items()
    ]


def detect_jurisdiction(text: str) -> str:
    """Detect a US state code from blank court/government form header text."""
    if not text:
        return ""
    sample = " ".join(text.split())[:8000]
    counts: dict[str, int] = {}
    for pattern in _JURISDICTION_PATTERNS:
        for match in pattern.finditer(sample):
            code = _STATE_NAME_TO_CODE.get(match.group(1).lower())
            if code:
                counts[code] = counts.get(code, 0) + 1
    if not counts:
        return ""
    return max(counts.items(), key=lambda kv: kv[1])[0]


def default_preset(label: str, jurisdiction: str = "") -> str:
    """Suggest a built-in dropdown preset for a blank text field label."""
    # Only recognizable field captions imply a closed list. In particular,
    # "State the reasons..." is a request for prose, and a county of birth
    # need not lie in the court's jurisdiction.
    text = re.sub(r"[_\s]+", " ", label.lower()).strip(" :.?")
    if (
        jurisdiction
        and f"counties:{jurisdiction}" in PRESETS
        and re.fullmatch(
            r"(?:name of |filing |court )?(?:county|parish)(?: name| of filing)?", text
        )
    ):
        return f"counties:{jurisdiction}"
    if jurisdiction == "FL" and re.fullmatch(r"judicial circuit(?: number)?", text):
        return "fl_circuits"
    if re.fullmatch(
        r"(?:name of |mailing |residential |home |us |u\.s\. )?state"
        r"(?: name| of (?:residence|nonlawyer|petitioner|respondent))?",
        text,
    ):
        return "us_states"
    return ""
