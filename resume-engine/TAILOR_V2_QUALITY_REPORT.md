# Resume Tailor V2 engineering and verification report

The starting point was [db159fa](https://github.com/MohdArshad-cell/Career-Catalyst/commit/db159fa). This work stays on [feature/resume-tailor-v2-completion](https://github.com/MohdArshad-cell/Career-Catalyst/tree/feature/resume-tailor-v2-completion). Local checks passed as recorded below. Paid production generation remains disabled. No hosted resources were modified.

## Phase review

| Phase | Implementation and verification | Remaining evidence or limitation |
|---|---|---|
| 1 — Verification | The validator matches action, object, collaborators, tools, linked outcomes, dates and metric signatures within the cited parent. It distinguishes verified, review-required and rejected text. Only verified text is applied. | The local concept vectors rank evidence. The English parser handles a bounded set of predicates and structures. A high similarity score cannot approve an edit. General paraphrase accuracy is unproven. |
| 2 — Summary | Supports multiple IDs per sentence and an exact source title opening. Checks 40–75 words, sentence citations and individual claims. Corrected the reference to the merged resume before it existed. Verified with a synthetic provider and real PDF. | Sentences spanning roles and unsupported statements about tenure or progression are withheld. Line count is advisory. |
| 3 — Writing | Added guidance for ownership, tense, technical decisions, impact and projects. Prioritizes supported bullets across roles. Groups and normalizes unqualified skill labels. | Natural writing, tone and readability still need blind review. The verifier may retain the source for a good paraphrase it cannot parse. |
| 4 — Job matching | Separates linked technical requirements and durations, including alternatives, ranges, number words and multiple durations. Merges dated intervals and retrieves contextual responsibilities for review. | Only a title explicitly naming a scope can substantiate the whole dated interval for that scope. Bullet mentions, approximate dates and unspecified equivalent credentials do not establish duration. |
| 5 — Industry profiles | 19 configurable profiles, selected locally from title, requirements and domains. At most one guidance string goes to the provider. | These writing cues need practitioner review. They are never candidate evidence. |
| 6 — Layout | Preserve, one-page, two-page and extended CV modes. Uses imported page count when available, section sizes and estimated template capacities. A page cap permits one compact rerender before requesting review. | Space recommendations are estimates. Small type, gaps, orphan headings and wrapping are heuristics. The PDF text and page checks decide whether an export can be charged. |
| 7 — PDF | Added bounded compiler deadlines, offline probes, typed errors and a currency font fallback. Checked six templates at three lengths, including contacts, Unicode, currency, percentages, links, technical punctuation, multiple employers, projects and custom sections. | Earlier timeout failures did not reproduce in the final host run. Their historical cause remains unknown. The default timeout stayed at 10 seconds. Other scripts can require additional fonts. |
| 8 — Privacy | Explicit allowlist, per-request consent, owner-scoped job reuse, contact and employer redaction, and exact synthetic pair matching. Unknown and missing policies keep processing local. | Redaction can miss unstructured identifiers. A formal processing review is required before allowing client content. |
| 9 — Evaluation | Retained the terminology suite and added 100 synthetic full resumes with job descriptions and source annotations. Only 70 development cases were scored. | 30 reserved cases remain unevaluated. The generated cases reuse structures. They do not establish independent recruiter quality. |
| 10 — Efficiency | Reserves output space for a summary, sizes edits by evidence and configured limits, and prepares the model payload only on fresh claims. Cached profile revisions and approved edit checkpoints remain reusable. | Live provider token totals and latency require an approved benchmark. |
| 11 — Targets | Synthetic checks below measure support, factual mutations, template fidelity, counts and local latency. | End-to-end live generation median ≤6 seconds, p95 ≤12 seconds and hosted cache ≤1 second remain unverified. |
| 12 — Delivery | Backend, browser client, migration tests, Docker image and documentation are tracked below. | No merge, hosted migration, production rollout or paid calls. |

## Behavior examples

A source bullet reading “Developed REST APIs using Spring Boot.” can become “Built REST APIs with Spring Boot.” The previous validator rejected that change of connector. A supported collaboration can read “Reduced REST API response time by 35% with the backend team using Spring Boot and PostgreSQL.” Replacing collaboration with leadership, changing the percentage or moving the result to another employer prevents application.

The staging integration test supplied these three facts for one backend engineering role. Its verified sample summary reads as follows.

> Backend Engineer who built REST APIs for the internal payment reconciliation platform with Spring Boot and reduced response time by 35% using PostgreSQL indexing and execution plan analysis. Automated daily international account reconciliation checks for the finance operations team using Python and SQL.

“Must have 3 years of Java and Spring Boot experience” now produces two technology matches and a linked duration check. A Java title and a Spring Boot bullet support the technologies when both appear in the work, while the full three-year combination remains unverified. A database optimization request can retrieve PostgreSQL query indexing evidence as partial support.

## Measurements

The 70 development pairs yielded 280 of 280 correct required or preferred qualification labels, with no extra labels in those categories. All 168 reported supported qualifications matched the 168 labeled positives. This gives 100% precision and recall on those specific labels. One annotated responsibility per pair gave 70 of 70 correct source or absent decisions. Positive evidence ranked first for 56 of 56 positive contextual examples.

The validator accepted 70 of 70 scripted legitimate rewrites and 70 of 70 supported summaries. It accepted zero of 70 changed metrics, zero of 70 ownership inflations, zero of 70 wrong-parent edits and zero of 70 summaries with an invented metric. Per-entry bullet counts were preserved in all 70 cases. Median bullet length was 13 words. That is a readability indicator only.

In one host run, local parsing, extraction and matching took 3.578 ms median and 4.829 ms p95. Ranking bullets with sparse concept vectors took 0.156 ms median and 0.261 ms p95 per resume. This dependency-free option was evaluated locally. ONNX was not installed or benchmarked. There were 56 eligible prompts with a median serialized data payload of 1,136.5 bytes, excluding system instructions and schema. Bytes are not a provider token measurement.

The integration test uses the real Google SDK with an HTTP mock, fake Redis, simulated job operations and real local rendering. It records one request and one credit finalization for an accepted export, then zero additional provider requests and zero new deductions for a hit, template/layout switch, restoration and DOCX export. A sample run recorded 1.34 ms for the mocked cache hit. The transaction suite separately exercises four migrations in disposable PostgreSQL via PGlite, including duplicate claims, insufficient balance, expiry, checkpoint recovery and owner isolation. Additional concurrency checks are recorded below.

### Offline Docker timings

The pipeline fixture ran once to warm the process, then ten times with the network disabled. Each run used fresh simulated job and quota state, a scripted SDK response and real rendering. The p95 is the nearest-rank value, which is the maximum for ten samples. These numbers exclude provider and hosted storage latency.

| Operation | Median | p95 |
|---|---:|---:|
| Simulated rewrite through verified PDF | 857.93 ms | 1146.62 ms |
| Cached result | 1.38 ms | 2.29 ms |
| Template and layout change | 840.98 ms | 1188.68 ms |
| Restore original edits | 829.80 ms | 1034.32 ms |
| DOCX replay | 31.20 ms | 69.91 ms |

## Release checks

| Check | Result |
|---|---|
| Backend pytest | 114 passed in 73.60 s. Pytest warned that the existing asyncio_mode option was unknown. |
| Frontend | 4 Jest tests passed. TypeScript 5.9.3 passed. Production build passed with source maps disabled to reduce memory use. The bundle-size warning remains. |
| Windows Tectonic 0.15.0 | 18 of 18 release documents passed text, link, font and exact page checks. The slowest release fixture took 4.79 s in the final suite. |
| Linux production Docker target | Built locally. The unprivileged user passed offline preflight and all 18 release documents with the network disabled. Docker warned about the existing shell-form CMD. |
| PGlite | 1 transaction suite passed across migrations 001–004. |
| PostgreSQL 15 | Separate connections in an isolated disposable container yielded 1 new job and 19 joins. Two competing holds admitted only one. An invalid result could not debit credits. Eight finalizations created one billing event and one three-credit debit. |
| Redis 7 | Four quota checks rerun against a temporary local container passed. These covered 20 concurrent same-owner admissions, separate owners, project and model limits, spend reconciliation and total daily tokens. |
| Live Gemini | 0 requests. No live token counts, pricing validation or provider latency measurements. |

## Reproduction and staging

Run commands from the project root in a configured test environment. Use a synthetic placeholder for the existing required GOOGLE_API_KEY setting when running offline tests. The tests substitute provider transports. Do not supply live project credentials to these tests.

```powershell
Set-Location resume-engine
$env:PYTHONPATH = '.'
venv\Scripts\python -m pytest -q
venv\Scripts\python tests/tailor_quality.py
venv\Scripts\python tests/tailor_postgres_release.py
docker build -t career-tailor-v2:local-check .
docker run --rm --network none career-tailor-v2:local-check python -m app.services.tailor.pdf_health --release
Set-Location ../frontend
npm.cmd test -- --runInBand --watchAll=false
npx.cmd --yes --package typescript@5.9.3 tsc --noEmit
$env:GENERATE_SOURCEMAP = 'false'
npm.cmd run build
```

The PostgreSQL test requires the postgres:15-alpine image in the local cache and only creates an isolated disposable database. For the separate PGlite suite, point TAILOR_TEST_PGLITE at the installed @electric-sql/pglite package and run `node --test tests/test_tailor_transactions.cjs` from resume-engine. The reserved JSONL file is never opened by the development evaluator.

No new SQL migration is needed for an installation already at 004. On a fresh disposable or authorized staging database, apply migrations 001, 002, 003 and 004 in numeric order after the base application tables exist. Schedule the existing reconcile_tailor_jobs() task only in an authorized environment. Parser version 5 causes a lazy refresh of older saved profiles. Reload and confirm a stale revision. Prompt version 3 isolates older rewrite keys.

Use [tailor.env.example](tailor.env.example) as the configuration inventory. Start with remote flags off. Enable TAILOR_V2_ENABLED in local testing to select V2. Staging dispatch additionally requires TAILOR_REMOTE_ALLOWED, TAILOR_ATOMIC_CREDITS_ENABLED, TAILOR_DEPLOYMENT=staging, a dedicated project, verified model, prices, positive limits, Redis and request consent. TAILOR_APPROVED_DATA_POLICY defaults to disabled. The synthetic-only value allows only the exact built-in SYNTHETIC_PAIR resume and job description. The approved-client-processing value requires organizational authorization and explicit per-request consent. An unknown or missing policy keeps processing local. Production dispatch remains blocked.

The PDF compiler needs Tectonic and a prewarmed cache. The image installs DejaVu Sans for ₹, £ and €. Windows and macOS use Arial for these symbols. Verify every deployment with the offline probe. TAILOR_COMPILER_TIMEOUT_SECONDS defaults to 10 and is bounded to 3–20 seconds per pass. Disable the remote flag first on rollback. If needed, turn off V2 and keep the additive schema intact.

## Remaining release work

The live Gemini budget, model approval and client processing authorization remain outstanding. Keep the reserved examples closed until a frozen evaluation plan is approved. Independent human assessments, unusual document formats, broad Unicode coverage, hosted failure recovery, retention policy checks and cross-service quota coordination remain open. A synthetic benchmark cannot certify general factual accuracy, recruiter preference or full production readiness.

## File inventory since db159fa

Paths are relative to the repository root. No files were removed.

### Created

- `resume-engine/.dockerignore`
- `resume-engine/app/services/tailor/layout.py`
- `resume-engine/app/services/tailor/pdf_health.py`
- `resume-engine/app/services/tailor/semantics.py`
- `resume-engine/app/services/tailor/writing.py`
- `resume-engine/app/services/tailor/writing_profiles.json`
- `resume-engine/tests/fixtures/tailor/full_development.jsonl`
- `resume-engine/tests/fixtures/tailor/full_held_out.jsonl`
- `resume-engine/tests/tailor_postgres_release.py`
- `resume-engine/tests/tailor_quality.py`
- `resume-engine/tests/test_tailor_intelligence.py`
- `resume-engine/tests/test_tailor_pipeline.py`
- `resume-engine/tests/test_tailor_quality.py`
- `resume-engine/tests/test_tailor_release_pdf.py`
- `resume-engine/TAILOR_V2_QUALITY_REPORT.md`

### Modified

- `frontend/src/components/PdfUploadButton.tsx`
- `frontend/src/pages/AiTailorPage.test.tsx`
- `frontend/src/pages/AiTailorPage.tsx`
- `resume-engine/Dockerfile`
- `resume-engine/app/generator.py`
- `resume-engine/app/services/tailor/contracts.py`
- `resume-engine/app/services/tailor/export_checks.py`
- `resume-engine/app/services/tailor/ingest.py`
- `resume-engine/app/services/tailor/local.py`
- `resume-engine/app/services/tailor/matching.py`
- `resume-engine/app/services/tailor/orchestrator.py`
- `resume-engine/app/services/tailor/planner.py`
- `resume-engine/app/services/tailor/requirements.py`
- `resume-engine/app/services/tailor/rewrite.py`
- `resume-engine/app/services/tailor/selection.py`
- `resume-engine/app/services/tailor/staging.py`
- `resume-engine/app/services/tailor/text_profile.py`
- `resume-engine/app/services/tailor/validation.py`
- `resume-engine/tailor.env.example`
- `resume-engine/tests/test_tailor_completion.py`
- `resume-engine/TAILOR_COMPLETION_REPORT.md`

## Implementation commits

- [d3c3e0b](https://github.com/MohdArshad-cell/Career-Catalyst/commit/d3c3e0b472b82b133f1fda85b6c5db25cd1c32e2) Verify attributed claim frames and multi-source summary sentences before export
- [c57ced1](https://github.com/MohdArshad-cell/Career-Catalyst/commit/c57ced1ccdfd4e9fa5e6cdfcf2167bea35c265d1) Separate duration requirements and rank contextual responsibility evidence
- [ce73b6c](https://github.com/MohdArshad-cell/Career-Catalyst/commit/ce73b6c4db4733664c165ed106cd2a25d48aa88c) Budget layout-aware edits, select industry guidance and enforce staging data policies
- [2dcb6b2](https://github.com/MohdArshad-cell/Career-Catalyst/commit/2dcb6b291591429cb52c520a6a6d2cfbe5dece3d) Check offline Tectonic, fonts and verified one to three page releases
- [7705257](https://github.com/MohdArshad-cell/Career-Catalyst/commit/7705257dbe53ad5173c72fb8fc25a7dd1253fe47) Add separately labeled full-length development and reserved evaluation pairs
- [5e1f541](https://github.com/MohdArshad-cell/Career-Catalyst/commit/5e1f5414f12bb4859753dc10653855c72fea7bee) Verify scoped titles and exercise summary, review and cache with a simulated transport
- [cca70ac](https://github.com/MohdArshad-cell/Career-Catalyst/commit/cca70ac29700d2bedaaabe9fe0d3eba96eb20bf9) Embed currency glyphs and verify release page counts across templates
- [69ec31c](https://github.com/MohdArshad-cell/Career-Catalyst/commit/69ec31c4cb21a95af38ded76f7c97cfec8da072f) Exercise competing holds and duplicate finalization on disposable PostgreSQL connections
