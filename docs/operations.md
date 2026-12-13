# Pilot worker operations

Run the web server, worker and scheduler against the same migrated PostgreSQL database. They must share the same application configuration. Workers resume durable discovery runs from their last committed cursor. Run `python manage.py work_discovery` for a continuously polling worker.

## Scheduled work

The [systemd timer](../ops/pilot-maintenance.timer) invokes the [maintenance service](../ops/pilot-maintenance.service) every five minutes. Adjust the account and directory to your deployment, install both files under `/etc/systemd/system/`, and run `systemctl daemon-reload` followed by `systemctl enable --now pilot-maintenance.timer`. Check the next tick with `systemctl list-timers pilot-maintenance.timer`. This configuration assumes a separate continuous discovery worker.

Configure the deployment scheduler to invoke this command every five minutes, including across IST midnight. A dedicated continuous worker can run alongside it. Omit `--work` if the dedicated worker supplies all discovery capacity.

```sh
python manage.py pilot_maintenance --work
```

Each maintenance run removes expired evidence through the existing expiry service, marks each elapsed follow-up window once, and emits one JSON reconciliation. The `--work` switch also drains currently runnable discovery and assessment steps before printing the report. A later scheduler tick picks up a deferred or abandoned step when its persisted reset time or lease deadline arrives. A July 1 IST delivery accepts send dates through July 14. Its first eligible closure tick is at or after midnight on July 15. An outage delays the recorded maintenance timestamp. E5 continues to use the original IST delivery and send dates.

## Provider budgets and recovery

The discovery worker screens creators in batches of ten. It prioritizes distinct videos returned by problem and rival searches, then total distinct videos, then candidate ID. This order controls collection effort only. The dashboard shows the number screened, the full pool and the number that cleared automated qualification. **Collect next batch** queues up to ten more before publication. Unscreened creators stay in the pool. The pilot lead should check the remaining supply before publishing a short list.

Each provider dispatch renews the running lease for three minutes. Ctrl+C requeues the interrupted step. After a process crash, restart `python manage.py work_discovery` and let the expired lease be reclaimed. The dashboard shows **Waiting for worker to resume** when a running lease expires. Keep the worker running to handle retries, additional batches and new searches.

Processing reuses permitted inventory for the same cutoff and brief revision, valid segment lookups and validated model results. Channels below the reach floor go to manual review before model calls. When speech sources are disabled, the worker checks descriptions in groups and routes insufficient sponsorship coverage for manual review before spending on fit and comments. A missing SponsorBlock marker gives no negative sponsorship credit.

Set `PILOT_READ_BUDGETS` in the worker environment to a JSON object. Each configured nonnegative integer caps outbound requests for that provider across durable runs for one brief. An empty object leaves the providers uncapped. Measure the first approved sample before setting pilot limits. The following values illustrate the configuration syntax.

```dotenv
PILOT_READ_BUDGETS={"youtube":250,"sponsorblock":100,"transcript":50,"audio":10,"gemini":100}
```

One database reservation precedes each network call, including failed attempts. A worker interrupted between reserving and receiving a response consumes that reservation. Cache hits consume no network reservation. Quota errors defer work to the stored reset time. A spent budget puts the run in a retryable failed state with `budget_exhausted`. A lead can review usage, raise the corresponding cap and reload the worker configuration. The owner can then retry the existing run.

## Reading the observations

A staff pilot lead can open **Worker and source metrics** from **Pilot report** or read `GET /api/pilot/operations/`. The maintenance command returns the same metrics plus the number of newly closed windows.

| Field | Meaning |
| --- | --- |
| `queue_age_seconds` | Time from enqueue until first claim, or elapsed time if still unclaimed. Prior runs start collecting this metric at migration. |
| `deferrals` | Persisted worker deferrals, including quota waits and transient backoff. |
| `reads` | Outbound attempts reserved per provider and run. |
| `manual_reads` | Usage from the manual discovery command, charged to the same brief budget as worker requests. |
| `records` | Returned items in list responses, one for a returned document. |
| `cache_hits` | Reused comment pages or validated Gemini judgments. |
| `tokens`, `metered_responses` | Sum of provider-reported Gemini total token counts and number of responses providing counts. Missing token usage displays as null. |
| `coverage` | Counts of distinct stored observations by brief, source, language and outcome. |
| `briefs` | E5 publication diagnostics, including assessed language coverage, route losses, review time and actual slots when available. |
| `overall` | E5 delivered/enrolled and passed/delivered denominators. |

Use provider attempt and token counts to reconcile cost with the billed project's usage report at the pilot tariff. Recorded-provider tests verify instrumentation with fixture responses. A live pilot measurement needs actual approved provider responses in the pilot database. Store a dated operations snapshot alongside the corresponding billing period and provider project in the pilot's restricted records.

## PostgreSQL restore rehearsal

The Checks workflow creates two disposable databases on the runner's PostgreSQL 17 service. It seeds a corrected assessment, repeats publication, records three July 14 sends, closes follow-up on July 15 IST, dumps the first database and restores to the second in a transaction. It reruns reconciliation and compares the complete report, delivery, recognition, ranks, corrections and sends. Open the run's **synthetic-postgres-restore** artifact for the original snapshot, comparison result and backup checksum. The dump stays on the disposable runner.

## December 7, 2026 provider check

One live YouTube search returned two videos. A batched metadata read confirmed both as public and Creative Commons licensed. The one SponsorBlock lookup returned HTTP 404. Spoken evidence coverage in this check was 0/1. The optional caption and audio providers were unconfigured. A live Gemini 3.6 Flash fit judgment on a synthetic skincare title passed citation validation. The successful call used 208 input tokens, 48 answer tokens and 284 thinking tokens, totaling 540. These are units for that request. Earlier connectivity and parser checks incurred separate requests. Account billing determines the actual charge. This sample measures connectivity and usage only.
