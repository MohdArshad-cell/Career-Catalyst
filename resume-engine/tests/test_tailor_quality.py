from tailor_quality import cases, evaluate


def test_development_ground_truth():
    rows = cases()
    assert len(rows) == len({row["id"] for row in rows}) == 70
    assert all(row["split"] == "development" for row in rows)
    assert all(item in row["resume"] for row in rows for values in row["evidence"].values() for item in values)
    result = evaluate(rows)
    for key in ("changed_metric_accepted", "false_ownership_accepted", "cross_parent_accepted",
                "invented_summary_accepted", "review"):
        assert result[key] == 0
    assert result["bullet_counts_preserved"] == len(rows)
    assert result["qualified_correct"] >= .90 * result["qualified_expected"]
    assert result["correct_support"] >= .95 * result["found_support"]
    assert result["legitimate_accepted"] >= .90 * len(rows)
