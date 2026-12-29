"""LinkedIn Profile Optimization Service."""
from app.services import ai_gateway
from app.services.shared import load_prompt
from pydantic import BaseModel
from typing import List

class ExperienceBullet(BaseModel):
    company: str
    bullets: List[str]

class ProjectBullet(BaseModel):
    project_name: str
    bullets: List[str]

class TrajectoryAnalysis(BaseModel):
    current_perception: str
    optimized_positioning: str

class NetworkingStrategy(BaseModel):
    networking_targets: List[str]
    connection_script: str

class LinkedInResponse(BaseModel):
    trajectory_analysis: TrajectoryAnalysis
    headline: str
    about_section: str
    experience_bullets: List[ExperienceBullet]
    project_bullets: List[ProjectBullet]
    top_skills: List[str]
    featured_section: List[str]
    creator_mode_hashtags: List[str]
    networking_strategy: NetworkingStrategy
    content_ideas: List[str]
    banner_prompt: str

def execute_linkedin_chain(linkedin_content: str, tone: str = "Professional", model: str = None, target_role: str = "", *, owner: str) -> dict:
    if not linkedin_content.strip():
        raise ValueError("LinkedIn content is required.")
    
    # Truncate content to avoid exceeding context limits for large PDFs
    truncated_linkedin = linkedin_content[:15000]
    
    prompt_template = load_prompt("linkedin_optimizer", "prompt_linkedin.txt")
    prompt = prompt_template \
        .replace('{linkedin_content}', truncated_linkedin) \
        .replace('{tone}', tone) \
        .replace('{target_role}', target_role if target_role else "Infer best trajectory based on current experience")

    return ai_gateway.generate(
        service="linkedin", payload=prompt, owner_id=owner,
        response_schema=LinkedInResponse, model_hint=model).data.model_dump()
