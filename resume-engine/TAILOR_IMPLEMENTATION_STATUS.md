# Resume Tailor implementation status

The original implementation plan remains the release specification. The repository contains a working local preview behind `TAILOR_V2_ENABLED` and separate staging code for AI rewrites, quota, and billing. The default route still accepts legacy payloads. The v2 route uses no Gemini calls and charges zero credits. No migration was applied to hosted Supabase. No flags were changed in a deployment.

## Stage 1 — Baseline and misleading output

**Acceptance checks passed.** Empty reports display no match percentage after resubmission and manual editing. The pending state reflects the request. Synthetic baseline tests distinguish raw and structured resumes, cached and uncached JDs, and logical operations from HTTP attempts. The baseline does not measure live provider latency.

- Created `app/services/tailor/telemetry.py`, `tests/test_tailor_baseline.py`, and `frontend/src/pages/AiTailorPage.test.tsx`.
- Modified `app/main.py`, `app/generator.py`, `app/services/llm_client.py`, `app/services/tailor_service.py`, `tests/test_tailor_service.py`, and `frontend/src/pages/AiTailorPage.tsx`.
- The legacy years-of-experience test now uses fixed dates and checks the categories produced by the existing implementation.

## Stage 2 — Contracts and resume profiles

**Implemented and tested locally.** The flag selects the new contract, structured import is authenticated, and the owner-scoped backfill and stale-revision checks are covered. Disposable PostgreSQL checks cover revisions, access privileges and deletion. Basic PDF/TXT/JSON support is available. Text parsing deliberately flags ambiguous fields and uses explicit role, employer, and date delimiters when grouping plain text. The structured import keeps source data and PDF coordinates. Hosted schema compatibility and a broader import fixture set remain open.

- Created `app/services/tailor/contracts.py`, `dates.py`, `import_worker.py`, `ingest.py`, `profile.py`, `text_profile.py`, all in the tailor package except where the full path is given.
- Created `migrations/001_resume_profiles.sql`, `tests/test_tailor_ingest.py`, `tests/test_tailor_profile.py`, and `tests/test_tailor_transactions.cjs`.
- Modified `app/config.py`, `app/main.py`, `frontend/src/components/PdfUploadButton.tsx`, `frontend/src/pages/AiTailorPage.tsx`, and `frontend/src/pages/ResumeVaultPage.tsx`.

## Stage 3 — Local matching and preview

**Core workflow tested.** Matches show original candidate evidence beside the relevant JD excerpt. The tests cover distinct technical terms, alternatives, uncertain eligibility, domain aliases, same-candidate selection, ties, factual retention, and real PDF preview. Vault entries without a trusted candidate scope require manual selection. Broader task and object matching and the held-out precision and recall gates remain open.

- Created `app/services/tailor/industry_terms_v1.json`, `local.py`, `matching.py`, `planner.py`, `requirements.py`, and `selection.py` in the tailor package.
- Created `tests/test_tailor_matching.py` and extended the Tailor page integration tests.
- Modified `app/main.py` and `frontend/src/pages/AiTailorPage.tsx`.

## Stage 4 — Quota, credit holds, and duplicate work

**Staging components only.** Redis Lua tests cover request and input-token budgets, spend reconciliation, cooldown, Redis loss, user and shared scopes, and Pacific midnight. Disposable PostgreSQL tests cover identical claims, changed payloads, the last three credits, the verification requirement, and one debit per job. The migration and atomic credit writer are off in deployments. SQL has a reconciliation function. Scheduled cleanup, shared accounting across every Gemini caller, production budget configuration, and live-path job and result integration remain open.

- Created `app/services/tailor/jobs.py`, `quota.py`, `migrations/002_tailor_jobs_and_credits.sql`, and `tests/test_tailor_quota.py`.
- Extended `tests/test_tailor_transactions.cjs`.
- Modified `app/config.py`, `app/main.py`, and `requirements.txt`.

## Stage 5 — Bounded one-call rewrite

**Synthetic transport and verification tested.** The candidate count follows resume length, evidence relevance, and the input and output budgets. The patch targets specific source IDs. Unsupported ownership, cross-role metrics, unsupported terms, and bad exports are rejected in synthetic tests. The user-facing API does not invoke this path. Model benchmarking, the deployment data policy, staging with the actual quota configuration, and persistent recovery of verified edits before rendering remain open.

- Created `app/services/tailor/orchestrator.py`, `rewrite.py`, `validation.py`, and `tests/test_tailor_edits.py`.
- Modified `contracts.py`, `ingest.py`, `planner.py`, `text_profile.py`, and `requirements.txt`.

## Stage 6 — Export checks and review

**Local PDF verification tested.** The preview renders approved text in an isolated temporary directory. It checks extracted text, source bullets, and page boundaries. There is a bounded compact rerender for explicit page limits. The review screen shows matches, gaps, and fields needing review. Historical PDF coverage, comparison and per-bullet revert for AI edits, cached rerenders, asynchronous status, timing gates, and independent parser review remain open.

- Created `app/services/tailor/export_checks.py` and `tests/test_tailor_preview.py`.
- Modified `app/generator.py`, `app/services/tailor/local.py`, `Dockerfile`, the six resume templates, and `frontend/src/pages/AiTailorPage.tsx`.

## Stage 7 — Additional formats

**Format fixtures tested.** The optional format flag covers DOCX import and export and known LaTeX structures. Uploaded LaTeX is read as text. A separate optional Docker image includes the OCR tools used by the bounded import subprocess. A real OCR fixture run, Docker image verification, and large-CV and diverse layout acceptance remain open.

- Created `app/services/tailor/additional_formats.py`, `docx_export.py`, and `tests/test_tailor_formats.py`.
- Modified `app/config.py`, `app/main.py`, `app/services/tailor/contracts.py`, `import_worker.py`, `ingest.py`, `local.py`, `Dockerfile`, `requirements.txt`, `frontend/src/components/PdfUploadButton.tsx`, `frontend/src/pages/AiTailorPage.tsx`, and `frontend/src/pages/ResumeVaultPage.tsx`.

## Stage 8 — Evaluation and rollout

**Evaluation harness tested with small fixtures.** The harness reports precision, recall, denominators and review rates by domain. The 100 manually labelled pairs, 30 held-out pairs, independent recruiter review, latency measurement, privacy and billing sign-off, and staged rollout have yet to occur. The legacy path is still present.

- Created `tests/tailor_release_evaluation.py` and `tests/test_tailor_evaluation.py`.
- No files were removed in any stage.

## Verification summary

- 51 tailoring backend tests and two Tailor page tests passed.
- Both migrations passed the disposable PostgreSQL transaction test.
- Real Tectonic smoke checks passed for all six resume templates on a synthetic profile.
- The frontend production build passed with lint warnings. Type-checking passed with TypeScript 5.9.

## Known repository-wide test issues

The unrelated evaluator tests still expect scores of 69 and 100 where the existing implementation returns 61 and 80. The app-wide frontend smoke test still fails at Jest's React Router resolution. The Tailor page integration tests exercise the page independently of that smoke test.
