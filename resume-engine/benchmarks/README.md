# Offline resume benchmark

Run from this directory with the resume-engine environment active. Use a clean checkout without live secrets. Install the backend requirements, Tectonic 0.15 with its template cache and Poppler's pdftotext. Windows uses Arial and the Linux image uses DejaVu Sans. The application configuration may require a dummy GOOGLE_API_KEY. No keys are needed for generation here.

```powershell
$env:GOOGLE_API_KEY = "synthetic-only"
python run_benchmark.py --mode offline --case 01-strong --version smoke
python run_benchmark.py --mode offline --version candidate
python run_benchmark.py --mode compare --version candidate --against current
python run_benchmark.py --mode report --version candidate
python stress.py
python measure_replay.py
python -m pytest test_benchmark.py
python run_benchmark.py --mode live --limit 5
```

The last command is a locked preflight. It exits without dispatching. The proposed maximum is three paired legacy and V2 comparisons and three V2-only runs, up to 15 requests. An input estimate of 4,000 per call is a planning allowance only. Enforce per-request upper bounds against verified project limits and the approved remaining totals before any future live integration. No authorization has been recorded. The in-memory budget is scoped to one process. It cannot enforce cross-process or cross-run spend. Do not use it as a production quota source.

Use a new version label for each run. The report reads all saved cases for that label, and original PDFs are reused within the label. Keep input, cache, templates and machine conditions fixed for comparisons. The archived initial and current outputs contain the same 45 cases. The 30 reserved cases outside this directory are excluded.

The runner uses the application importer, JD extraction, matching, planner, validation, edit merger, local ordering, compiler and export checks. It provides controlled edits for selected IDs, or local optimization when none survive. It never sends a prompt. It does not simulate the quality of generated prose. The original column uses the same template and unmodified structured content. The legacy column is unavailable. The JSON records provide the original and resulting resume, evidence, proposals, decisions, extracted issues, template and timing details.

Open reports/current/index.html locally. Send only blind.zip to an authorized reviewer after separate approval. Keep key.csv private from reviewers. The review kit has randomly presented content via hashed identifiers and a worksheet. The reference summaries are independent AI drafts. They are neither a gold standard nor reviewer ratings.

ATS weights are 25 mandatory coverage, 20 annotated responsibility, 15 technical evidence in bullets, 10 duration, 10 skills section, 5 industry, 5 credentials and 10 PDF checks. Writing weights are 15 summary, 20 quantified impact, 15 relevance, 10 technical coverage, 10 length, 10 opening verbs, 10 collaboration and progression, and 10 formatting. Inspect evaluate.py and each component breakdown. These are transparent proxies. The employer, qualification and achievement checks run separately. The oracle allows only a narrow range of scripted rewrites. New live output would need independent claim review. The scores should not be used for hiring decisions.

stress.py writes separate synthetic scan, column and extended-document probes under current. measure_replay.py prints JSON for one first pass and five further runs with simulated HTTP and storage. Timings are milliseconds, with nearest-rank p90 and p95. Repeated local timing includes Poppler diagnostics. Database and provider times are unavailable in that path.
