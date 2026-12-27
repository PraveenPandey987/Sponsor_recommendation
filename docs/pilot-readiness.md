# Pilot calibration and release

The pilot lead uses a small, approved set of real examples to decide whether a frozen scoring profile is ready. A sample produces extractor measurements. Release requires a human decision and a successful rerank. The repository’s numerical examples are test fixtures. The lead supplies the real fit, count and rate anchors.

## Collect human answers locally

Use the staff **Pilot examples** link in the review queue. The page presents one original comment, title or description at a time, without displaying any model predictions. The reviewer chooses a judgment, the primary language, whether the speaker or writer switches languages, and the video format. Open the original video to confirm an unknown format. Skip uncertain cases and return later. The **Unclear** choice means the disclosure itself is ambiguous.

Saving records the signed-in account and elapsed seconds since opening that example, rounded to a minimum of one second. Reopen the example if you take a break. The form expires after two hours. Saved judgments are final and separate from creator qualification, outreach and release approval.

To prepare a set, use the approved brief ID and existing source observation IDs. Each argument names a task, observation and selector. For a comment, use its original comment ID on the comments observation. For the other two tasks use the video observation. The following IDs are illustrative.

```sh
python manage.py pilot_examples 7 --add fit:84:title --add sponsorship:85:description --add intent:93:COMMENT_ID
python manage.py pilot_examples 7
```

The second command reports coverage gaps, earliest expiry, export permission and the number of qualified creators with exportable evidence. Neither command contacts providers. The queue pins the original observations and brief revision. Repeating the selection preserves existing answers. Expired or withdrawn observations become unavailable, and the evidence purge removes their linked examples.

Once the lead has approved use and export of these records, the operator can populate the manifest’s `cases` from `reviewed_cases(brief)` in `sponsor_recommendation.pilot.reference_review`. This requires permission on both the saved source and current policy. Every linked case is checked against the original human answer on sample, replay and freeze. A verified format can resolve an unknown format for this evaluation only. It does not change a creator’s reach or rewrite the source. If permission was absent when the observations were collected, arrange a permitted collection and fresh reviews. Never edit historical permission records to enable release.

The first set may leave gaps. Select additional examples as needed for the required languages, niches, disclosure outcomes and fit labels. At least three distinct qualified reference creators are needed for the three fit strengths, plus a fourth qualified creator for the stability check. The operator still needs the human-selected scales, source approval record and lead decision described below.

## Prepare the reference set

1. Select the campaign niches and regional languages before looking at model results. Include Long-form and Shorts, a code-switched example, positive, negative and ambiguous paid disclosures, relevant and off-topic buying comments, and weak, moderate and strong fit examples. Record the buyer, problem and activity for each profile example. Reserve one additional qualified creator to challenge the ranking order.
2. Ask the source owner or responsible lead which observations you may send to Gemini and which derived labels you may retain. Record the approval reference, lead username, permitted source names and expiry. The data operator must enable the corresponding source and Gemini policies in the application. Use records from an approved brief with unexpired permissions. A dated YouTube description supports a sponsorship judgment directly. Spoken extracts need a permitted passage from a transcript or audio source.
3. Before running the model, have a person review each excerpt in its original language. Give each case a unique ID, a task label, the reviewer name, the language and whether the wording switches languages. Record actual review time in seconds. For sponsorship, label paid evidence positive, clear absence in that excerpt negative, and uncertain evidence ambiguous. For intent use relevant or off_topic. Fit uses weak, moderate or strong. An unsubstantiated disclosure remains an abstention for manual review.
4. Ask the operator for the stored observation IDs and current qualified assessment IDs. For a source selector use `title` or `description` on a YouTube video, the original top-level comment ID on a YouTube comments observation, or `passage` on a stored audio or transcript observation. Keep inputs and generated records in an access-controlled local folder under the approval’s retention terms. The application verifies source attribution before sampling and replay.
5. Fill in the manifest. Use the [starter manifest](pilot-manifest.example.json) for field names. It contains a single illustrative case and cannot pass readiness. Replace the draft with the pilot data. Under `profile`, provide your reviewed scales and one dated fit example per reference creator, using the [scoring package format](../contracts/e3/fixture_profile.json). Supply a distinct pilot version, both selected languages and niches as applicable, and the production prompt version (`pilot-1`). Each example's distinct count and rate must match its stored intent assessment. Supply one matching fit case per example. Keep the unrelated creator outside the reference set.

## Run the sample

The operator configures a Gemini API key and a stable `DJANGO_SECRET_KEY` in the local environment. The source policies for the approved inputs must allow extraction, derivation and export of the evaluation labels. Gemini needs retrieval, derivation and export. A plain YouTube description or comment already in the database needs no caption credential. Set the requested model ID and the exact expected provider response version ahead of the run. A version mismatch stops the sample.

```sh
python manage.py pilot_readiness sample private/manifest.json --recording private/sample.json
python manage.py pilot_readiness replay private/manifest.json --recording private/sample.json
```

The signed recording contains outcomes, source revision identifiers and model versions. The signing key stays on the deployment. Replay uses the same database and key, works offline and checks current permissions. The report groups matches, errors and abstentions by task and language. It includes the human and model labels, disputed case IDs, source coverage and total review time.

## Decide and freeze

Examine each dispute. Record who adjudicated it, the action and the reason. Use `retain_reference` when review confirms the reference label. With `correct_reference` or `exclude`, update the sample to reflect that finding, preserve the prior audit locally, and collect a new signed recording. Changes to the source permission, original labels, reference set, profile or version pins require a new recording. A wrong prediction can be accepted only through an explicit, documented adjudication. The pilot lead chooses the release decision after inspecting the measured errors.

```json
{
  "adjudications": {
    "comment-04": {"by": "reviewer-name", "decision": "retain_reference", "reason": "The question asks where to buy the ring, outside the approved product boundary."}
  },
  "release": {"by": "lead-username", "decision": "approve", "reason": "Reviewed disagreements in both formats and the selected languages."}
}
```

```sh
python manage.py pilot_readiness freeze private/manifest.json --recording private/sample.json
```

The command ranks the actual assessments using the production scorer, adds the unrelated creator, and checks each reference creator’s score and relative order within its bucket. A successful freeze stores the release report inside the immutable profile and returns `ready: true`. Replay returns that status only while the recorded inputs still match and their permissions remain active. Use a new profile version for later releases. The existing scoring-profile command can freeze operator rubrics for testing. The pilot readiness report records sign-off for a live release.
