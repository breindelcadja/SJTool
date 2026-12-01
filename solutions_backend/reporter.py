"""Turns a reporter's onboarding profile into things the pipeline can use:

  normalize_profile()   beats become ids with search terms; the area becomes
                        city / county / state / country
  build_search_plan()   the list of Bluesky queries for a run
  location_tier()       how close a piece of text is to the reporter's area
  beat_hits()           which of the reporter's beats a piece of text touches

No network and no AI in this file, so it is cheap to run on every post and easy
to test. The profile comes from onboarding (static/onboarding/app.js), shaped:
    {"name", "email", "beat": "Housing, Public health", "area": "Evanston, Cook
     County, Illinois, United States", "area_details": {"type", "lat", "lon", ...},
     "publication", "publication_details"}
"""
import re

# ------------------------------------------------------------------ beats ---
# Same labels as BEATS in static/onboarding/app.js. "terms" are words that show a
# post or pitch touches the beat. The first two are also used to build queries.
BEAT_TERMS = {
    "public health": ["public health", "outbreak", "vaccine", "health department"],
    "health care": ["hospital", "clinic", "health insurance", "medicaid"],
    "environment": ["pollution", "conservation", "wildlife", "water quality"],
    "climate": ["climate", "extreme heat", "flooding", "emissions"],
    "local government": ["city council", "county board", "city budget", "zoning"],
    "politics": ["election", "legislature", "ballot", "campaign"],
    "science": ["research", "scientists", "study finds"],
    "education": ["schools", "students", "teachers", "tutoring"],
    "housing": ["housing", "rent", "eviction", "homelessness"],
    "criminal justice": ["police", "jail", "reentry", "courts"],
    "immigration": ["immigrants", "refugees", "asylum"],
    "business": ["small business", "jobs", "employers"],
    "technology": ["technology", "broadband", "artificial intelligence"],
    "agriculture": ["farmers", "farm", "crops"],
    "transportation": ["transit", "bus", "bike lanes", "road safety"],
}


def slug(text):
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")


def parse_beats(value):
    """'Housing, Public health' (or a list) -> [{"id", "label", "terms"}]."""
    if isinstance(value, str):
        labels = [b.strip() for b in value.split(",")]
    else:
        labels = [str(b).strip() for b in (value or [])]
    beats, seen = [], set()
    for label in labels:
        if not label or label.lower() == "other" or slug(label) in seen:
            continue
        seen.add(slug(label))
        terms = BEAT_TERMS.get(label.lower()) or [label.lower()]  # free-text beat
        beats.append({"id": slug(label), "label": label, "terms": terms})
    return beats


# ------------------------------------------------------------------- area ---
US_STATES = {
    "alabama": "AL", "alaska": "AK", "arizona": "AZ", "arkansas": "AR", "california": "CA",
    "colorado": "CO", "connecticut": "CT", "delaware": "DE", "district of columbia": "DC",
    "florida": "FL", "georgia": "GA", "hawaii": "HI", "idaho": "ID", "illinois": "IL",
    "indiana": "IN", "iowa": "IA", "kansas": "KS", "kentucky": "KY", "louisiana": "LA",
    "maine": "ME", "maryland": "MD", "massachusetts": "MA", "michigan": "MI",
    "minnesota": "MN", "mississippi": "MS", "missouri": "MO", "montana": "MT",
    "nebraska": "NE", "nevada": "NV", "new hampshire": "NH", "new jersey": "NJ",
    "new mexico": "NM", "new york": "NY", "north carolina": "NC", "north dakota": "ND",
    "ohio": "OH", "oklahoma": "OK", "oregon": "OR", "pennsylvania": "PA",
    "rhode island": "RI", "south carolina": "SC", "south dakota": "SD", "tennessee": "TN",
    "texas": "TX", "utah": "UT", "vermont": "VT", "virginia": "VA", "washington": "WA",
    "west virginia": "WV", "wisconsin": "WI", "wyoming": "WY",
}
WIDE_AREAS = {"national", "nationwide", "international", "global", "worldwide"}
COUNTY_RE = re.compile(r"\b(county|parish|borough)\b", re.I)
LEVEL_BY_TYPE = {  # OpenStreetMap "osm_value" -> how wide the area is
    "country": "country", "state": "state", "province": "state", "region": "state",
    "county": "county", "city": "city", "town": "city", "village": "city",
    "hamlet": "city", "suburb": "city", "neighbourhood": "city", "quarter": "city",
    "municipality": "city", "borough": "city", "district": "city",
}
COUNTRY_NAMES = {"united states": ["united states", "u.s.", "usa"]}


def parse_area(label, details=None):
    """'Evanston, Cook County, Illinois, United States' ->
    {"level": "city", "city": "Evanston", "county": "Cook County", "state":
    "Illinois", "country": "United States", "lat": ..., "lon": ...}"""
    details = details or {}
    label = (label or "").strip()
    area = {"label": label, "level": "wide", "city": None, "county": None,
            "state": None, "country": None,
            "lat": details.get("lat"), "lon": details.get("lon")}
    parts = []
    for p in (x.strip() for x in label.split(",")):
        if p and p not in parts:
            parts.append(p)
    if not parts or label.lower() in WIDE_AREAS or details.get("source") == "scope":
        return area

    county = next((p for p in parts if COUNTY_RE.search(p)), None)
    us_state = next((p for p in parts if p.lower() in US_STATES), None)
    country = parts[-1] if len(parts) > 1 else None
    between = [p for p in parts[1:-1] if p != county] if len(parts) > 2 else []
    state = us_state or (between[-1] if between else None)

    level = LEVEL_BY_TYPE.get((details.get("type") or "").lower())
    if not level:  # unchecked or unknown type: guess from the shape of the label
        first = parts[0]
        if first == county:
            level = "county"
        elif first == us_state:
            level = "state"
        elif len(parts) == 1:
            level = "country"
        else:
            level = "city"
    area.update(level=level, county=county, state=state, country=country)
    if level == "city":
        area["city"] = parts[0]
    elif level == "state":
        area["state"] = parts[0]
    elif level == "country":
        area["country"], area["state"], area["county"] = parts[0], None, None
    elif level == "county" and not county:
        area["county"] = parts[0]
    return area


def normalize_profile(raw):
    raw = raw or {}
    return {
        "id": raw.get("id"),
        "name": raw.get("name") or "",
        "beats": parse_beats(raw.get("beat") if "beat" in raw else raw.get("beats")),
        "area": parse_area(raw.get("area"), raw.get("area_details")),
        "publication": raw.get("publication") or "",
        "publication_details": raw.get("publication_details") or {},
    }


# ------------------------------------------------------------ query plan ---
def _quote(term):
    return f'"{term}"' if " " in term and not term.startswith('"') else term


def build_search_plan(base_query, profile=None, max_queries=8, expand_beats=False):
    """The Bluesky queries for a run, each with the reason it is there.

    Bluesky search has no OR, so one query can't cover several places; each
    place gets its own query and the results are merged by URL. The topic is in
    every query, so a result is always about what was searched. With
    expand_beats the reporter's beat terms are also combined with their place
    (without the topic), which finds more but pulls in posts the classifier
    will mostly reject, so it is off by default."""
    plan = [{"q": base_query, "why": "your search"}]
    area = (profile or {}).get("area") or {}
    if profile and area.get("level") != "wide":
        places = []
        if area.get("city"):
            places += [area["city"], area.get("county")]
        elif area.get("county"):
            places.append(area["county"])
        elif area.get("state"):
            places.append(area["state"])
        elif area.get("country"):
            places.append(area["country"])
        for place in dict.fromkeys(p for p in places if p):
            plan.append({"q": f"{base_query} {_quote(place)}", "why": f"in {place}"})
        if expand_beats:
            anchor = area.get("city") or area.get("county") or area.get("state")
            for beat in profile["beats"][:3]:
                for term in beat["terms"][:2]:
                    q = f"{_quote(term)} {_quote(anchor)}" if anchor else _quote(term)
                    plan.append({"q": q, "why": f"{beat['label']} beat"})
    seen, out = set(), []
    for item in plan:
        if item["q"].lower() not in seen:
            seen.add(item["q"].lower())
            out.append(item)
    return out[:max_queries]


# --------------------------------------------------------- location tiers ---
TIER_LABELS = {
    0: "your city", 1: "your county", 2: "your state", 3: "your country",
    4: "no place named", 5: "somewhere else",
}
LOCAL_TIERS = (0, 1, 2)


def _word(text, term):
    return bool(term) and re.search(rf"(?<!\w){re.escape(term)}(?!\w)", text, re.I) is not None


def _abbr(text, abbr):
    # ", IL" only: a bare "IL" or "IN" matches ordinary words and headlines.
    return re.search(rf"[,(]\s*{abbr}(?![\w])", text) is not None


def _mentions_state(text, name):
    return _word(text, name) or _abbr(text, US_STATES.get(name.lower(), "--"))


def location_tier(text, area):
    """(tier, reason). 0 city, 1 county, 2 state, 3 country, 4 no place named,
    5 a different place (including a same-name town in another state, like
    Evanston, Wyoming for an Evanston, Illinois reporter)."""
    if not area or area.get("level") == "wide":
        return 0, "covers everywhere"
    text = text or ""
    state = area.get("state")
    state_hit = bool(state) and _mentions_state(text, state)
    other_states = [s for s in US_STATES
                    if s != (state or "").lower() and _mentions_state(text, s)]
    # Another state is named and none of the reporter's own: a same-name place elsewhere.
    clash = bool(other_states) and not state_hit

    county_hit = bool(area.get("county")) and _word(text, area["county"])
    if area.get("city") and _word(text, area["city"]):
        # The reporter's county in the same text confirms it is their city.
        if clash and not county_hit:
            return 5, f"names {area['city']}, but with {other_states[0].title()}"
        return 0, f"mentions {area['city']}"
    if county_hit:
        if clash:
            return 5, f"names {area['county']}, but with {other_states[0].title()}"
        return 1, f"mentions {area['county']}"
    if state_hit:
        return 2, f"mentions {state}"
    country = area.get("country") or ""
    if any(_word(text, n) for n in COUNTRY_NAMES.get(country.lower(), [country])):
        return 3, f"mentions {country}"
    if other_states:
        return 5, f"names {other_states[0].title()}"
    return 4, "names no place"


def beat_hits(text, profile):
    """Labels of the reporter's beats whose terms appear in the text."""
    return [b["label"] for b in (profile or {}).get("beats", [])
            if any(_word(text or "", t) for t in b["terms"])]


def post_text(post):
    """The words from a post, including what its link card, quote and images say."""
    return " ".join(post.get(k) or "" for k in
                    ("text", "link_title", "link_description", "quoted_text", "image_alt"))


def pitch_text(pitch):
    """Words from a pitch, including its source posts, for location and beat matching."""
    loc = pitch.get("location") or ""
    parts = [loc if not loc.lower().startswith("not stated") else "",
             pitch.get("headline", ""), pitch.get("summary", ""),
             pitch.get("response", ""), pitch.get("problem", "")]
    parts += [post_text(s) for s in pitch.get("sources", [])]
    return " ".join(parts)
