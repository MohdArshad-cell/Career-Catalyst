# Resume Tailor V2 release checklist

**No-go for paid production.** Keep remote generation and production billing disabled.

## Verified locally

- [x] Feature branch starts at 9fc8c6b. Legacy tailoring and the 30 reserved full cases were left alone.
- [x] Apply migrations 001 through 005 in disposable databases. Exercise competing holds, top-up retry, stale leases, failed validation, checkpoint recovery, completed results, expiry and duplicate billing.
- [x] Test V2, legacy regression and benchmark cases in a container without network access. Confirm all six templates work offline.
- [x] Check the 45 synthetic cases with PyMuPDF and Poppler, plus separate three-page, column and scan probes.
- [x] Check four frontend tests, TypeScript, the offline dashboard and the synthetic reviewer archive.
- [x] Verify the live preflight refuses provider dispatch.

## Before any authorized staging use

- [ ] Back up the authorized database and verify base tables, grants and migration history. Apply only outstanding migrations in order. Stage migration 005 before the updated worker. Avoid mixed versions during recovery testing.
- [ ] Validate privacy, deletion, regional processing, consent, retention and the reconciliation schedule. Check whether legacy unclassified failures can be resolved using authoritative records.
- [ ] Verify the provider's actual limits, model, price and project isolation. Obtain explicit budget approval. Connect an audited live runner with durable accounting, immutable fixture identity checks, actual token reconciliation and guarded legacy calls before enabling any benchmark dispatch.
- [ ] Rerun duplicate and network failure tests against that deployment. Confirm explicit retry keys rotate only for eligible failures and post-dispatch uncertainty never creates another generation.
- [ ] Inspect the actual long CVs, Unicode fonts, OCR workflow, links and flagged page wraps. Confirm production image resources, cold and warm load behavior.

## Before production

- [ ] Freeze the rubric, obtain independent recruiter reviews of representative references and outputs, and evaluate the untouched held-out set once.
- [ ] Compare identical inputs across original, legacy and V2. Demonstrate improved writing, factual fidelity and lower real usage. Investigate all adverse changes and resolve the remaining weak summaries and verbs.
- [ ] Verify live median ≤6 seconds, p95 ≤12 seconds and hosted cache ≤1 second. Require zero critical fabricated claims, lost achievements and duplicate charges.
- [ ] Obtain release, privacy and billing approval. These checks do not authorize production AI.

## Rollback

Disable remote dispatch first. Let in-flight jobs reconcile and preserve unexpired verified checkpoints. Disable V2 if necessary. Restore the preceding application image with the additive migration in place. Keep local-only requests out of the legacy paid path. Do not clear the job, idempotency or billing tables to force a retry.
