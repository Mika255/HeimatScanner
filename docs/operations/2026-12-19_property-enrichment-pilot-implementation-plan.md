# Property enrichment pilot for 50 HeimatScanner candidates

**Status** Reviewed draft · implementation prerequisites below · **Date** 2026-12-19

**Scope** Heimatfinder extraction and HeimatScanner offline comparison for ThinkImmo and ImmoScout24

**Owner** Unassigned. The buyer owns criteria and the decision to expand.

## Abstract

Can listing details resolve enough missing buying criteria to justify regular fetching, without causing incorrect declines? Compare the same 50 candidates twice with the same criteria, first using archived email evidence and then adding verified listing facts. Show which rules changed, why they changed, and which questions still need a human.

Build a small, local, extraction-only command in Heimatfinder. Let HeimatScanner select the sample, call the command, and keep the comparison in a separate private SQLite file. The only online operation is an explicit fetch. No service deployment, shared package, new production database schema, AI calls, automatic rejections or mailbox changes are needed for this experiment.

## What the archive can tell us

Read-only inspection of the local Scanner database on 2026-12-19 found 1,127 candidates, 345 with explicit IDs and 1,050 with room counts. Portal counts overlap. A candidate with two eligible IDs gets **one** logical fetch.

| Supported IDs on candidate | Before exclusions | Outside merge suggestions and identity conflicts | Among newest 50 | Assigned requests |
|---|---:|---:|---:|---|
| ThinkImmo only | 80 | 33 | 16 | 16 ThinkImmo |
| ImmoScout24 only | 43 | 30 | 1 | 1 ImmoScout24 |
| Both | 177 | 123 | 33 | 9 ThinkImmo, 24 ImmoScout24 |
| Total eligible for these portals | 300 | 186 | 50 | 25 per portal |

“Only” refers to the two pilot portals. Other namespaces may be present. This is a sample of distinct Scanner candidates, with known duplicate risks excluded. It cannot prove that all 50 are distinct physical homes.

**Availability risk.** The newest 50 span 2026-08-18 through 2026-10-12 by last email observation. The newest was already 68 days old at review. Start with five requests per portal and count expired listings separately. If a fresher export is available, prefer it before freezing the sample. Never replace poor results after fetching.

| Latest stored evidence on those 50 | Baseline | Implication |
|---|---:|---|
| Minimum rooms | 50 pass | Test missing rooms, fractional values and declines with synthetic cases. |
| Basement | 50 unknown | Largest opportunity for structured evidence. |
| Outdoor space | 41 unknown, 9 pass | Any qualifying outdoor option can satisfy the rule. |
| Garden preference | 2 matched, 48 unmatched | An unmatched preference says nothing about absence. |
| Façade charm / nearby transit | 44 / 45 unknown | Both remain outside the pilot. |
| Overall | 32 fail, 18 needs_info, 0 pass | Measure individual rules even when the overall verdict stays unchanged. |

**Recheck the baseline.** The source is private `data/heimatscanner.sqlite3`, run 1. Group `candidate_external_ids` by candidate, count namespaces `thinkimmo` and `is24`, exclude members of `merge_suggestion_candidates` and any candidate whose observation or external ID occurs in `identity_conflicts` (expand `external_ids_json`), then order by `last_observed DESC, candidate_id ASC` and take 50. There were no saved review decisions. Join each candidate's highest `evaluation_id` to `evaluation_evidence` and group by rule and outcome. All 50 used criteria ID `f4b82014881008002589`. These counts describe the inspected snapshot. Recompute at pilot creation and report any differences.

**Sampling bias.** Under the allocation below, all five initial IS24 slots have both IDs and were last observed October 8–12. All five initial ThinkImmo slots have only one supported ID and were last observed October 3–7. Across 25 slots per portal, 24 IS24 and 9 ThinkImmo slots have both IDs. Break results down by age and ID overlap. This design measures operational yield. It cannot rank parser quality across portals.

## Repository facts and boundaries

Paths marked HF are relative to Heimatfinder at `c90551a`. Scanner references use the local checkout at `8434e87` plus the uncommitted SQLite, evaluation and flag work. **Scanner prerequisite.** Establish a separate reproducible baseline containing the local SQLite, evaluation, criteria example and flag sources and tests before building Scanner phases. A clean checkout of that Scanner commit lacks them. The updated README is also local. The plan-only PR does not supply these files. Verify schema version 3 and the expected tables, criteria and columns offline. Fail with a setup message on an older store. Do not initialize or migrate it.

| Verified source | Consequence for the design |
|---|---|
| HF `backend/app/api/candidates_from_url.py`, `backend/app/ai/extract.py` | `/from-url` can return an existing match without extracting. `extract()` takes a DB session and can invoke mirror resolution and AI. Start below those entry points. |
| HF `backend/app/extract/sources.py`, `fetch/router.py` under the same directory, `backend/app/config.py` | ThinkImmo uses HTTP. ImmoScout24 uses its mobile tier only when enabled and host-allowed. It otherwise falls back to HTTP. Check configuration before spending the sample. |
| HF `backend/app/config.py::Settings`, `get_settings()` and `backend/app/core/logging.py` | Settings read `backend/.env` by default. The cached settings loader creates photo, raw email and log directories. A stripped subprocess environment alone does not isolate a worker. |
| HF `backend/app/extract/fetch/{tier_http,tier_mobile_api,protocol}.py`, `backend/app/retry.py` | Both tiers retry exceptions up to three attempts including the first. Mobile responses can carry errors without throwing. The pilot must override these defaults locally. |
| HF `backend/app/security/network.py`, `backend/app/media/protection.py` | `guarded_request` checks public addresses but follows redirects to other public hosts. Both tiers omit streaming `max_bytes`. HTTP checks size after buffering. Mobile omits challenge detection. |
| HF `backend/app/extract/parsers/{thinkimmo,immoscout24}.py`, `backend/tests/test_fredy_parity_v2.py` | ThinkImmo emits amenity hints only for true values. IS24 maps combined Balkon/Terrasse to balcony and uses permissive truth checks. Neither behavior establishes absence. Both parsers have generic fallbacks. |
| HF `backend/app/schemas/candidate_extract.py`, `backend/app/ai/extract.py::_fields_from_hints` | Reuse existing field names where unambiguous. A URL-derived fallback ID cannot verify a returned listing. |
| HF `backend/pyproject.toml`, Scanner [README](../../README.md) and [candidate extractor](../../scripts/candidate_extractor.py) | HF requires Python 3.12+. Scanner uses Python 3.10+ and the standard library. Scanner's `url_id` already defines both supported ID formats. Separate interpreters keep installation independent. |
| Scanner `scripts/sqlite_store.py` and `scripts/flag_sync.py` | `connect()` can migrate the DB. Import replaces snapshot tables. Flag planning reads stored evaluations. Open the source in SQLite read-only mode and keep all pilot writes separate. |
| Scanner `scripts/evaluator.py` and `docs/criteria.example.json` | `evaluate_run()` replaces results for the same run and criteria. `evaluate_candidate()` computes evidence in memory. Keyword groups currently accept title and location. The private criteria require 3 rooms, outdoor space and a basement, and weight garden as a preference. |

## Operator experience and data flow

Proposed commands, run from HeimatScanner **after implementation**. Each step prints the selected cohort, counts by portal and the next available action. The example uses a sibling Heimatfinder checkout and its backend virtual environment. Allow explicit paths. The pilot fixes 25 slots per portal. The example interpreter was absent at review. Provision the Python 3.12+ environment separately with `uv sync --frozen` in the HF backend before use. After access approval set `HF_MOBILE_API_TIER_ENABLED=true` explicitly for each live command. The worker must fail closed if disabled. Scanner forwards this setting through its explicit environment allowlist.

```sh
python3 -B scripts/enrichment_pilot.py prepare --pilot homes-01
HF_MOBILE_API_TIER_ENABLED=true python3 -B scripts/enrichment_pilot.py fetch --pilot homes-01 --stage first-10 --live \
  --hf-backend ../Heimatfinder/backend --hf-python ../Heimatfinder/backend/.venv/bin/python
python3 -B scripts/enrichment_pilot.py report --pilot homes-01
# Continue only after checking the first ten results.
HF_MOBILE_API_TIER_ENABLED=true python3 -B scripts/enrichment_pilot.py fetch --pilot homes-01 --stage remaining --live \
  --hf-backend ../Heimatfinder/backend --hf-python ../Heimatfinder/backend/.venv/bin/python
python3 -B scripts/enrichment_pilot.py report --pilot homes-01
```

- **Prepare** freezes the cohort and baseline offline. Show age range, exclusions, unknowns, portal quotas and criteria fingerprint. Fail clearly if the name exists or quotas cannot be met.
- **Fetch** without `--live` previews pending slots without network access. Send only the contract version and chosen external ID on stdin. Never forward mail, tracking links, criteria, buyer decisions or database credentials.
- **Report** works offline at every stage. Write a private Markdown summary and machine-readable comparison under `data/pilots/homes-01/`. Include counts, source links, field evidence, before/after rule outcomes, scores and review reasons. Escape untrusted text. Separate fetch failures from missing facts. Example rows follow.

| Email baseline | Listing evidence | Pilot explanation |
|---|---|---|
| Rooms unknown | 2.5 Zimmer, minimum 3 | Room rule fails. Review the proposed decline. |
| 3 rooms | 2.5 Zimmer | Conflicting room counts. Verify before deciding. |
| Outdoor unknown | Balkon/Terrasse = Ja | Outdoor rule passes. Exact type and garden remain unknown. |
| Outdoor unknown | Garden absent, balcony unknown | Outdoor rule remains unknown. No garden preference points. |
| Basement unknown | Keller = Nein | Basement rule fails when required. Show the original label and value. |
| No usable listing | Expired or wrong ID | Retain email result. Show the retrieval or identity problem. |

## Phase 1 — Heimatfinder extraction boundary

**Goal.** Return normalized, attributable facts for one supported listing without entering the candidate, media or AI workflow.

**Definition of Ready.** Agree on the two namespaces, version 1 contract below and sanitized fixtures for success, partial data and failure. Start from the existing ThinkImmo Next.js and IS24 sections tests. No live portal access is needed.

**Implementation scope**

1. Add `backend/app/extract/listing_facts.py` with a small async entry point and a pure payload-to-facts function. Add `backend/scripts/extract_listing_facts.py` as a thin adapter runnable with `python -m scripts.extract_listing_facts` from the backend directory. Accept one JSON object on stdin, emit one JSON object on stdout, and keep sanitized diagnostics on stderr. A local subprocess is enough for 50 calls. Do not copy HF modules into Scanner or expose a new HTTP route.
2. Validate namespace and ID before URL construction. Accept only `thinkimmo:[a-f0-9]{32}` and `is24:[0-9]{6,12}` as full matches. Build `https://thinkimmo.com/details/{id}` or `https://www.immobilienscout24.de/expose/{id}`. Keep this public URL as the exact contract `url`. Map Scanner `is24` to the HF bucket `immoscout24`. HF `detect_source` strips www internally. The mobile transport URL is distinct.
3. Reuse `fetch_listing(..., interactive=False)`. Add pilot-only limits through the router and both tiers. Preserve public-address checks, limit the initial request to the exact HTTPS endpoint and ID (IS24 uses `api.mobile.immobilienscout24.de/expose/{id}`), and pass `max_redirects=0` and `max_bytes=2_000_000` to `guarded_get`. Set `retry_async` to one attempt for this path. Reject redirects before sending another request. Classify redirect, unsafe destination or size-limit violations as `policy_error`. Preserve existing defaults for all other callers. Require the enabled and host-allowed mobile tactic before any IS24 fetch. Never fall back to HTML.
4. Check status and content before parsing on both paths. Map 429 to `rate_limited`, 401/403 or detected challenges to `blocked`, 404/410 to `unavailable`, 5xx to `transport_error` and timeouts to `timeout`. Treat unexpected HTML on the mobile JSON path as blocked even on 200. Only parse 200 with the expected format. Reject other unexpected responses as `parse_error`.
5. Factor out only the structured object or attribute reader needed to retain source ID, label and original value. Keep existing `parse(html, url)` outputs compatible. For ThinkImmo require `singleObject.id`. For IS24 require `header.id` and section attributes or a verified listing ID in the supported flat shape. Reject missing or contradictory listing IDs and wrong IDs. Never accept generic HTML hints, a request URL or a hash as proof.
6. Read all raw label occurrences, including false and null. Avoid IS24's first-value deduplication and truthy fallback. Its `_to_float` and `generic.german_to_float` strip decimal points from strings. For rooms accept finite positive JSON numbers or full decimal strings with one optional dot or comma separator. Test 2.5, "2.5" and "2,5" all yield 2.5. Reject booleans, ranges, negatives and nonfinite values. Use allowlisted amenity labels and values. Treat aggregator false as unconfirmed until validated. Preserve combined Balkon/Terrasse separately. Suppress conflicting fields with a warning, including contradictions between combined and individual attributes. Never infer private use from shared use or place names.
7. Provide offline `--check` returning protocol version, supported portals, effective tactics and worker fingerprint. In `backend/app/config.py` select isolated worker settings before the first cached lookup. Use `Settings(_env_file=None)`, a minimal environment, explicit mobile opt-in and no default directory creation. Preserve normal app initialization. Suppress ordinary worker logs before imports and allow only bounded diagnostic codes. HF logging and retries can otherwise persist exception text or URLs. Test with sentinel dotenv values and sensitive response data. No DB, server, media, AI, browser or mirror calls.

**Contract v1.** Illustrative synthetic request and abbreviated response. Keep identical golden JSON examples in both repositories and verify them against each other at handover.

```json
{"version":1,"external_id":"is24:123456789"}
```

```json
{
  "version": 1,
  "external_id": "is24:123456789",
  "returned_id": "is24:123456789",
  "url": "https://www.immobilienscout24.de/expose/123456789",
  "status": "ok",
  "tactic": "mobile_api",
  "http_status": 200,
  "elapsed_ms": 840,
  "facts": {
    "rooms": {"value": 2.5, "source": "Zimmer", "raw": "2,5"},
    "has_keller": {"value": false, "source": "Keller", "raw": "Nein"},
    "balcony_or_terrace": {"value": true, "source": "Balkon/Terrasse", "raw": "Ja"}
  },
  "observations": [],
  "warnings": []
}
```

Allowed decision fields are `rooms`, `has_garden`, `has_balcony`, `has_terrace`, `balcony_or_terrace`, `has_loggia` and `has_keller`. Only non-null validated values enter `facts`. A confirmed false counts as usable. Missing means unknown. Keep ambiguous, null, shared-use and conflicting evidence in a separate `observations` array of field, source, short raw value and reason code. Allow only known fields, short scalar attribute values and warning codes. Omit descriptions, page bodies, arbitrary text, contact data and images. Bound each evidence string to 128 characters, each array to 32 entries and the response to 64 KiB. Fail closed on overflow.

| Status | Identity and payload |
|---|---|
| `ok` | Exact matching returned ID, expected tactic, HTTP 200 and at least one usable fact. |
| `no_facts` | Same identity checks, empty facts, permitted observations. |
| `missing_id`, `id_mismatch` | Null if missing, actual conflicting ID if known. No listing evidence. Treat contradictory IDs as mismatch. |
| `unavailable`, `blocked`, `rate_limited`, `timeout`, `transport_error`, `parse_error`, `policy_error`, `config_error` | Null returned ID, empty facts and observations. Tactic and HTTP status null only where unavailable. |

Always echo the requested ID, public URL and version. Return listing outcomes with exit zero. Reserve nonzero exit for invalid input or worker failure. Scanner treats crashes, incompatible versions and malformed responses as worker errors.

**Definition of Done.** Mock both portals and legacy shapes. Cover ambiguous and duplicate labels, ID checks, negative and unknown results, `--check`, malformed input, redaction and all error shapes. Prove redirects cause no second request, oversized streams abort, normal tier defaults stay intact and 200 challenges, 401/403 and 429 stop parsing. Assert no default HF output or other side effects. Keep previous parser fixtures green. Test both sides against the same sanitized success and failure examples.

## Phase 2 — HeimatScanner cohort and private storage

**Goal.** Build a reproducible manifest and baseline that survive reimports and cannot affect normal evaluations.

**Definition of Ready.** The Scanner prerequisite above is met, including the evaluator and tests. Contract fixtures are agreed. This phase can proceed with a fake worker.

**Implementation scope**

1. Add `scripts/enrichment_pilot.py` for CLI and orchestration. Read `data/heimatscanner.sqlite3` through a read-only URI with `mode=ro` and a consistent read transaction. Use `load_criteria`, `criteria_digest` and the observation order from `evaluate_run`. Call `evaluate_candidate` directly. Never call the migrating store connection, `evaluate_run`, or flag functions on the source.
2. Use the latest import, explicit identity, valid unique IDs and dated observations. Check ownership across the full snapshot before filtering. Require one candidate per external ID and at most one ID per supported namespace. Check the entire candidate ID set against `identity_conflicts.external_ids_json` as well as directly linked observations. The extractor quarantines contradictory bridges and can keep separate single-ID candidates from the same component. Test that case explicitly. Exclude ambiguous IDs, identity conflicts, merge suggestions and rejected or archived candidates. Record each exclusion count. Select the newest 50 that permit a 25/25 split. Scan by descending date then ascending candidate ID, skipping single-portal candidates once their quota is full. Assign single-portal slots first, then allocate dual-ID rows in date order to the larger remaining quota, breaking ties in favor of ThinkImmo. Freeze the five newest assigned slots per portal as stage one and the other 40 as stage two. Never refill a stage from pending slots. Stop on shortage. Never fetch the second URL for a failed slot.
3. Create `data/pilots/<name>/pilot.sqlite3` with directory mode 0700 and file mode 0600 throughout. Restrict names to ASCII letters, digits, hyphens and underscores. Reject traversal and symlinks in pilot paths. Use a single database per pilot. The directory is already ignored by Git. Keep the following logical records in that file.

| Record | Keys and contents |
|---|---|
| Pilot | Schema and contract versions, creation time, import ID and source checksum, validated criteria and digest, Scanner source hashes, worker fingerprint bound at first successful preflight, rule mapping, selection parameters, thresholds and persisted halt reason |
| Slots | Unique ordinal, candidate ID and chosen external ID, observed date, relevant candidate and observation inputs, baseline evidence, verdict and score |
| Attempts | Slot, start/end UTC, status, response and warnings, elapsed time, HTTP status and tactic. Unique logical attempt per slot for this pilot. |
| Comparisons | Slot, enriched result, field sources, changed rules, conflict reasons and reviewer disposition. Preserve reviewer notes across regenerated reports. |

4. Persist the frozen inputs needed for replay. Do not copy message bodies, addresses of correspondents or whole export files. At preparation capture the eligibility inputs and Scanner hashes. Bind the HF fingerprint at the first successful offline worker check before any request. Include relevant uncommitted source contents in fingerprints. Before every live stage or resume check that the source run, selected IDs, observations, eligibility decisions, criteria and code fingerprints still match. If they changed, stop and prepare a new pilot. Reports use only frozen inputs and recorded responses. Compute missing comparisons only with the matching evaluator digest. Otherwise render saved comparisons and mark incomplete rows.

**Definition of Done.** Synthetic databases exercise overlaps, ties, conflicting and duplicate IDs, exclusions, insufficient pools and changed imports. Repeated preparation from identical inputs yields identical slots and baseline results. Read-only access works with a non-writable source. Tests prove source tables and decision history are unchanged.

## Phase 3 — HeimatScanner fetch and recovery

**Goal.** Make online work explicit, bounded and resumable without re-fetching completed listings.

**Definition of Ready.** Frozen sample, contract fixtures and a local worker invocation are available. Test with a subprocess stub.

**Implementation scope**

- Use standard-library subprocess calls with an argument list, explicit backend working directory, minimal environment and a proposed 60-second timeout per invocation. Make paths absolute before changing directory without dereferencing the virtual environment interpreter symlink. Bound captured output and discard raw diagnostics. Verify contract version, portal configuration and worker fingerprint offline. Do not expose Scanner credentials to the worker or load a production configuration.
- Hold an exclusive per-pilot process lock for the entire live command, including recovery and preflight. Use an OS-released lock on macOS. Reject a concurrent writer before it can reclaim a running attempt. Alternate portals within each fixed stage, one slot at a time and at least two seconds between starts, including resumes. No retries or alternate portals.
- Allow `first-10` to visit only its original ten slots. Allow `remaining` only in a separate invocation, after ten completed outcomes and a passing first-stage threshold as defined below. Recompute the gate from stored outcomes before any new stage-two request. An incomplete, interrupted or failed first stage cannot unlock the remaining slots. Persist a halt on rate limit, block, policy or configuration error, wrong ID, or worker/protocol failure. Stop immediately in either stage. Reinvocation cannot clear a halt. Investigate before starting a new manifest.
- Commit a started record before invoking the worker and finalize it in a second short transaction. Never hold a SQLite transaction over network I/O. Validate echoed ID, returned ID, canonical URL, status, typed facts and bounded evidence before accepting anything. Reject non-finite numbers, unknown versions and inconsistent records. Commit the outcome and any halt in one transaction. If a started attempt remains after acquiring the lock, persist an uncertain outcome and halt the whole pilot for investigation. A worker might still be running or a block might have gone unrecorded. Apply this in both stages. Never repeat a possibly sent request automatically.
- Treat finished attempts as the cache for this manifest. Count unavailable, failed, interrupted and unattempted slots in the report. Count logical invocations and report the upper bound of one listing request per attempted slot. Do not claim precise transport counts without instrumentation.

**Definition of Done.** Stub tests prove zero requests on concurrent launch, direct stage two, incomplete or failed gates and restart after a halt. Cover preview, staged limits, duplicate invocation, a crash during stage-two finalization, orphan workers, timeout, malformed output, redirection to the wrong listing and an early stop. A completed rerun makes zero worker fetch calls. Neither preview nor reporting requires a network connection.

## Phase 4 — Evidence-aware evaluation and review

**Goal.** Explain rule changes without silently changing the buyer's criteria or normal Scanner behavior.

**Definition of Ready.** Baseline evaluation and fact fixtures exist for both portals. Record garden policy or explicitly retain the review-only default. Expected outcomes are agreed for the worked examples above.

**Implementation scope**

1. Extend `scripts/evaluator.py::evaluate_candidate` with an optional, keyword-only fact input or extract a shared pure rule function. Keep the existing path identical when facts are absent. Adapt `_evidence` and `_check_numeric` to accept a listing reference in pilot mode. Never invent an email observation. Link the slot, fact key, raw value, URL and retrieval time to every changed rule.
2. Bind only supported rules by their validated semantics. Freeze the mapping and criteria digest. The local `pref:group:balcony_or_terrace` accepts either option. The example `pref:group:balcony` also includes Terrasse and Balkon. Use a synthetic balcony-only group to test rejection. Match a combined signal only when both qualify. Leave unrecognized or customized groups unchanged and list them as unmapped. Respect configured missing outcomes. Never manufacture a failure from absent listing data.
3. For `min_rooms` and `max_rooms` fill missing evidence or corroborate agreement. On disagreement mark the affected room checks unknown and show both sources. For `hard:feature:basement`, an explicit yes or no resolves an unknown. For `hard:feature:outdoor_space`, one verified qualifying option suffices. Fail only if every allowed option is explicitly excluded. Test conflicting evidence in both directions. An email positive and listing negative for the same amenity, or the reverse, makes that disputed option unknown and triggers review. Preserve any independently confirmed alternatives. In particular, “ohne Balkon” cannot veto a verified terrace. Flag the changed baseline because `evaluate_candidate` checks negative keywords first. With no usable new evidence, retain the exact baseline.
4. For `pref:group:garden` and other mapped preferences, withhold disputed points pending review and distinguish conflict from absence. Until garden policy is confirmed, keep shared or unspecified use review-only for both garden and outdoor credit. Never treat it as private. Record a verified absence separately. It cannot itself cause a decline under current criteria. Update preference evidence and `pref_weights` together before scoring. Count each group once. Reuse existing verdict precedence and leave unrelated weights and rules untouched.
5. Produce review items for changed rules and verdicts, negative and contradictory facts, identity problems and corroborations. Key each by pilot fingerprint, slot, kind, fact or rule key and evidence digest. Include an identity item even with no rule. Support multiple negatives per slot. Export an editable CSV with opaque keys and disposition only. Show escaped evidence separately in Markdown. Keep link destinations limited to validated canonical URLs. Use an explicit offline `report --pilot homes-01 --import-reviews reviews.csv` step under the same writer lock. Allow confirmed, incorrect or unverified. Validate the entire batch against the stored queue, reject duplicate, stale, altered or foreign keys and preserve prior completed reviews. Regenerating a report must never silently import or overwrite reviews.

**Definition of Done.** Synthetic tests cover 2.5 vs 3 rooms, missing and contradictory room values, garden false vs omitted, shared garden, Hirschgarten, negation, combined balcony/terrace, basement yes/no, unrelated failures, score double counting and failed fetches. Exercise stale reviews, conflicting feedback, multiple items per slot and safe output. A 50-slot fixture produces reconciled counts and a repeatable offline report. Existing evaluation and flag tests retain their behavior.

## Verification during implementation

- **Heimatfinder** — add focused tests in `backend/tests/test_listing_facts.py` alongside existing parser coverage. Mark focused tests `no_db`. HF `backend/tests/conftest.py` imports the app and DB before test code. Verify isolated startup separately in a fresh subprocess with DNS and HTTP mocked. Follow HF `AGENTS.md`. With user approval use `make test-backend` or `make test` with the guarded test databases. No direct backend pytest against normal databases, remote override or NAS pilot.
- **HeimatScanner** — add `scripts/test_enrichment_pilot.py` and extend `scripts/test_evaluator.py`. Use temporary SQLite files and synthetic data. Run `python3 -B -m unittest discover -s scripts -v` from Scanner. Compare source snapshots including prices, proposals, criteria, evaluations and decisions before and after the test.
- **Integration** — run the real local worker on sanitized fixture payloads with transport mocked by a test-only harness, never a production bypass. Check both contract examples and replay the comparison with network disabled. No live requests are part of automated tests.

## Live acceptance and owner decisions

These are proposed pilot thresholds, separate from the implementation checks. Confirm the sample, portal access and thresholds before live execution.

| Decision | Proposed rule | If unmet |
|---|---|---|
| Which archive? | Use the freshest authorized local import. Freeze one cohort before fetching. | Label the current archive as historical if used. |
| Continue after ten? | At least 3 of 5 per portal have a verified ID and at least one non-null decision field. No access blocks, wrong IDs or protocol errors. | Pause. Separate expiry from parser/configuration issues. Use a new manifest for a newer import. |
| Is fetching useful? | At least 30 of 50 usable responses, including 10 per portal, and at least 15 distinct candidates with a previously unknown room, outdoor or basement rule resolved correctly. | Report yield by portal and listing age. Avoid general rollout. |
| Is the result trustworthy? | Zero wrong-property facts applied, zero incorrect or unverifiable new hard failures, all changed rules traceable, zero source or mailbox writes. | Hold rollout and add regression fixtures for each error. |
| Should garden be mandatory? | Keep the current preference. Decide whether shared or unspecified garden use can earn points or satisfy outdoor space. Count those separately from confirmed absence and unknown. | A mandatory or private-garden requirement needs an explicit buyer decision and a separate criteria comparison. |

Count a response as usable only when its ID matches and at least one decision field has a non-null validated value. Count an unknown as resolved only when it becomes a reviewer-confirmed pass or fail. Count each candidate once toward the 15. Mark acceptance pending while required reviews are incomplete. An incomplete pilot can never meet the rollout threshold. Report outcomes against all 50 frozen slots and separately against attempted and verified listings, split by portal. Include failures by reason, elapsed time, field coverage, resolved and newly unknown rules, preference changes, verdict transitions, reviewed errors and unresolved cases. Track AI calls and costs as zero by design. If no real new declines occur, mark live decline accuracy untested. The historical cohort cannot establish accuracy for all future listings.

## Documentation and handover

During implementation, add the command sequence, environment setup, data retention and network behavior to Scanner's README. Document the worker contract and supported fields in Heimatfinder. Record revisions, criteria hash, aggregate results, exceptions, owner decisions and a recommendation to stop, revise or expand. Keep per-listing evidence in the ignored pilot directory. To stop, disable further fetches and retain or remove only that pilot directory according to the buyer's preference. No source database rollback is necessary.

Defer Immowelt recovery, AI interpretation, additional portals, persistent production enrichment, automatic flagging, scheduled refreshes and cross-portal merging until the pilot has been reviewed.

## Review of record · 2026-12-19

An independent GPT-6.3 Astra agent at high reasoning effort reviewed the plan and rechecked the revised design. The buyer selected this reviewer directly in place of CodeRabbit. The review covered documentation and read-only repository and archive checks. No application tests, live listing requests or mailbox operations were performed.

- HeimatScanner head and PR base `8434e877b1d1172071ca05aa108af0a64e6edb37`. Heimatfinder head `c90551ac3451826c4da5fb58d75be78172002334`.
- The original plan was untracked. Its SHA-256 was `d39131e5bb68a41805c606e22680c78df1c25700557fb94604606e7218dfeff0`. The follow-up review covered revision `1b9e6fab9cb7a64e1db0dcacab3ad90124b61b214780b061d4ecdd2ca3501acf` by file SHA-256.
- The local Scanner prerequisites can be compared from the repository root with `shasum -a 256 README.md docs/criteria.example.json scripts/{evaluator,flag_sync,sqlite_store,test_evaluator,test_flag_sync,test_sqlite_store}.py | shasum -a 256`. The reviewed digest was `5814653afa2cbbf8c1924c4d7f2548170e68ddd6e5fda1c738c15560b59003b2`.

| Priority and finding | Disposition in this plan |
|---|---|
| High · Scanner dependencies absent on main | Recorded prerequisite for phases 2–4. Local-only references are plain paths. The implementation baseline remains outstanding. |
| High · IDs from quarantined bridges could survive selection | Phase 2 checks every owner and every conflicting ID. The stricter read-only count still yields 186 eligible candidates and the same 50. |
| High · Redirects, unlimited buffering, retries and mobile challenge handling | Phase 1 bounds the actual request, classifies errors and tests that a second request never leaves the worker. |
| High · Decimal strings, duplicate labels, false and unknown values | Phase 1 reads all raw occurrences, constrains numeric conversion and retains inconclusive evidence separately. |
| High · Stage bypass, concurrent fetches and lost stops | Phase 3 freezes slots and enforces a durable gate. The second pass added atomic stop recording and a halt on orphaned attempts in either stage. |
| High · Conflicting evidence could change a verdict or award duplicate points | Phase 4 defines alternative, conflict and scoring rules. The second pass verified both current balcony groups accept terraces and moved the narrower case to a fixture. |
| Medium · Review rows could collide or inflate success | Phase 4 binds reviews to evidence and counts only confirmed resolutions. The acceptance section separates coverage from improvement. |
| Medium · Worker startup, private output, replay and test isolation | Defined virtual environment setup, isolated configuration and logging, output limits, file permissions, source fingerprints and a separate mocked subprocess check. |
| Medium · Historical sample and portal mix bias | Retained the fixed 25/25 design for operational yield. Report age and overlap. Portal comparisons and untested decline accuracy remain inconclusive. |
| Owner decisions | Confirm the archive, thresholds, portal access and garden semantics before live execution. No automatic decision or rollout follows from this review. |

All technical findings were accepted. The follow-up corrections are reflected in phases 3 and 4. Their regression tests are implementation requirements.
