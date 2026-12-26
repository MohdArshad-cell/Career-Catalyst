from tailor_release_evaluation import evaluate
from test_tailor_matching import PROFILE


def test_evaluation_counts_unknowns_and_reports_denominators():
    result = evaluate([
        {"resume": PROFILE, "job_description": "PostgreSQL required. Kafka preferred.",
         "supported_terms": ["PostgreSQL"]},
        {"resume": "Experience\n- Unmapped bullet", "job_description": "PostgreSQL required.",
         "supported_terms": ["PostgreSQL"]},
    ])
    assert result == {"pairs": 2, "review_required": 1, "true_positive": 1,
                      "reported_support": 1, "labelled_support": 2,
                      "precision": 1.0, "recall": 0.5}
