# Sponsor Recommendation

This Django application helps a brand discover YouTube creators, inspect reviewed evidence, request quotes and track confirmed outreach. See the [pilot backlog](https://github.com/PraveenPandey987/Sponsor_recommendation/issues).

## Local setup

Use Python 3.12 or later. From the repository root, create and activate a virtual environment.

**Windows PowerShell**

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
```

**macOS or Linux**

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e ".[dev]"
```

## Development commands

| Task | GNU Make | Python equivalent |
|---|---|---|
| Install development dependencies | `make install` | `python -m pip install -e ".[dev]"` |
| Lint | `make lint` | `python -m ruff check .` |
| Format | `make format` | `python -m ruff format .` |
| Verify formatting | `make format-check` | `python -m ruff format --check .` |
| Check Django configuration | `make django-check` | `python manage.py check` |
| Run tests | `make test` | `python -m pytest` |
| Start the local server | `make run` | `python manage.py runserver` |

Run `make check` for linting, formatting verification, Django checks and pytest together. The Makefile uses the active environment’s `python`. To select another interpreter, pass `PYTHON=/path/to/python`.

Open `http://127.0.0.1:8000/health/` for process liveness. It returns `{"status":"ok"}`.

## Run the browser pilot

1. Install the development dependencies above. Run `python manage.py migrate` and create the initial administrator with `python manage.py createsuperuser`. Follow [Account setup](docs/accounts.md) for owner sign-up, lead approval and password recovery.
2. If the ignored `.env` file is missing, copy `.env.example` to `.env`. Set a shared random `DJANGO_SECRET_KEY`, `YOUTUBE_API_KEY`, `GEMINI_API_KEY` and an available Gemini Flash model in `GEMINI_MODEL`. Process environment variables take priority. Restart both processes after changes.
3. Configure `PILOT_SOURCE_POLICIES` as one line of JSON. Each enabled source (`youtube`, `sponsorblock`, `transcript`, `audio`, `gemini`) needs approved uses and a positive retention period in days. An empty object disables live retrieval. See the example entry in `.env.example`. Only allow extraction, display or export when permitted.
4. For timed speech, configure an authorized transcript endpoint or a YouTube OAuth token with permission to download the relevant caption tracks. Optional authorized audio can be transcribed by Gemini Flash. The example file documents the endpoint responses. For missing speech, you can also enable direct Gemini video checks below.
5. Start `python manage.py runserver` and `python manage.py work_discovery` in separate terminals with the same environment and database. Schedule `python manage.py expire_evidence` to purge expired observations. Use `work_discovery --once` to drain currently runnable work in a local check.
6. Sign in at [the portal](http://127.0.0.1:8000/portal/). Select **New brief**, confirm the campaign and select **Find creators**. A staff lead or assigned reviewer uses **Review** to check evidence, correct claims and verify business contacts. A calibrated, frozen profile is required for reviewed delivery. Reserve the fixture profile for automated tests.
7. From the staff publication queue, preview and publish the reviewed supply. Owners open **View shortlist**, record recognition and inspect the evidence. Opening a contact route never records a send. Use **Record outreach** after sending a pricing inquiry. The lead can inspect the pilot report at `/portal/report/`.

The full test suite requires Google Chrome accessible to Playwright. Run `python -m pytest contracts/e6/portal_contract.py contracts/e6/cards_browser.py` for the three browser cases alone. These exercise the real web application against recorded provider responses, without live API credentials.

### Optional public YouTube video checks

To let Gemini review public video URLs, add `"gemini_video":{"uses":["retrieve","derive","display"],"ttl_days":30}` inside `PILOT_SOURCE_POLICIES` with your approved retention period. Keep the existing YouTube, SponsorBlock and Gemini entries. The worker checks permission to extract the inputs and to derive and display results. Use a model with [YouTube URL input](https://ai.google.dev/gemini-api/docs/video-understanding#youtube). Apply migrations and restart both processes. This path uses the existing Gemini key and needs no caption OAuth token.

The worker prefers available timed captions and authorized audio. For missing speech it sends the public URL, relevant targeting fields and any SponsorBlock time bounds to Gemini. With no markers it requests the whole video. Missing audio, incomplete responses and invalid timestamps stay unverified. A clip with no disclosure cannot clear the rest of the video. Before approving a proposal, listen to the original playback, verify each quoted disclosure and product, and check any whole-video findings. Correct errors or abstain.

For a previously screened creator with insufficient sponsorship coverage, open **Review creator evidence** and choose **Recheck with Gemini**. Only an unreviewed, uncorrected assessment on an unpublished brief is eligible. This queues one creator at the original cutoff. The page shows saved video results and automatic retry times, then opens the updated assessment. A saved result can cover just one clip. The separate assessable count determines sponsorship coverage.

New collections also use this option. A creator can have 50 sampled videos and several clips per video. Successful checks are reused while valid for the same inputs, model and brief revision. Video requests count toward the shared per-brief `gemini` request limit in `PILOT_READ_BUDGETS`. This counts requests, and a long video can cost more than a short one.

## Pilot enrollment and discovery API

For pilot preparation, see [human calibration and Gemini replay](docs/pilot-readiness.md), [worker budgets, scheduled reconciliation and restore checks](docs/operations.md), and [the optional taxonomy and retrieval experiment](docs/retrieval.md).

Run `python manage.py migrate`, create a local staff account with `python manage.py createsuperuser`, and start the server. Sign in at `/accounts/login/`. SQLite is the local default. To use PostgreSQL, install `.[postgres]` and set the standard libpq environment variables, including `PGDATABASE`. Set a stable `DJANGO_SECRET_KEY` when running multiple web processes.

1. As the owner, GET `/api/briefs/` for a CSRF cookie, then POST a JSON brief to the same endpoint. Include the session cookie and the `X-CSRFToken` header on writes. Required enrollment fields are `brand`, `cohort` (established or zero_to_one) and `niche`. The staff-only `/api/roster/` reports all enrollments against the pilot targets.
2. PATCH draft details at `/api/briefs/{id}/`. Supply product, category, price_tier, buyer, problem, activity, region, languages, placement_format, boundary, in_scope and out_of_scope. Supply rivals and prior_shortlist as lists. Use language codes such as `hi`. Enter problem and activity phrases in the primary buyer language. For each additional language supply `search_phrases`, for example `{"hi":{"problem":"कलाई में दर्द","activity":"घर पर कोडिंग"}}`.
3. POST `{}` to `/api/briefs/{id}/approve/`. Invalid fields return HTTP 422 and a field-level error. Approval freezes the brief.
4. From the project shell run `python manage.py discover_brief ID` to search both tracks. For live YouTube search configure `YOUTUBE_API_KEY`. Use `--track A` or `--track B` for a single track, and `--pages N` to change the live page budget per query. A failed provider call returns a command error. Rerunning retains unique query/video hits.
5. GET `/api/briefs/{id}/candidates/` as the campaign owner. Each creator has its original queries, dated videos, and track-specific evidence. After qualification the same endpoint returns its provisional bucket or exclusion reasons.

For deterministic, offline runs use `--recording path/to/search.json`. Each row has `query`, `language` and `results`; each result supplies `channel_id`, `video_id`, `published_on` (ISO date) and `title`. Optional fields include timestamp in seconds, disclosure, advertiser, product, reviewed_on and fit_evidence. Live description parsing recognizes explicit “Sponsored by … for …” lines. Timestamped segment evidence can also come from recorded imports.

The [E1 end-to-end contract](contracts/e1/test_owner_discovery.py) uses a real HTTP server, session and CSRF checks, a database and the discovery command, with recorded search responses. It runs in the default pytest suite. CI checks its Git blob against the test-first baseline. An intentional change to the parent acceptance contract requires updating the test and its fingerprint together.

## E2 qualification

After discovery, run `python manage.py assess_candidate BRIEF_ID CHANNEL_ID observations.json`. This operator command evaluates reviewed observations against the approved brief. It accepts candidates discovered by either search track. The example below shows one video in the input format. For an assessment, supply the channel inventory for the six-month window plus enough older uploads to extend a sparse sample toward 30, or the remaining lifetime inventory.

```json
{
  "brief_id": 1, "channel_id": "C", "channel_created": "2025-11-03", "as_of": "2026-07-01",
  "inventory_complete": true,
  "uploads": [{
    "video_id": "V1", "published_on": "2026-04-01", "language": "hi",
    "format": "Long-form", "views": 1200, "relevant": true,
    "spoken_reviewed": true,
    "placements": [{"paid": true, "advertiser": "R", "product": "cleanser",
                    "disclosure": "Paid collaboration with R", "timestamp": 90,
                    "scope": "direct", "reviewed_on": "2026-06-30"}],
    "comment_status": "complete", "available_top_level": 1,
    "comments": [{"id": "c1", "author": "scoped-viewer-key", "published_at": "2026-04-02T00:00:00Z",
                  "text": "Where can I buy this?", "buying_intent": true}]
  }]
}
```

Use ISO calendar dates (`YYYY-MM-DD`). The cutoff excludes uploads on that date. The command treats each packet as the operator’s complete inventory snapshot as of that date and rejects packets explicitly marked incomplete. Keep video IDs unique. The operator supplies verified placement format, brief-specific relevance and buying-intent labels. Set `spoken_reviewed` only after checking spoken disclosures. An explicit paid disclosure with an identified advertiser can establish assessability independently. A plausible multi-category advertiser with an unknown promoted product remains unresolved. Use `plausible_direct: true` for such a company when it is absent from the original rival list.

Provide timestamps with an offset and a stable, brief-scoped author key for distinct counting. Add `parent_id` to replies. For a complete comment sample, provide all available top-level comments or at least the newest 100 and the known total. Mark incomplete retrieval `partial`; other states are `disabled` and `unavailable`. The stored assessment retains sample depths and supporting video/comment IDs. Author keys are used in memory for deduplication.

The candidate response includes the actual review span, video IDs, reach per format, assessable fraction, language breakdown, observed intent, reasons and dated adjacent-sponsor badges. A missing bucket means either pending assessment or ineligible; inspect `qualification` to distinguish them. Recorded revisions are scoped to one candidate. Replaying identical results reuses a revision, and processing an older cutoff preserves the more recent projection. A provisional bucket still requires the later contact and card checks before delivery.

The [E2 end-to-end contract](contracts/e2/qualification_contract.py) exercises both discovery tracks, the assessment command and the owner’s HTTP response. Changing a single commenter identity switches qualification from Bucket 2 to ineligible. CI checks the original contract fingerprint and runs E1 and E2 in the default suite.

### Calibrate and rank an approved brief

1. Prepare a scoring package from the pilot lead’s human-labeled reference videos. The [synthetic test package](contracts/e3/fixture_profile.json) illustrates the JSON fields. Supply the selected niches, regional language strata, both formats, dated examples, fit judgments, extraction version and effective date. Count anchors use raw distinct-commenter counts and are interpolated in log1p space. Rate anchors use distinct commenters per 1,000 sampled views. The pilot lead chooses the anchors after reviewing the real reference set.
2. Run `python manage.py scoring_profile validate package.json`. Use `draft` to save a complete package for review. After approval, run `python manage.py scoring_profile freeze package.json`. Run `python manage.py scoring_profile replay VERSION` to inspect each stored example. Frozen versions can be replayed, and revisions require a new version identifier.
3. Prepare one fit review per currently eligible channel. Use the assessment ID printed by `assess_candidate`, a video ID from that assessment’s sponsorship sample, a rubric label, and one approved sentence explaining the match to the brief’s buyer, problem and activity. For example:

   ```json
   {"brief_id": 1, "reviews": {"channel-A": {"assessment_id": 7, "label": "strong", "video_id": "video-A", "sentence": "This Hindi video shows programmers how to manage wrist pain while coding."}}}
   ```

4. Run `python manage.py rank_brief BRIEF_ID VERSION reviews.json`. The operator receives JSON with the assessment and profile identifiers, score breakdowns, dated fit videos and ranks. Ties use channel ID in ascending order. A stale assessment ID or missing review identifies a packet that needs correction.

The brand card projection accepts the stored recognition response and exposes the within-bucket rank and reviewed fit evidence after recognition. Delivery, recognition storage and contact routes belong to E4. The [E3 end-to-end contract](contracts/e3/ranking_contract.py) freezes a fixture, qualifies creators from reviewed inventories and exercises both ranking runs through the operator commands.

### Review and deliver a shortlist

Apply the migrations before serving the app. Staff act as pilot leads. A lead can assign a non-staff reviewer through the brief’s `reviewers` relation. Use authenticated Django sessions and include the CSRF token on writes.

1. Open `GET /api/reviews/ASSESSMENT_ID/` as a lead or assigned reviewer. Select a dated fit video and supply its ID as the `video_id` query parameter to retrieve the source checklist. Inspect the creator identity, fit video, paid placements and original comment links. Verify the business contact and its public source.
2. POST the decision to `/api/reviews/ASSESSMENT_ID/decision/`. Supply `profile_version`, verified `name` and `handle`, the E3 `fit` review, offset-aware `started_at` and `finished_at`, the URLs in `checked_links` and the distinct evidence URLs in `confirmed_comments`. The `contact` object contains `type` (business_email, management_form or business_dm), `value`, `source` and `verified_on`. Check the source and any destination URL. Supply null for a missing route. Inspect the returned status and missing links. Only complete reviews enter allocation.
3. To correct a finding, post `{"action":"correct","reason":"…","inventory":{…}}` to the same endpoint. The inventory is a complete E2 packet with the original brief, channel and cutoff. Review the replacement assessment if it still qualifies. Stale decisions return HTTP 409.
4. A lead publishes with `POST /api/briefs/BRIEF_ID/delivery/` and `{"profile_version":"VERSION"}`. An optional `reason` records additional context for a shortfall. The first request finalizes the outcome, including an undelivered outcome when no slots qualify. Retries return the same snapshot. The UTC delivery timestamp is the input to the pilot’s IST calendar window.
5. The owner can retrieve the published delivery ID from `GET /api/briefs/BRIEF_ID/delivery/` and open `/api/deliveries/DELIVERY_ID/cards/`. Each first reveal asks for Yes, No or Unsure. The JSON equivalents are `GET /api/deliveries/DELIVERY_ID/slots/`, `GET /api/slots/SLOT_ID/` and `PUT /api/slots/SLOT_ID/recognition/` with `{"response":"No"}`. Repeating the same response succeeds. A conflicting response returns HTTP 409. The original prior-shortlist match remains available separately for attribution.

The [locked E4 contract](contracts/e4/shortlist_contract.py) exercises review, a ten-slot delivery split 2/8, recognition, evidence reveal and an idempotent delivery retry.

### Confirm outreach and read the pilot report

E5 uses the Django session and the pilot database. It runs locally and in CI without an external API key.

- As the campaign owner, POST to `/api/slots/SLOT_ID/outreach/` with a CSRF token, a stable `Idempotency-Key` header and the actual send details, for example `{"pricing_inquiry_sent":true,"sent_on":"2026-07-14","channel":"business DM"}`. Reuse the key for a retry and use a fresh key for another send. Confirmations can be entered before answering the recognition prompt. Distinct in-window brand/creator pairs count once across all channels. The true-discovery metric also requires an explicit No and a clear prior-shortlist check.
- Open `/api/briefs/BRIEF_ID/outcome/` as the owner or a lead to see the brand result. Delivery starts Day 1 in Asia/Kolkata. A July 1 delivery accepts sends through July 14 inclusive and closes at midnight on July 15. All delivered brands count, including short and unread lists. Three true requests pass, with at least one from Bucket 2 when both buckets were delivered.
- As a pilot lead, GET `/api/pilot/report/` for coverage, pass rates, primary and secondary bucket rates, rank-level results, and Track B diagnostics. A rate includes its numerator and denominator. A zero denominator has a null rate. Reports are provisional while enrollments or delivery windows remain open. The Track B decision uses individual zero-to-one brands once at least two have resolved.
- Both reads support `as_of` as an offset-aware timestamp or an IST date. A past date includes the whole local day. A report includes only sends and recognition recorded by that instant. For pre-E5 enrollments the migration uses the earliest surviving qualification or delivery timestamp, or migration time when neither exists. Legacy diagnostic rows identify the available evidence. New publications freeze their coverage, exclusion reasons and review duration.
- A view means a revealed card entered the owner's viewport. The page sends one event per visible card per page load to `POST /api/slots/SLOT_ID/views/`. An API client can send `{"event_id":"stable-open-id"}` for the same action. Retries reuse the event ID. Views contribute to engagement diagnostics independently of send counts.

For first-discovery credit, the send date must be on or after the IST recognition date and the owner must have recorded recognition by the time of confirmation. The send form captures a calendar date, so it cannot resolve the time of day of a same-day send.

The [locked E5 contract](contracts/e5/outcomes_contract.py) drives the owner and lead HTTP paths from ten enrollments through five deliveries to three passing brands.
