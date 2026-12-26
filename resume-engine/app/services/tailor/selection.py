"""Rank versions within a caller-confirmed candidate scope and reject ambiguous ties."""
from .matching import match_requirements, rank
from .contracts import SourceFact
from .profile import get_profile


def identity(profile):
    person = (profile.get("resume") or {}).get("personal_info") or {}
    name = (person.get("fullName") or "").strip().casefold()
    email = (person.get("email") or "").strip().casefold()
    return (name, email) if name and email else None


def select_profile(database, owner, scope, requirements):
    if not scope:
        raise ValueError("Choose a saved resume. The Vault has no verified candidate grouping.")
    profiles = [get_profile(database, owner, str(resume_id)) for resume_id in scope]
    identities = {identity(profile) for profile in profiles}
    if None in identities or len(identities) != 1 or any(profile["warnings"] for profile in profiles):
        raise ValueError("Choose a saved resume. Candidate identity or profile evidence needs confirmation.")
    scores = [(rank(match_requirements(requirements, [
        SourceFact.model_validate(fact) for fact in profile["facts"]
    ], profile["resume"].get("experience"))), profile) for profile in profiles]
    high_score = max(score for score, _ in scores)
    winners = [profile for score, profile in scores if score == high_score]
    if len(winners) != 1:
        raise ValueError("Several resume versions match equally. Choose a version to continue.")
    return winners[0], "This version has the strongest verified evidence for the job requirements."
