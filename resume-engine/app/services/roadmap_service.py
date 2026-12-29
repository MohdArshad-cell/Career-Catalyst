"""Career Roadmap Generation Service."""
from app.services import ai_gateway
from app.services.shared import load_prompt
from pydantic import BaseModel
from typing import List

class Blindspot(BaseModel):
    risk: str
    mitigation: str

class Competency(BaseModel):
    skill: str
    current_level: str
    required_level: str
    gap_analysis: str

class PortfolioProject(BaseModel):
    name: str
    description: str
    tech_stack: List[str]
    business_value: str

class Milestone(BaseModel):
    timeframe: str
    focus: str
    action_items: List[str]
    success_kpis: List[str]

class Resource(BaseModel):
    title: str
    type: str
    reason: str

class RoadmapResponse(BaseModel):
    current_assessment: str
    blindspots: List[Blindspot]
    competency_matrix: List[Competency]
    portfolio_projects: List[PortfolioProject]
    milestones: List[Milestone]
    recommended_resources: List[Resource]

def execute_roadmap_chain(resume_text: str, target_goal: str, timeframe: str = "12 Months", model: str = None, *, owner: str) -> dict:
    if not resume_text.strip() or not target_goal.strip():
        raise ValueError("Both resume and target goal are required.")
    
    # Truncate content to avoid exceeding context limits for large PDFs
    truncated_resume = resume_text[:15000]
    
    prompt_template = load_prompt("career_roadmap", "prompt_roadmap.txt")
    prompt = prompt_template \
        .replace('{resume_text}', truncated_resume) \
        .replace('{target_goal}', target_goal) \
        .replace('{timeframe}', timeframe)

    return ai_gateway.generate(
        service="roadmap", payload=prompt, owner_id=owner,
        response_schema=RoadmapResponse, model_hint=model).data.model_dump()
