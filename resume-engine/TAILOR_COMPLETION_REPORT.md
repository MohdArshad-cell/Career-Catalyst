# Resume Tailor V2 completion branch

This report records the earlier db159fa baseline. See the [V2 quality report](TAILOR_V2_QUALITY_REPORT.md) for the current verification results, configuration, limitations and file inventory.

The original Markdown plan remains the release specification. The completion branch delivers local quality improvements and a consent-gated staging pilot. It was developed and tested without live Gemini calls and without changing hosted Supabase or production configuration.

## Architecture and fixes

- Job descriptions combine reviewed domain aliases, contextual qualification classes, list parsing, and technical token recognition. Unknown terms survive extraction. Exact source terms and reviewed aliases can support claims. Fuzzy responsibility matches are retained as partial evidence.
- Phrase-level cues separate explicit use, partial familiarity, negative evidence, and uncertain evaluation. Machine Learning and related skills retain their meaning. JavaScript cannot satisfy Java.
- Rewrite checks bind a proposed edit to its source bullet and parent entry. Structured signatures compare signed metrics, currency, units, scales, and order. Controlled action equivalents allow changes such as "Developed REST APIs" to "Built REST APIs". Unverified paraphrases are restored. Summary synthesis accepts separately verifiable sentences linked to the original facts.
- A staging request uses the existing local profile and analysis, durable job claim, credit hold, atomic budget reservation, single structured generation attempt, verified edit checkpoint, and PDF verification before credit finalization. A ready replay makes no new charge. Changing templates, restoring edits, and exporting reviewed DOCX can reuse the checkpoint without a generation. Interrupted rendering can recover from a valid checkpoint within the job lease. The local-only flag is enforced during rollback.
- Expired jobs are explicit. Checkpoints and artifacts have separate expiry. Expired content never silently starts a second, paid generation. Qualified answers show source evidence and verified PDF coverage. The legacy evaluator now distinguishes unavailable dimensions from observed coverage and uses complete cache keys.
- The review screen clears stale output after input changes. The optional AI pilot shows consent, actual credits, original and revised text, reversible edits, export warnings, and local fallback. The staging client polls owner-checked job state during the active request.

## Files

Paths under `app/`, `migrations/` and `tests/` are relative to `resume-engine/`. No files were removed.

| Area | Created | Modified |
|---|---|---|
| JD and evidence | `app/services/tailor/industry_terms_v2.json` | `app/services/tailor/requirements.py`, `matching.py`, `contracts.py`, `planner.py`, `validation.py` |
| Staging and exports | `app/services/tailor/staging.py`, `migrations/003_tailor_result_expiry.sql`, `migrations/004_tailor_rewrite_checkpoint.sql`, `tailor.env.example` | `app/main.py`, `app/services/tailor/local.py`, `orchestrator.py`, `quota.py`, `rewrite.py`, `export_checks.py`, `Dockerfile` |
| Evaluation and tests | `tests/fixtures/tailor/synthetic_pairs.jsonl`, `tests/test_tailor_completion.py` | `app/services/evaluate_service.py`, `tests/tailor_release_evaluation.py`, `tests/test_evaluate_service.py`, `tests/test_tailor_edits.py`, `tests/test_tailor_preview.py`, `tests/test_tailor_quota.py`, `tests/test_tailor_transactions.cjs` |
| Frontend | | `frontend/package.json`, `frontend/src/setupTests.ts`, `frontend/src/App.test.tsx`, `frontend/src/pages/AiTailorPage.tsx`, `frontend/src/pages/ResumeEvaluator.tsx` |
| Documentation | `TAILOR_COMPLETION_REPORT.md` | |

## Measured verification

The synthetic suite contains 100 controlled resume/JD pairs. Seventy development cases were run and 30 held-out cases were reserved. Against the same development cases, the prior implementation identified 19% of the labeled supported qualifications and the completion implementation identified 100%. Reported support precision was 100% on these controlled cases for both. In five local passes per version, median analysis moved from 0.213 ms to 0.352 ms and p95 moved from 0.435 ms to 0.624 ms. These times cover ingestion, JD extraction and matching, without network, database or rendering. The fixtures are intentionally structured and do not replace manually labeled cases or independent recruiter review.

Real PDF regressions verify employer and title order and bullet attribution in all six supplied templates. Synthetic provider tests check one transport attempt through provider error responses. Job integration tests check replay, credit and checkpoint transitions against disposable PostgreSQL and fake Redis. No live Gemini quota was used. Provider model availability and comparative quality, actual warm generation time, and production traffic remain unmeasured.

## Staging migration and configuration

1. Review and test migrations `001` through `004` in order on a disposable or approved staging database. An existing staging installation with `001` and `002` applied only needs `003` and `004`. The expiry migration repairs legacy ready rows without results.
2. Leave remote processing off while testing the local feature with `TAILOR_V2_ENABLED=true`. The existing database and Redis settings remain required as applicable. The base Docker image now exercises cached templates as the unprivileged runtime user during its build. This workstation's Docker daemon was unavailable, so the image itself was not verified locally.
3. The full pilot variables are listed in `tailor.env.example`. The remote mode requires both the V2 and remote switches, the atomic credit writer, `TAILOR_DEPLOYMENT=staging`, approved data policy, a dedicated project and staging key, verified prices, verified project and per-user limits, and affirmative consent on each request. Leave all paid flags off until authorized. The capability endpoint advertises AI mode only when the server controls are configured.
4. Use `reconcile_tailor_jobs()` through an approved backend maintenance schedule to expire checkpoints and artifacts. The repository does not install a hosted schedule. The completed database tests use a disposable engine and should be supplemented with real multi-connection Postgres and Redis concurrency and failure tests.

## Deployment and rollback

Deploy backend migrations and backend code to staging before deploying the client against it. Verify local-only and zero-credit behavior first. Only after separate approval, a bounded provider benchmark, and data-policy clearance, evaluate the staging AI path. Keep production remote disabled. Turn off remote processing first if staging exhibits a claim, export or billing issue. V2 can operate locally. If V2 itself must be rolled back, disable its flag and leave the additive migrations in place. Explicit local-only requests then receive an unavailable response and cannot enter legacy generation.

## Remaining release gates

- Verify current provider model, prices and project limits with an approved benchmark budget, then measure end-to-end warm and cached timings. The isolated pilot budget protects the dedicated project. Shared quotas across legacy Gemini services and multiple deployment projects still require integration.
- Run the reserved cases once the rubric is frozen. Obtain manually labeled, authorized real-world resumes and blind recruiter reviews. The current semantic logic is conservative and does not verify arbitrary paraphrases, transferable skills or synthesized claims automatically.
- Validate hosted migration shape, independent parser compatibility, Docker and OCR, live Redis and Postgres contention, retention and deletion policies, and external failure recovery. Long and unusually formatted CVs need richer fixtures.
- Staging exposes actual job state while the browser request is open. A durable background queue, richer pagination and section diagnostics, and a broader before/after ATS comparison remain open. The broader rollout gates from the original plan remain in force.
