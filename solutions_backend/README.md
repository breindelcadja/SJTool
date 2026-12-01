# Solutions pipeline backend

Wraps your four scripts into one service. The editorial logic is unchanged:
`classify_solutions.py` and `make_pitches.py` are imported as-is, so editing their
INSTRUCTIONS still changes behavior. SQLite replaces the loose CSV/JSON files.

    search (bskysearch) -> classify -> verify -> pitch -> factcheck (ClaimBuster)
          |                   |          |         |           |
          +------------------ solutions.db (data/) ------------+  <- every stage reads and writes here

- classify and pitch are Josie's classify_solutions.py and make_pitches.py (the
  newer versions: they read link, quoted-post and image details, and combine
  posts about the same response into one pitch). add_link_details.py supplies
  those details during the search.
- verify runs Inaaya's bluesky-verifier (../bluesky-verifier) through verify.py.
  It tiers each solution (Strong lead, Promising, Early signal, Flagged, Myth);
  Flagged and Myth posts get no pitch and never reach the page. It needs no keys.
- To put it online, see ../deploy/make_space.py.

## Run it
    pip install -r requirements.txt
    cp .env.example .env        # fill in keys
    python test_pipeline.py     # offline check, no keys needed
    uvicorn api:app --reload    # web UI at http://127.0.0.1:8000, API docs at /docs

    curl -X POST localhost:8000/runs -H 'content-type: application/json' \
      -d '{"topic":"dengue","query":"\"dengue response\"","max_results":100,"limit":5}'
    curl localhost:8000/runs/1                 # status + counts
    curl localhost:8000/runs/1/pitches?rating=high
    curl localhost:8000/runs/1/pitches/<pitch_id>

`limit` caps items per stage, so a first run is cheap. Re-running (`POST /runs/{id}/resume`)
only does unfinished work and retries failures.

The browser interface is served by the same FastAPI app. It starts a search, follows
the run through its pipeline stages, and shows solution posts with their Bluesky and
linked article sources. Existing databases are upgraded to save link-card URLs.

## Changes to your scripts
Only `bskysearch.py`: it now saves link-card title/description (the classifier and pitch
scripts already read those columns, but nothing was producing them), raises an exception
instead of calling `sys.exit` so a server can survive it, and the example credentials in
its docstring are placeholders.

## ClaimBuster: what it can and can't tell you
It scores how check-worthy each claim is and finds similar claims fact-checkers already
checked. It does not say whether a claim is true. Results are triage for reporters. The
claims come from each pitch's `to_verify` list.

## Not built yet
`find_evidence.py` and `grade_pitches.py` (named in make_pitches.py's messages) weren't
uploaded. Add them as a stage in `pipeline.STAGE_FUNCS`.
Before exposing this beyond localhost: add auth to the API, and swap BackgroundTasks for
a job queue (RQ/Celery) if runs get long or numerous.

`check_accuracy.py`: `POST /runs/{id}/export`, then
`python check_accuracy.py --results data/run_1/solutions_results.csv --sheet data/run_1/accuracy_sheet.csv`

# Command to run: Cheapest first test (search + classify only, no pitches, no ClaimBuster):
    python3 run_search.py dengue --query '"dengue response"' --max 50 --stages search classify


## Personalized search and feed

A reporter's onboarding profile (beats, area, publication) is saved with
`POST /profile` and used three ways:

1. **Search plan.** `POST /runs` with `profile_id` (or `profile`) searches the topic
   plus the topic in the reporter's city and county, merged by URL. Add
   `expand_beats` to also search beat terms in their place (finds more, mostly
   off-topic). The queries used are in the run's `stage_results.search.queries`.
2. **Location tiers** (`reporter.py`): city, county, state, country, no place
   named, or somewhere else (including a same-name town in another state).
   `pitch_scope: "local"` skips pitching posts outside the area.
3. **Rank stage** (`ranking.py`): Claude rates beat fit using the computed tier;
   `GET /feed?profile_id=...` orders local pitches first. Without ratings
   (`RANK_WITH_CLAUDE=0`) the feed uses a free rule of thumb.

Test: `python test_personalization.py` (offline). CLI:
`python run_search.py dengue --profile-file me.json --pitch-scope local`.
Limits: tiers need a place name in the text, and nearby places (a suburb, the big
city next door) count as "no place named" until aliases are added.
