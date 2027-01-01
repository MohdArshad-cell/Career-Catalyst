# Career Catalyst AI gateway

The FastAPI process owns one Gemini Developer API transport. No additional deployment, database, background model probe or billing integration is required.

## Audit of main at 56fadd0

The old Tailor generator combined evidence handling with a Gemini client, Redis reservations, parsing and diagnostics. Four other operations imported it. Application answers could retry the same model. The separate `llm_client.py` path defaulted to five attempts, could proceed without Redis and put raw key strings into temporary Redis lock names. The browser visualizer advertised model IDs independently. The old model listing script used an obsolete SDK. No separate HTTP, browser, worker or streaming generation path was found. The local CLI now prints configuration only.

| Operation | Gateway policy | Data and result |
|---|---|---|
| Resume Tailor | resume_tailor | Redacted source IDs, JD and evidence. Proposal with partial recovery |
| ATS evaluation | ats_scanner | Numbered job lines only. Requirements |
| Standard cover letter | cover_letter | Redacted facts, entry IDs and job. LetterDraft |
| Letter workspace draft | letter_editor | Selected examples and approved framing. Composition |
| Application questions | application_question | Visible preview, job, question and supplied previous exchange. Draft |
| Interview prep | interview | JD, optional resume and round. InterviewResponse |
| LinkedIn optimizer | linkedin | Profile, role and tone. LinkedInResponse |
| Cold outreach | outreach | Resume, posting and tone. OutreachResponse |
| Career roadmap | roadmap | Resume, goal and timeframe. RoadmapResponse |
| Project Visualizer | project_visualizer | Project description. ProjectVisualizerResponse |
| Free bullet rewrite | bullet_rewriter | Bullet and optional role. BulletRewrite |
| Free resignation letter | resignation | Employee, employer, date, tone and optional reason. ResignationLetter |

FastAPI still authenticates private operations. Free tools keep their existing IP limits and pass an anonymous owner scope. The gateway hashes owner identifiers before use in Redis. ATS X-Ray, resume selection, Vault, manual letter editing, local-only requests, ordinary rendering, template changes and existing downloads stay local. Local-only application questions remain disabled. The frontend model picker reads configured IDs from the visualizer route. An older client hint can only prefer a configured, eligible model.

## Execution

1. Authenticate, check consent and any business cache, acquire the existing report or job lock and prepare the minimum payload. Tailor keeps its existing hold and dispatch callback.
2. `app/services/ai_gateway/gateway.py` resolves the service policy and request ID. It takes a short owner/input flight lock for calls without a durable dispatch guard. Redis receives a digest, never an extra copy of the payload.
3. `registry.py` filters by service, capability, request size and output budget. The eligible primary always comes first. Client hints, service preferences and numerical priority order the backups. No model comparison calls run.
4. `quota.py` checks health, access, cooldowns and capacity in one admission script. An atomic cursor chooses a permitted credential. Each admitted attempt reserves estimated UTF-8 input, schema and instruction bytes plus overhead, and the maximum output. A conservative estimate can reject a large input early.
5. `gemini.py` sends one non-streaming request through the pinned Google SDK. A request hook checks the destination, counts real sends and rejects a second send. SDK retries, automatic function calling and redirects are disabled. Per-key clients and the worker pool are bounded. A hard wall timeout stops waiting and prevents a competing backup while the synchronous call may still be running.
6. Reconcile available token counts, including thinking. The gateway validates the original Pydantic schema or invokes the caller's partial parser. `AIResult.data` holds the value. `GatewayError.result` carries sanitized metadata on failure. No payload is included in telemetry.
7. The service applies factual checks, scoring and export verification. Only the existing ledger or report transaction can charge. Tailor's second provider attempt stays inside the first dispatch. Existing prices, verified partial previews, encrypted reports, PDF/DOCX replays and job checkpoints are preserved. A healthy-model change leaves the legacy cache discriminator intact. Change prompt or business policy versions only for incompatible outputs.

## Models and free access

The registry covers these stable text models. Google documents structured output and standard free-tier text generation on the linked model pages. Project and regional availability vary.

| Model | Default thinking on this route | Access requirement |
|---|---|---|
| [gemini-3.5-flash-lite](https://ai.google.dev/gemini-api/docs/models/gemini-3.5-flash-lite) | Provider default, minimal | Backup |
| [gemini-helium](https://ai.google.dev/gemini-api/docs/models/gemini-helium) | Minimal | Explicit mapped projects |
| [gemini-3.1-flash-lite](https://ai.google.dev/gemini-api/docs/models/gemini-3.1-flash-lite) | Provider default, minimal | Primary until May 1, 2027 UTC |
| [gemini-3.8-flash](https://ai.google.dev/gemini-api/docs/models/gemini-3.8-flash) | Low | Explicit mapped projects |
| [gemini-3.6-flash](https://ai.google.dev/gemini-api/docs/models/gemini-3.6-flash) | Minimal | Explicit mapped projects |
| [gemini-4-hydrogen](https://ai.google.dev/gemini-api/docs/models/gemini-4-hydrogen) | Low | Explicit mapped projects |

The [lifecycle schedule](https://ai.google.dev/gemini-api/docs/deprecations) lists May 7, 2027 for 3.1 Flash-Lite. Verify and configure a replacement before May 1. The worker excludes 3.1 at request time from that day even without a restart. The configured 3.5 Flash-Lite backup then handles requests directly. Google [shut down the 3.1 Flash-Lite Preview endpoint](https://ai.google.dev/gemini-api/docs/changelog#05-25-2026) on May 25, 2026. Use the stable model ID.

The [Google Gen AI SDK](https://ai.google.dev/gemini-api/docs/libraries) is pinned at 3.12.0. Mock HTTP tests exercise all six SDK paths with the existing unary [generateContent](https://ai.google.dev/api/generate-content) method and [structured output](https://ai.google.dev/gemini-api/docs/structured-output). Check the actual project's [models.get](https://ai.google.dev/api/models) supported generation methods and free quota before authorizing a route. Perform a separately authorized synthetic structured request before rollout. Local SDK serialization cannot establish service access. Live, streaming and media generation are excluded.

The registry limits input to 1,048,576 tokens and output to 65,536. Helium and Hydrogen share the total window across input and output. Service and quota caps still apply. [Thinking levels](https://ai.google.dev/gemini-api/docs/thinking) can be set with lowercase `thinking_level`. Minimal is excluded for 3.8 and Hydrogen. Only the two Lite routes allow a temperature override. Leave sampling controls unset. Unknown IDs, invalid model options and unmapped project filters exclude the affected route. An explicit service allowlist never expands on a typo. Invalid global settings or zero valid models disable remote generation.

In Google AI Studio, confirm the actual project of every key, that billing is disabled, Gemini Developer API access is permitted, free-tier data processing is authorized, and current [rate limits](https://ai.google.dev/gemini-api/docs/rate-limits) cover each enabled model. Public pricing does not prove project entitlement. The gateway cannot verify billing status from a key. Use only confirmed free projects. Paid-mode configuration fails closed.

## Render configuration

Set both model variables below to switch the order of the two Lite routes. Keep the shared quota when the real key-to-project order cannot be confirmed. Adding a model to the registry does not activate it. For an authorized expansion, merge a per-model entry into AI_MODEL_CONFIG such as `{"gemini-helium":{"projects":["<verified-project-id>"],"allowed_services":["resume_tailor"],"thinking_level":"minimal"}}` after mapping AI_PROJECT_IDS. Append that exact model ID to AI_FALLBACK_MODELS. Replace placeholders privately and preserve other policies and caps. At most two provider sends are permitted regardless of candidate count. A skipped route consumes no provider attempt.


Keep existing `REDIS_HOST`, `REDIS_PORT`, Supabase, auth, credit and consent settings. Keep `TAILOR_ATOMIC_CREDITS_ENABLED`, `TAILOR_REMOTE_ALLOWED`, review switches and editor mode as already authorized. No migration is needed. The backend validates settings once at startup and requires a restart for changes.

### Production activation

Merge these non-secret variables on the existing Render backend after confirming both models on every authorized free project. Keep the existing credentials, Redis connection, service feature flags and quota limits. A missing or empty backup list intentionally authorizes no additional model. Enabling the fallback switch alone leaves the gateway with a single route.

```dotenv
AI_GATEWAY_ENABLED=true
AI_PRIMARY_MODEL=gemini-3.1-flash-lite
AI_FALLBACK_MODELS=gemini-3.5-flash-lite
AI_FALLBACK_ENABLED=true
AI_MAX_ATTEMPTS=2
AI_REQUEST_TIMEOUT_SECONDS=12
AI_OVERALL_TIMEOUT_SECONDS=20
AI_ALLOW_PAID_MODELS=false
AI_HEALTH_TRACKING_ENABLED=true
AI_FAILURE_THRESHOLD=2
AI_INITIAL_COOLDOWN_SECONDS=60
AI_MAX_COOLDOWN_SECONDS=300
AI_TELEMETRY_ENABLED=true
```

For a Git-connected rollout, save the settings without deploying and push the approved commit once. Check the new worker's startup log and `GET /api/ai/project-visualizer/models`. The endpoint reports locally configured candidates and never probes Google. To disable secondary dispatch set `AI_FALLBACK_ENABLED=false` and deploy the configuration. Global and per-service attempt limits can tighten the two-attempt maximum.

### Credential mapping

Compare Render's existing key order privately with [AI Studio API Keys](https://aistudio.google.com/apikey). Use each key's actual project ID in order, including repeated projects. For example, the first two keys below belong to one project and the third to another.

```dotenv
AI_PROJECT_IDS=<project-one>,<project-one>,<project-two>
```

Never paste API keys into a ticket, chat or diagnostic log. Leave the mapping unset when uncertain. Both models can operate under one conservative quota scope if both are authorized on every key. A structurally valid mapping cannot prove project ownership.

- Legacy `GOOGLE_API_KEY`, `GEMINI_API_KEY`, `TAILOR_MODEL` and `TAILOR_PROJECT_IDS` are accepted. `TAILOR_MODEL` preserves cache compatibility only. Use `AI_PRIMARY_MODEL` to select the primary. Keep the existing project labels stable across releases and key replacement. Duplicate secrets are removed. Missing or conflicting labels collapse to one shared allowance. Explicit project filters require valid mappings.
- `AI_RPM` and `AI_INPUT_TPM` bound all services together over a rolling minute. `AI_RPD` caps each confirmed project until midnight Pacific. Defaults are 5 attempts, 60000 input tokens and 20 attempts per day. These are application ceilings. Set lower values when provider capacity or other consumers require them. The owner ceiling defaults to the smaller of 5 RPM and the application RPM. Explicit `AI_USER_LIMITS` still apply across services. A fallback attempt consumes its own reservation.
- `TAILOR_RPM`, `TAILOR_INPUT_TPM` and `TAILOR_RPD` now restrict only `resume_tailor`. An explicit service limits object takes precedence. If the old values represented actual project capacity, set the corresponding `AI_*` caps to those verified values. No migration or counter reset is needed.
- `AI_PROJECT_LIMITS`, `AI_QUOTA_POOLS` map project labels or pool names to JSON limits. A limit object requires `rpm`, `input_tpm`, `rpd` and optionally accepts `daily_tokens`, `output_tpm`, `spend_micros`. `AI_USER_LIMITS` overrides individual owner fields. `AI_GLOBAL_BUDGET` accepts the optional caps. Spend stays zero under the free-only policy.
- `AI_MODEL_CONFIG` maps configured IDs to overrides for enabled, priority, timeout, temperature, supported formats, token ceilings, allowed_services, projects, limits or a named pool. Model and pool caps are conservative aggregate ceilings across credentials. Project and owner daily limits apply per mapped project. Shared minute limits apply across all projects.
- `AI_SERVICE_POLICIES` maps existing service names to preferred and allowed_models arrays, output, timeout, attempts, fallback, structured or limits. For example, `{"ats_scanner":{"timeout":15,"output":4096,"preferred":["gemini-3.5-flash-lite"]}}`. Settings with invalid names or invalid limits disable remote generation and emit a configuration error without secrets.
- To retire a model, remove its ID from the primary or fallback list and overrides together, or set its `enabled` flag to false with another configured model available. For a new model, review Google lifecycle, supported request parameters, pricing and project access, update the reviewed allowlist and capability ceilings in the registry, then add SDK wire tests and configuration. Business services need no provider changes.

### Minimal deployment and optional caps

Keep existing free-only credentials, Redis, allowed model IDs and billing safeguards. No new variable is mandatory. Leave project mapping unset if ownership is unverified. Never use the number of keys as a quota multiplier. For example, three keys belonging to two confirmed projects use `AI_PROJECT_IDS=project-a,project-a,project-b`. Use the same ordering as `GOOGLE_API_KEYS`.

The following are syntax examples for a deployment whose free capacity has been verified separately. Do not overwrite stricter caps. The first three are numeric strings. The remaining values are optional JSON objects, without shell quoting in Render.

```dotenv
AI_RPM=5
AI_RPD=20
AI_INPUT_TPM=60000
AI_USER_LIMITS={"rpm":5,"rpd":15}
AI_MODEL_CONFIG={"gemini-3.5-flash-lite":{"pool":"lite"},"gemini-3.1-flash-lite":{"pool":"lite"}}
AI_QUOTA_POOLS={"lite":{"rpm":5,"input_tpm":60000,"rpd":20}}
AI_SERVICE_POLICIES={"resume_tailor":{"limits":{"rpm":2,"input_tpm":60000,"rpd":10}}}
```

The gateway reports `quota_scope` and `retry_after_seconds` on admission failures. The project and model reservations are distinct from application credits. A sent request can consume provider capacity even when rejected by the provider or by local checks. HTTP 429 responses include `Retry-After`. Replaying a verified export never calls the provider.

### Optional one-request ATS smoke check

Run only with approved free credentials, an existing user ID in `SMOKE_OWNER`, the actual quota Redis and sufficient provider capacity. Run from `resume-engine` using the configured backend environment. This sends one synthetic JD, disables fallback for this process, bypasses no quota checks and performs no user debit. It does not exercise login or the billing ledger.

```powershell
@'
import os
os.environ["AI_MAX_ATTEMPTS"] = "1"
os.environ["AI_FALLBACK_ENABLED"] = "false"
from app.services.evaluate_service import execute_evaluate_chain
result = execute_evaluate_chain(
    "Example Candidate\nSkills\nTools: Python, SQL\nExperience\nAnalyst | Example | 2023 - Present\n- Automated weekly reports using Python.",
    "Required: Python.\nPreferred: Rust.", owner=os.environ["SMOKE_OWNER"])
print(result["status"], result["score"], result.get("note", ""))
assert result["status"] == "verified" and result["score"] is not None
'@ | python -
```

### Optional six-model Tailor configuration

Keep the existing two-model production settings until access is verified. This is a syntax example for a hypothetical three-key deployment. The first two keys share project A, the third belongs to B. It assumes both Lite routes are authorized everywhere and all four additional routes have verified free access on A. Replace the labels with stable, actual project IDs, in the order of GOOGLE_API_KEYS. For twelve keys provide twelve entries, repeating IDs where applicable. Never infer the mapping from the key count. Leave AI_PROJECT_IDS blank and retain the two Lite routes when uncertain.

```dotenv
AI_PRIMARY_MODEL=gemini-3.1-flash-lite
AI_FALLBACK_MODELS=gemini-3.5-flash-lite,gemini-helium,gemini-3.6-flash,gemini-3.8-flash,gemini-4-hydrogen
AI_PROJECT_IDS=<project-a>,<project-a>,<project-b>
AI_MODEL_CONFIG={"gemini-helium":{"projects":["<project-a>"],"allowed_services":["resume_tailor"],"thinking_level":"minimal","pool":"additional"},"gemini-3.6-flash":{"projects":["<project-a>"],"allowed_services":["resume_tailor"],"thinking_level":"minimal","pool":"additional"},"gemini-3.8-flash":{"projects":["<project-a>"],"allowed_services":["resume_tailor"],"thinking_level":"low","pool":"additional"},"gemini-4-hydrogen":{"projects":["<project-a>"],"allowed_services":["resume_tailor"],"thinking_level":"low","pool":"additional"}}
AI_QUOTA_POOLS={"additional":{"rpm":1,"input_tpm":10000,"rpd":2}}
AI_SERVICE_POLICIES={"resume_tailor":{"preferred":["gemini-3.5-flash-lite"],"attempts":2,"fallback":true,"structured":true}}
AI_ALLOW_PAID_MODELS=false
AI_MAX_ATTEMPTS=2
```

The illustrative pool caps all four additional routes together. These are sample local ceilings, not verified Google limits. Replace them with approved limits within available free quotas. Preserve all existing stricter limits and unrelated entries by merging each JSON object. Do not activate a route without checking its project and method. A quota or access skip does not consume a provider attempt. A parsed response that fails Tailor evidence checks never triggers another generation.

### Tailor latency diagnostics

Compare like-for-like warm uncached PDFs with the same template. The numeric fields in tailor_metrics are in milliseconds. import_ms or profile_ms measures parsing or owner-scoped Vault lookup. db_ms includes job claims, holds, dispatch, checkpoints and finalization. redis_ms covers Tailor locks and preview markers. gateway_ms includes gateway admission, provider_ms, parsing and the dispatch callback, so do not add those counters together. validate_ms covers proposal verification. preview_ms includes template_ms, compiler_wait_ms and compilation of the initial PDF. compile_ms includes any optional compact pass as well. verify_pdf_ms includes all PDF checks. Compare renders and cache before attributing a slowdown to the compiler. The best-effort success analytics insert follows the HTTP response. Billing and export verification remain synchronous.

## Redis, failures and diagnostics

Reuse the existing `tailor:quota:` hash slot and project, minute, day and owner keys. Existing minute members remain readable. Unknown historical daily usage is counted conservatively. New minute members also encode output reservations. The day resets at Pacific midnight including DST. Redis is authoritative for the rolling minute. Do not clear counters. The old unmetered client left no reliable historical counts. If previous activity is unknown, wait for the daily reset or reduce caps to available headroom before rollout. Start new optional budget scopes at reset. Existing global caps remain in force.

An unavailable admission store prevents remote generation. Ambiguous reservations stay consumed. A lock or ledger outage can prevent even a local preview when owner access or idempotency cannot be verified. No model call is used to test recovery.

| Signal | Response |
|---|---|
| 400 | Reject without retry. Check the fixed reason for schema, parameters, credentials or tokens |
| 401, invalid key | Temporarily quarantine that credential |
| 403 | Restrict the affected project and model, or the whole project on explicit project denial |
| 404 | Mark the model unavailable for this project and try an eligible backup within the remaining budget unless the provider specified a delay |
| 429 | Stop immediately and share a conservative cooldown. Respect Retry-After, provider retry details and Pacific reset for daily exhaustion |
| Local read timeout or unfinished request | Stop immediately. A provider may still be processing it |
| 408, 500, 502, 503, 504, completed connection failure | Try one eligible different model only within remaining time and quota. Explicit server delay stops fallback |
| Safety refusal, empty or malformed output | No model switch. Return typed failure or recover valid Tailor fields |
| Repeated transient errors | Open the model circuit. One real request may probe after cooldown. Success closes it. Repeated failures extend it |

Health records include recent success and failure counts, latency, timestamps, consecutive failures and cooldown. Configuration handles disabled routes. A degraded model whose latency exceeds remaining time can yield to a backup. Historical health cannot guarantee current availability.

### Reading fallback decisions

At startup, look for one `ai_gateway_initialized` per worker. Check the primary and backup IDs, credential count, mapping status, quota scopes, maximum attempts and health tracking. `ai_config no_secondary_route` lists affected policies. A missing mapping warning and a missing route warning describe different problems.

Each result gives the static `eligible_model_count` and `fallback_available` after policy, schema and token filtering. Check `excluded_models` for the filter that removed a route. The circuit and quota checks still run immediately before dispatch. `fallback_reason` records the original failure. `fallback_attempted` requires a secondary HTTP send and `fallback_used` requires a parsed backup response. Business validation and billing run afterwards.

| Fallback skip reason | What to check |
|---|---|
| no_backup_configured, fallback_disabled, attempt_limit_reached | The deployed environment and the service-specific policy |
| service_restricted, schema_incompatible, input_limit, output_limit | Allowed models and services, schema and token budgets |
| model_unavailable, no_authorized_capacity | Model enablement, circuit and project access |
| quota_exhausted, shared_cooldown, provider_retry_after | The matching skip or attempt log. Wait for permission to resume |
| insufficient_deadline, inflight_timeout | Remaining request budget or a still-running call. No overlapping attempt is allowed |
| redis_unavailable, non_retryable, malformed, refused_or_empty | Restore admission or diagnose the first response. Do not retry to bypass a refusal |

In Render logs, correlate `ai_gateway_skip`, `ai_gateway_attempt`, `ai_gateway_result`, `tailor_metrics` and `service_metrics` by request_id. Check provider_attempts, provider_status, primary_failure, fallback_used, parsing and quota_admitted. A successful provider response can still fail evidence checks. Check accepted_edits, fallback, result_mode, cache and credit_delta. Cache hits bypass the gateway. The remaining daily count is a local estimate. No request text, owner ID, raw error, token or key belongs in diagnostic fields.

### Verify Tailor after an authorized release

1. Check the startup event and model endpoint. Twelve credentials without a confirmed mapping must still report one quota scope. Do not trigger artificial production failures.
2. Use a consented, anonymized resume and JD. Compare the downloaded text, metrics, links and project order with the source. Check the numeric counts for eligible, proposed, accepted, recovered and rejected edits. Rejections use `reject_*` counters. Summary acceptance and rejection are separate.
3. Compare `input_estimate` (conservative preflight units per attempt) with actual input, output and thinking tokens only when `usage_reported` is true. Check prepare_ms, provider_ms, compile_ms, verify_pdf_ms and duration_ms on the same request. Separate fresh requests from cache hits.
4. Check result_mode and credits_charged after export verification. A qualifying ai_verified PDF costs three app credits once. verified_partial, local_match, original and failed exports are free. A validation fallback records retained or invalid_response. Provider outages record outage.
5. Repeat identical inputs and switch templates within the checkpoint window. Expect no extra provider sends or charges. Cached downloads also skip compilation. Check owner and lease validation before diagnosing a replay miss.

The prior ATS 400 cannot be attributed to a specific field from the status alone. Its Pydantic schema contained nested definitions and references. The gateway inlines acyclic references, removes unnecessary metadata and preserves full local validation. SDK wire tests verify the emitted schema. A live failure would require the new sanitized reason and a review of project access.

## Adding a service

Define its Pydantic result and register a policy in `POLICIES`. Keep consent, grounding, business locks and payment in the service. A LinkedIn-style example using the existing registered schema follows.

```python
from app.services import ai_gateway
from app.services.linkedin_service import LinkedInResponse

def optimize(owner, approved_profile, instructions):
    result = ai_gateway.generate(
        service="linkedin", owner_id=owner, payload=approved_profile,
        instructions=instructions, response_schema=LinkedInResponse,
    )
    return result.data.model_dump()
```

## Verification, deployment and rollback

1. From `resume-engine`, install `requirements-test.txt` in a development environment and run `python -m unittest discover -s tests`. The gateway fixtures use the installed SDK with an offline HTTP transport and fakeredis with Lua. No live keys are needed. From `frontend`, run TypeScript 5 with `--noEmit` and `npm run build`.
2. Verify free project mappings, model permissions and quota headroom. Confirm the deployed Redis supports Lua. Check the old and new workers use the same Redis instance. Preserve previous config securely.
3. After owner approval, push the verified main commit once to `career-catalyst`. Monitor the automatic Render and Vercel deployments. Check startup diagnostics, public model list and API health. Do not start duplicate deployments.
4. With live testing approved, submit one consented synthetic request. Confirm one primary attempt, verified content and the correct single credit deduction. Repeat inside the cache window and export again with zero extra calls. Verify failover via offline fixtures or observed real outages without intentionally consuming production quota.
5. To contain a problem, disable fallback first or set `AI_GATEWAY_ENABLED=false` to pause all remote operations. For rollback, revert the release commit on main after approval and restore the prior environment. Keep the quota counters intact. The previous legacy client lacks shared quota enforcement, so restrict its traffic until the next reset if headroom is uncertain.

## Fallback activation checks

On 30 December 2026, 91 backend tests passed with zero failures or skips. The offline Tailor workflow verified the second model's approved rewrite in the actual PDF, excluded an unsupported edit, and charged once. The two-failure path released the hold without charging. Every registered policy was also exercised with a mocked primary 503. Selected fields from a simulated Tailor result using the rollout settings follow.

```json
{"service":"resume_tailor","success":true,"model_used":"gemini-3.5-flash-lite","provider_attempts":2,"fallback_reason":"primary_503","fallback_skip_reason":null,"fallback_used":true,"fallback_attempted":true,"fallback_model":"gemini-3.5-flash-lite","eligible_model_count":2}
```

These tests do not establish live Google access or production fallback success.

## Original offline release evidence

On 29 December 2026 the full backend discovery run passed 85 tests in 44.627 seconds, with no failures or skips. This includes the 47 Tailor regressions and 38 gateway and integration tests. The existing tests now patch the moved provider boundary. TypeScript 5.9.3 passed with no emit and the frontend production build completed with existing lint and bundle-size warnings.

| Simulated condition | Observed result |
|---|---|
| Primary success | One HTTP request and one quota reservation |
| 503 then successful backup | Two HTTP requests, two reservations, one Tailor dispatch and one verified three-credit charge. A repeated PDF and a DOCX replay cost zero |
| Both models return 503 | No debit. Tailor released the hold and produced a local result |
| 429 with a 456-second delay | One HTTP request, no fallback, a different service blocked during cooldown |
| Four concurrent service requests at an artificial two-RPM cap | Two admissions and two refusals |
| Invalid ATS schema response | A local review and no retry. The next valid response scored normally |
| Redis unavailable, duplicate in flight, expired deadline | No additional HTTP attempt |
| Open circuit after two failures | Backup chosen, then one half-open primary probe and normal routing after recovery |

The tests used a local Redis emulator with Lua, mock HTTP responses through the pinned SDK and database doubles. The PDF and DOCX tests used local renderers. No live Gemini call, hosted Redis, production Supabase transaction or deployed latency was tested.

Warm local benchmark with two warmups per group, a small synthetic ATS payload and the same isolated Redis implementation

| Path | Samples | Median | 95th percentile |
|---|---:|---:|---:|
| Routing, accounting and parsing with stub transport | 40 | 5.07 ms | 7.47 ms |
| SDK with one mocked HTTP success | 30 | 7.51 ms | 9.60 ms |
| SDK with mocked 503 and backup success | 20 | 16.50 ms | 22.18 ms |

Production network, model and rendering latency require separate measurement. Local results do not establish a production end-to-end SLA.

## Release file inventory

### Created

- `docs/AI_GATEWAY.md`
- `resume-engine/app/services/ai_gateway/__init__.py`
- `resume-engine/app/services/ai_gateway/gateway.py`
- `resume-engine/app/services/ai_gateway/gemini.py`
- `resume-engine/app/services/ai_gateway/health.py`
- `resume-engine/app/services/ai_gateway/registry.py`
- `resume-engine/app/services/shared.py`
- `resume-engine/requirements-test.txt`
- `resume-engine/tests/test_ai_gateway.py`

### Modified

- `frontend/src/components/ModelSelector.tsx`
- `frontend/src/pages/ProjectVisualizerPage.tsx`
- `resume-engine/.env.example`
- `resume-engine/app/config.py`
- `resume-engine/app/main.py`
- `resume-engine/app/services/cover_letter_service.py`
- `resume-engine/app/services/evaluate_service.py`
- `resume-engine/app/services/interview_service.py`
- `resume-engine/app/services/letter_editor.py`
- `resume-engine/app/services/linkedin_service.py`
- `resume-engine/app/services/outreach_service.py`
- `resume-engine/app/services/review_results.py`
- `resume-engine/app/services/roadmap_service.py`
- `resume-engine/app/services/tailor/application_question.py`
- `resume-engine/app/services/tailor/generation.py`
- `resume-engine/app/services/tailor/service.py`
- `resume-engine/app/services/tailor/telemetry.py`
- `resume-engine/app/services/visualizer_service.py`
- `resume-engine/list_models.py`
- `resume-engine/tests/test_tailor_quality.py`
- `resume-engine/tests/test_tailor_stability.py`

### Moved and revised

- `resume-engine/app/services/tailor/quota.py` → `resume-engine/app/services/ai_gateway/quota.py`

### Removed

- `resume-engine/app/services/llm_client.py`
