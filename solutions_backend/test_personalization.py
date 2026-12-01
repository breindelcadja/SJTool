"""Tests for profile matching, the search plan, the rank stage and /feed.
No network and no API keys: Bluesky, Claude and ClaimBuster are faked, but the
real classify(), group_posts(), draft_pitch(), verifier, ranking, database and
API code run.
Run:  python test_personalization.py"""
import os
import re
import tempfile
from types import SimpleNamespace

os.environ["DATA_DIR"] = tempfile.mkdtemp()
os.environ["ANTHROPIC_API_KEY"] = "test"
os.environ["CLAIMBUSTER_API_KEY"] = "test"
os.environ["CLAIMBUSTER_DELAY"] = "0"
os.environ["VERIFIER_OFFLINE"] = "1"

from fastapi.testclient import TestClient

import api
import config
import db
import factcheck
import make_pitches
import pipeline
import ranking
import reporter

AREA = "Evanston, Cook County, Illinois, United States"
CITY = {"type": "city", "lat": 42.04, "lon": -87.69}

# ------------------------------------------------------------ unit tests ---
ev = reporter.parse_area(AREA, CITY)
assert (ev["level"], ev["city"], ev["county"], ev["state"], ev["country"]) == \
    ("city", "Evanston", "Cook County", "Illinois", "United States"), ev
assert reporter.parse_area("Illinois, United States", {"type": "state"})["level"] == "state"
assert reporter.parse_area("Cook County, Illinois, United States")["level"] == "county"
assert reporter.parse_area("National", {"source": "scope"})["level"] == "wide"
assert reporter.parse_area("Paris, Île-de-France, France", {"type": "city"})["state"] == "Île-de-France"

tiers = {
    "Evanston, Illinois launched a new program": 0,
    "Evanston, IL launched a new program": 0,
    "Evanston, Wyoming launched a new program": 5,     # same name, other state
    "Cook County expands testing": 1,
    "Orange County, Florida adds a program": 5,
    "Chicago, IL residents get a new program": 2,      # only the state is named
    "The U.S. rolled out a new plan": 3,
    "A new mosquito program this week": 4,
    "Il programme est nouveau": 4,                      # "IL" must not count as Illinois
    "A program in Texas": 5,
}
for text, want in tiers.items():
    got = reporter.location_tier(text, ev)[0]
    assert got == want, (text, got, want)
assert reporter.location_tier("anything at all", reporter.parse_area("National", {"source": "scope"}))[0] == 0
assert reporter.location_tier("Orange County, Florida adds", reporter.parse_area(
    "Orange County, California, United States", {"type": "county"}))[0] == 5

prof = reporter.normalize_profile({"beat": "Housing, Public health, Other, Sports", "area": AREA,
                                   "area_details": CITY})
assert [b["id"] for b in prof["beats"]] == ["housing", "public-health", "sports"], prof["beats"]
assert reporter.beat_hits("Eviction help for renters", prof) == ["Housing"]
assert reporter.beat_hits("Nothing relevant here", prof) == []

plan = reporter.build_search_plan('"dengue response"', prof)
assert [p["q"] for p in plan] == ['"dengue response"', '"dengue response" Evanston',
                                  '"dengue response" "Cook County"'], plan
assert len(reporter.build_search_plan("dengue", prof, expand_beats=True)) == 8
assert len(reporter.build_search_plan("dengue", prof, max_queries=2, expand_beats=True)) == 2
assert [p["q"] for p in reporter.build_search_plan(
    "dengue", reporter.normalize_profile({"beat": "Housing", "area": "National",
                                          "area_details": {"source": "scope"}}))] == ["dengue"]
assert [p["q"] for p in reporter.build_search_plan("dengue", None)] == ["dengue"]
print("unit tests passed")

# ----------------------------------------------------------------- fakes ---
POSTS = [
    {"created_at": "2026-11-01T10:00:00Z", "author": "a.bsky.social", "url": "https://bsky.app/profile/a/post/1",
     "text": "The Evanston, Illinois health department launched a new mosquito program this week."},
    {"created_at": "2026-11-02T10:00:00Z", "author": "b.bsky.social", "url": "https://bsky.app/profile/b/post/2",
     "text": "Evanston, Wyoming launched a new mosquito control program this month."},
    {"created_at": "2026-11-03T10:00:00Z", "author": "c.bsky.social", "url": "https://bsky.app/profile/c/post/3",
     "text": "Texas officials rolled out a new mosquito spraying program in three counties."},
    {"created_at": "2026-11-04T10:00:00Z", "author": "d.bsky.social", "url": "https://bsky.app/profile/d/post/4",
     "text": "A new volunteer mosquito program started this week, organizers said."},
    {"created_at": "2026-11-05T10:00:00Z", "author": "e.bsky.social", "url": "https://bsky.app/profile/e/post/5",
     "text": "Cases are up again in Evanston. Terrible."},
]
for p in POSTS:
    p.update(likes=0, reposts=0, replies=0, link_title="", link_description="")


class FakeClaude:
    """Answers the way the real tools are shaped, so the real code runs."""
    calls = []

    def __init__(self):
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kw):
        tool = kw["tools"][0]["name"]
        text = kw["messages"][0]["content"]
        FakeClaude.calls.append(tool)
        if tool == "record_groups":     # every post is its own response
            n = text.count("<post number=")
            out = {"groups": [{"post_numbers": [i], "existing_pitch_id": "", "reason": "x"}
                              for i in range(1, n + 1)]}
        elif tool == "record_label":
            out = ({"label": "solution", "confidence": "high", "reason": "Names a program."}
                   if "program" in text else
                   {"label": "not_solution", "confidence": "high", "reason": "Case counts."})
        elif tool == "record_ranking":
            blocks = text.split("<pitch id=")[1:]
            out = {"pitches": [{"id": re.match(r'"([^"]+)"', b).group(1),
                                "relevance": "low" if "Wyoming" in b else "high",
                                "reason": "Fits your beat."} for b in blocks]}
        else:                            # a pitch
            loc = ("Evanston, Wyoming" if "Wyoming" in text else
                   "Evanston, Illinois" if "Evanston, Illinois" in text else
                   "Texas" if "Texas" in text else "Not stated in posts")
            out = {f: "x" for f in make_pitches.TEXT_FIELDS}
            out.update(headline=f"Mosquito program ({loc})", summary=f"A program. {loc}.",
                       location=loc, beat="Public health")
            out.update({f: ["a", "b"] for f in make_pitches.LIST_FIELDS})
            out["to_verify"] = ["The program started this week."]
            out.update({f"check_{k}": True for k in make_pitches.USEFULNESS_CHECKS})
        return SimpleNamespace(content=[SimpleNamespace(type="tool_use", name=tool, input=out)])


QUERIES = []


def fake_search(q, *a, **k):
    QUERIES.append(q)
    return iter(POSTS)


class FakeResp:
    ok, status_code, headers = True, 200, {}
    def __init__(self, data): self._d = data
    def json(self): return self._d


def fake_request(method, url, **kw):
    if "score/text" in url:
        return FakeResp({"results": [{"index": 0, "score": 0.7, "text": kw["json"]["input_text"]}]})
    return FakeResp({"justification": []})


pipeline.make_client = FakeClaude
pipeline.login = lambda h, p: "token"
pipeline.search_posts = fake_search
factcheck.requests.request = fake_request

PROFILE = {"name": "Jane Doe", "email": "jane@example.com", "beat": "Public health, Housing",
           "area": AREA, "area_details": CITY, "publication": "Evanston RoundTable",
           "publication_details": {"source": "website"}}

with TestClient(api.app) as client:
    # --- a profile can be saved and read back (without the email)
    pid = client.post("/profile", json=PROFILE).json()["id"]
    got = client.get(f"/profile/{pid}").json()
    assert got["area"]["city"] == "Evanston" and "email" not in str(got), got
    assert client.get("/profile/nope").status_code == 404
    assert client.get("/feed", params={"profile_id": "nope"}).status_code == 404

    # --- a personalized run: several queries, merged, pitched and ranked
    r = client.post("/runs", json={"topic": "mosquito", "profile_id": pid, "max_results": 60})
    assert r.status_code == 202, r.text
    run1 = r.json()["run_id"]
    assert QUERIES == ["mosquito", "mosquito Evanston", 'mosquito "Cook County"'], QUERIES
    info = client.get(f"/runs/{run1}").json()
    print("run1:", info["status"], info["counts"])
    assert info["status"] == "done", info
    assert info["counts"]["posts"] == 5, "same posts from 3 queries must merge to 5"
    assert [q["q"] for q in info["stage_results"]["search"]["queries"]] == QUERIES
    assert info["counts"]["pitches"] == 4 and info["counts"]["hidden"] == 0, info
    rank = info["stage_results"]["rank"]
    # Pitches 1 and 4 are rated; 2 (Evanston WY) and 3 (Texas) are elsewhere and touch no beat.
    assert (rank["rated"], rank["skipped_elsewhere"], rank["failed"]) == (2, 2, 0), rank

    # --- the feed: local first, same-name town last, reasons shown
    feed = client.get("/feed", params={"profile_id": pid}).json()["pitches"]
    heads = [p["headline"] for p in feed]
    print("feed:", heads)
    assert len(feed) == 4 and heads[0].endswith("(Evanston, Illinois)"), heads
    assert feed[0]["location_match"] == "your city" and feed[0]["rated_by_ai"] is True
    assert feed[1]["location_match"] == "no place named", feed[1]
    wyoming = next(p for p in feed if "Wyoming" in p["headline"])
    assert wyoming["location_match"] == "somewhere else" and not wyoming["rated_by_ai"]
    assert feed.index(wyoming) >= 2
    assert feed[0]["pitch_sources"] and feed[0]["check_note"].startswith("Verifier:")
    assert len(client.get("/feed", params={"profile_id": pid, "limit": 2}).json()["pitches"]) == 2

    # --- ranking again changes nothing and calls Claude zero times
    FakeClaude.calls.clear()
    again = ranking.rank_profile(pid, FakeClaude())
    assert again["rated"] == 0 and again["unchanged"] == 2 and not FakeClaude.calls, again

    # --- changing the beats re-rates (the fingerprint changed)
    client.post("/profile", json={**PROFILE, "id": pid, "beat": "Housing"})
    FakeClaude.calls.clear()
    assert client.post(f"/profile/{pid}/rank").status_code == 202
    assert FakeClaude.calls == ["record_ranking"], FakeClaude.calls
    assert all(row["profile_fp"] == ranking.profile_fingerprint(
        reporter.normalize_profile(db.get_profile(pid))) for row in db.get_rankings(pid).values())

    # --- pitch_scope=local only pays for pitches inside the area
    QUERIES.clear()
    run2 = client.post("/runs", json={"topic": "mosquito", "profile_id": pid,
                                      "pitch_scope": "local"}).json()["run_id"]
    info = client.get(f"/runs/{run2}").json()
    assert info["counts"]["pitches"] == 1 and info["stage_results"]["pitch"]["held_back"] == 3, info
    assert len(client.get("/feed", params={"profile_id": pid}).json()["pitches"]) == 4, \
        "the same post pitched in two runs must appear once"

    # --- a profile sent inline is saved and used
    run3 = client.post("/runs", json={"topic": "mosquito", "profile": {**PROFILE, "id": "site-made-id"}}).json()["run_id"]
    assert client.get(f"/runs/{run3}").json()["params"]["profile_id"] == "site-made-id"
    assert db.get_profile("site-made-id")["area"] == AREA

    # --- no profile, or an unknown one: the run works, just not personalized
    for body in ({"topic": "mosquito"}, {"topic": "mosquito", "profile_id": "supabase-uuid"}):
        QUERIES.clear()
        rid = client.post("/runs", json=body).json()["run_id"]
        info = client.get(f"/runs/{rid}").json()
        assert QUERIES == ["mosquito"] and info["status"] == "done", (body, info)
        assert info["stage_results"]["rank"]["skipped"], info
        assert info["params"]["profile_id"] is None

    # --- with AI ranking off, the feed still works from the rule of thumb
    config.RANK_WITH_CLAUDE = False
    pid2 = client.post("/profile", json=PROFILE).json()["id"]
    feed2 = client.get("/feed", params={"profile_id": pid2}).json()["pitches"]
    assert len(feed2) == 4 and not any(p["rated_by_ai"] for p in feed2)
    assert feed2[0]["headline"].endswith("(Evanston, Illinois)"), feed2[0]
    assert client.post(f"/profile/{pid2}/rank").status_code == 409
    config.RANK_WITH_CLAUDE = True

    # --- a national reporter sees everything as in-area
    nat = client.post("/profile", json={**PROFILE, "area": "National", "area_details": {"source": "scope"}}).json()["id"]
    assert {p["location_tier"] for p in client.get("/feed", params={"profile_id": nat}).json()["pitches"]} == {0}

print("\nAll checks passed.")
