# Resume Tailor V2 benchmark and release decision

**No-go for paid production.** The recovery and PDF fixes passed their targeted tests. The offline run does not establish better generated writing or lower provider cost. ATS indicators were unchanged at 67.22/100 and writing indicators moved from 45.45 to 45.53. No independently rated or live-generated output was available.

[Local dashboard](benchmarks/reports/current/index.html) · [Scores](benchmarks/reports/current/scores.csv) · [Detailed evidence](benchmarks/reports/current/results.json) · [Blind review kit](benchmarks/reports/current/blind.zip) · [Checklist](TAILOR_V2_RELEASE_CHECKLIST.md)

## Design and limits

The V2 route retains local import, evidence matching, bounded planning, a single optional staging request, claim checks and a verified export before debit. Owner-scoped jobs, Redis admission and edit checkpoints protect replay. The feature remains gated. The benchmark is separate from the public UI.

Fifteen fictional profiles each received a strong, moderate and weak JD. Each A version preserves the source data using the same renderer. B was not run. C uses controlled proposals on the V2 plan in 28 cases and local optimization in 17. Scripted proposals test verification and presentation, not generative ability. The repeated synthetic structures make this an engineering test with limited generalizability. Neither the independent reference drafts nor the blind worksheets have human approval. The previous 30 reserved full profiles were not evaluated.

## Regressions and recovery

- Credit top-up previously left zero reclaimable jobs in eight attempts. Migration 005 now allows one fresh lease under concurrent submissions with new request keys after known pre-dispatch failures. An old key cannot authorize a new attempt. Ambiguous historic failures, validation failure and uncertain post-dispatch outcomes remain blocked. Unexpired verified edits can be rerendered after export failure. Freshness and owner checks remain required.
- Twelve of 45 initial PDFs failed attribution checks. Two templates printed null optional fields as “None” between roles and employers. The renderer now leaves absent values blank. All 45 final V2 documents passed the import, scripted factuality and PDF gates. These gates do not assess writing quality. The electrical and healthcare subsets were rerun after preserving exact JD abbreviations such as PCB during skill normalization.
- Docker prewarming left the temporary directory owned by root. The image now gives the runtime account access. An isolated cover-letter test also attempted a Tectonic bundle download for size11.clo. The build now warms the cover template and enables cached-only cover rendering. External generation was never used. The final isolated suite passed.
- Backend and benchmark tests totaled 122 passes under Docker with networking disabled. Four frontend tests and TypeScript passed. PGlite and separate PostgreSQL 15 connections passed through migration 005. The duplicate-job test used 20 claims, two competing holds and eight finalizations with exactly one charge on that job. A second, separately recovered job had its own single charge.

## Factuality and writing

The ten targeted hallucination probes accepted zero unsafe edits. The separate legitimate set improved from 10/12 to 11/12 after adding directional verification of tool-first wording. “Automated testing using Python” can support “Used Python to automate testing.” A stated purpose alone cannot prove completion. “Investigated failures” to “Analyzed failures” still requires review. The scripted batch accepted 32 of 60 proposals. The remaining 28 involved ambiguous comparison wording, such as comparing alternatives using Python versus comparing alternatives with Python. These cases are outside the 12-example legitimate set. General rewrite acceptance remains unverified.

The 45 cases contained 135 annotated technical requirements. All were extracted, with 75 of 75 supported positives matched and no extra positives among the annotated terms. This excludes unannotated responsibilities, eligibility and credentials. All per-entry bullet counts survived. No critical failure was detected by the limited scripted oracle. The benchmark does not prove zero hallucinations on unrestricted model output.

- An original bullet said “Worked on REST APIs using Spring Boot.” The validator now permits “Contributed to REST API development using Spring Boot.” It rejects a change to leadership or Kafka.
- The original “Developed ranking models using PyTorch” became “Built ranking models with PyTorch.” The resulting [preview](benchmarks/generated_outputs/current/05-strong.png) retains a weak opening bullet and generic summary.
- The generic summary “Highly motivated individual with a passion for excellence” remained unchanged in the scripted output. An independent, unreviewed [draft for the payments case](benchmarks/reference_outputs/01.json) opens with “Java backend developer focused on payment services.” It is an editorial example only.
- All 45 outputs retained at least one weak verb. Summary checks flagged 36. Mean duplicate skill count dropped from one to zero. Mean weak openings moved from 3.73 to 3.69. No meaningful writing gain is demonstrated.

| Match | Cases | ATS proxy | Writing proxy |
|---|---:|---:|---:|
| Strong | 15 | 92.34 | 51.78 |
| Moderate | 15 | 69.66 | 47.05 |
| Weak | 15 | 39.67 | 37.77 |

Industry examples include payments at 70.00 ATS and 46.64 writing, manufacturing at 66.67 and 44.38, healthcare at 66.67 and 44.00, and construction at 70.00 and 46.67. The dashboard breaks out all 15 domains and tenure groups. Each domain has only one profile. These numbers describe the synthetic inputs and proxy definitions, not a hiring threshold.

## Performance and documents

One entire offline pass and targeted reruns produced the following latest observations. Totals include Poppler diagnostics, not hosted storage or Gemini. The data combine reruns under varying machine load. The first observed request is not a process cold-start measurement.

| Offline path | n | Median ms | p90 ms | p95 ms |
|---|---:|---:|---:|---:|
| All | 45 | 2139.80 | 4795.37 | 5701.83 |
| One page | 33 | 2139.80 | 5524.15 | 5746.64 |
| Two pages | 12 | 2121.79 | 3016.55 | 3199.31 |
| Local optimization | 17 | 2247.98 | 4795.37 | 6320.96 |
| Scripted edits | 28 | 2114.95 | 5524.15 | 5701.83 |
| Mocked SDK through real PDF | 5 | 1061.11 | 1924.77 | 1924.77 |
| Mocked cache | 5 | 1.99 | 3.13 | 3.13 |
| Mocked timeout test | 5 | 20.06 | 42.28 | 42.28 |

Median import, normalization/report, JD extraction, matching, planning and verification were 0.67, 0.25, 3.07, 1.89, 1.21 and 0.38 ms respectively. Median PDF rendering was 1686.81 ms, PyMuPDF extraction 14.63 ms and Poppler verification 385.20 ms. One local run exceeded six seconds. Stage medians are not additive. The [mock timings](benchmarks/reports/current/mock_timings.json) include a first pass and five subsequent passes with simulated storage and SDK transport. These tests exercise one HTTP dispatch on a new accepted job and none on cache, template, restore or DOCX replay. Live provider latency and database operation latency were not measured.

All six templates produced real PDFs. Independent Poppler extraction recovered the checked fields and bullets on the final 45 outputs. PyMuPDF checked attribution, boundaries and links. The toolkit includes 15 first-page previews. Twenty-four cases still have visual advisories. Two concurrent three-page probes completed together in 2976.65 ms, with possible single-word wrapping on page three. The image-only and parallel-column probes correctly requested review. OCR accuracy remains unverified. See [stress results](benchmarks/reports/current/stress.json).

## Live gate and deployment

Zero live requests, input, output or thinking tokens, retries, rate limits and provider cost. Tokens per successful live resume are undefined. No real legacy comparison is available. The locked preflight and single-process budget guard are preparation only. The proposed ceiling is 15 requests, 60,000 input and 22,500 output tokens including thinking, concurrency one. Three paired comparisons plus three V2-only tests require prior approval, verified project capacity, current prices and a guarded live adapter. Use the lower verified limits. Do not enable production billing.

See [reproduction instructions](benchmarks/README.md) and the [release checklist](TAILOR_V2_RELEASE_CHECKLIST.md). Apply migration 005 after 001–004 in an authorized environment. Keep remote flags off, verify Redis, database ownership, staged policy and cache prewarming, and rerun recovery tests. Roll back by disabling remote dispatch, retaining the additive schema and reconciling in-flight jobs. No hosted settings or main branch changes were made.

## Implementation history

- [1083aeb](https://github.com/MohdArshad-cell/Career-Catalyst/commit/1083aeb863b3516b252f62c0a7c8fcdca3296012) Recover pre-dispatch failures under a fresh request key and verify contribution scope
- [c4a8b5e](https://github.com/MohdArshad-cell/Career-Catalyst/commit/c4a8b5e2e885f42bcb1032ffc723e43e0d029aec) Suppress absent optional fields in V2 PDF headings and education
- [a8cd0a3](https://github.com/MohdArshad-cell/Career-Catalyst/commit/a8cd0a3e58dc56ce019a6e33c8ac7c83e4bd8c0d) Validate tool-first descriptions directionally and expand recovery scenarios
- [6c781ff](https://github.com/MohdArshad-cell/Career-Catalyst/commit/6c781ff00b04fad63edec35cd2f234d42a87822e) Add a 45-case synthetic tailoring benchmark, safety probes and blind review reports
- [e3e9986](https://github.com/MohdArshad-cell/Career-Catalyst/commit/e3e9986a8bb5a7957c113fbeb4d83f23ed9e135e) Preserve verified JD abbreviations while grouping equivalent skills
- [40ae224](https://github.com/MohdArshad-cell/Career-Catalyst/commit/40ae22443ec3c4c57ed4f725cce2ac91e05afac8) Prewarm cover letter fonts and keep runtime compilation offline and writable
- [1ed5a1b](https://github.com/MohdArshad-cell/Career-Catalyst/commit/1ed5a1b4a09d4160bca17c4bcbde37feaae7df02) Publish synthetic before and after evidence, offline dashboard and blind review kit
