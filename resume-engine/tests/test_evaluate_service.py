from app.services.evaluate_service import execute_evaluate_chain

def test_evaluate_chain_scoring(mocker):
    mocker.patch("app.services.evaluate_service.get_redis_client", return_value=None)
    # 1. Mock the API call to return a deterministic AI evaluation
    mocked_ai_response = {
        "hard_skills_evaluation": [
            {"skill_name": "Python", "is_found": True},
            {"skill_name": "React", "is_found": True},
            {"skill_name": "Docker", "is_found": False},
            {"skill_name": "AWS", "is_found": True}
        ], # 3/4 = 75%
        "soft_skills_evaluation": [
            {"skill_name": "Agile", "is_found": True},
            {"skill_name": "Mentorship", "is_found": False}
        ], # 1/2 = 50%
        "red_flags": [],
        "constructive_roasts": [],
        "metrics_score": 80, "brevity_score": 70, "action_verbs_score": 70
    }

    mocker.patch(
        "app.services.evaluate_service.call_llm_structured",
        return_value=mocked_ai_response
    )

    # Run the chain (the inputs don't matter because we mocked the API)
    result = execute_evaluate_chain("dummy resume", "dummy jd")

    assert result["dimension_scores"]["keyword_match"] == 69
    # 60% skill coverage, plus the three independent writing dimensions.
    assert result["score"] == 71
    assert "Docker" in result["missing_keywords"]
    assert "Mentorship" in result["missing_keywords"]

def test_evaluate_chain_zero_division(mocker):
    mocker.patch("app.services.evaluate_service.get_redis_client", return_value=None)
    # 2. Test edge case where AI finds no skills to evaluate (Empty arrays)
    mocked_ai_response = {
        "hard_skills_evaluation": [],
        "soft_skills_evaluation": [],
        "red_flags": [],
        "constructive_roasts": []
    }

    mocker.patch(
        "app.services.evaluate_service.call_llm_structured",
        return_value=mocked_ai_response
    )

    # Run the chain
    result = execute_evaluate_chain("dummy resume", "dummy jd")

    assert result["score"] is None
    assert result["dimension_scores"]["keyword_match"] is None


def test_cache_key_includes_full_material_and_model():
    from app.services.evaluate_service import _hash_eval
    prefix = "a" * 500
    assert _hash_eval(prefix + "x", "JD") != _hash_eval(prefix + "y", "JD")
    assert _hash_eval("CV", prefix + "x") != _hash_eval("CV", prefix + "y")
    assert _hash_eval("CV", "JD", "a") != _hash_eval("CV", "JD", "b")
