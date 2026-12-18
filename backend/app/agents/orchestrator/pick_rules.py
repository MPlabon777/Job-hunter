"""Strict rules the autopilot can apply before it picks a job on its own.

These sit on top of matching: matching scores how well a job fits, these rules say which
jobs may be applied to unattended at all. All are off by default and set on Preferences.

* US only: the posting's location must name the United States, a US state or a US-remote
  arrangement. A bare "Remote", or a location in another country, does not pass, because a
  remote job may still be limited to another country.
* Posting date required: a job whose source gives no publication date is skipped, rather
  than treated as new on the day it was first seen (an undated job can be months old).
* Excluded title words: a job whose title contains any of these words is skipped
  (for example "hardware", "electrical", "manufacturing").
"""

import re

US_STATES = {
    "AL": "alabama", "AK": "alaska", "AZ": "arizona", "AR": "arkansas", "CA": "california",
    "CO": "colorado", "CT": "connecticut", "DE": "delaware", "FL": "florida",
    "GA": None,  # "Georgia" is also a country: only the abbreviation counts
    "HI": "hawaii", "ID": "idaho", "IL": "illinois", "IN": "indiana", "IA": "iowa",
    "KS": "kansas", "KY": "kentucky", "LA": "louisiana", "ME": "maine", "MD": "maryland",
    "MA": "massachusetts", "MI": "michigan", "MN": "minnesota", "MS": "mississippi",
    "MO": "missouri", "MT": "montana", "NE": "nebraska", "NV": "nevada",
    "NH": "new hampshire", "NJ": "new jersey", "NM": "new mexico", "NY": "new york",
    "NC": "north carolina", "ND": "north dakota", "OH": "ohio", "OK": "oklahoma",
    "OR": "oregon", "PA": "pennsylvania", "RI": "rhode island", "SC": "south carolina",
    "SD": "south dakota", "TN": "tennessee", "TX": "texas", "UT": "utah", "VT": "vermont",
    "VA": "virginia", "WA": "washington", "WV": "west virginia", "WI": "wisconsin",
    "WY": "wyoming", "DC": "district of columbia",
}
_COUNTRY = re.compile(r"\b(united states|usa|us|america)\b|\bu\.s\.(a\.)?", re.I)
# "Austin, TX" or "Remote - NY": a state abbreviation after a comma, dash or slash, in
# capitals as postings write them (so "in" or "or" in a sentence does not count).
_ABBR = re.compile(r"(?:,|-|/|\(|^)\s*(" + "|".join(US_STATES) + r")\b(?!\.?\w)")
_NAMES = re.compile(r"\b(" + "|".join(n for n in US_STATES.values() if n) + r")\b", re.I)
# A part naming any of these is outside the US, whatever else it says ("Bangalore, IN" is
# India, not Indiana; "Toronto, ON, CA" is Canada, not California).
_FOREIGN = re.compile(
    r"\b(india|canada|united kingdom|uk|england|scotland|ireland|germany|france|spain|"
    r"portugal|italy|netherlands|poland|romania|ukraine|serbia|israel|egypt|nigeria|kenya|"
    r"mexico|brazil|argentina|colombia|costa rica|chile|peru|philippines|bangladesh|"
    r"pakistan|singapore|malaysia|vietnam|indonesia|japan|china|korea|taiwan|australia|"
    r"new zealand|emea|apac|latam|europe|bangalore|bengaluru|hyderabad|pune|chennai|mumbai|"
    r"delhi|noida|gurgaon|gurugram|kolkata|toronto|vancouver|montreal|ottawa|calgary|"
    r"london|dublin|berlin|krakow|warsaw|lisbon|madrid|barcelona|amsterdam|tel aviv|"
    r"latin america|south america|central america|new south wales|western australia|"
    r"ontario|quebec|british columbia|alberta|"
    r"karnataka|maharashtra|telangana|tamil nadu)\b", re.I)
_PARTS = re.compile(r";|\||\n|\bor\b|\band\b|\s/\s")


def in_united_states(location: str | None) -> bool:
    """True when the location names the US, a US state or US-remote. A string listing
    several locations passes when any one of them is in the US and not elsewhere."""
    if not location:
        return False
    for part in _PARTS.split(location):
        if not part.strip() or _FOREIGN.search(part):
            continue
        if _COUNTRY.search(part) or _ABBR.search(part) or _NAMES.search(part):
            return True
    return False


def title_excluded(title: str, words: list[str]) -> bool:
    low = title.lower()
    return any(w.strip().lower() in low for w in words if w.strip())
