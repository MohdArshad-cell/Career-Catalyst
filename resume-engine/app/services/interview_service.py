"""
Interview Prep Service — Career Catalyst Resume Engine.
Generates tailored interview questions with model answers in a single LLM call.
"""
from app.services import ai_gateway
from app.services.shared import load_prompt
from pydantic import BaseModel, field_validator
from typing import List

class InterviewAnalysis(BaseModel):
    core_objective: str
    top_hard_skills: List[str]
    top_soft_skills: List[str]

class InterviewQuestion(BaseModel):
    category: str
    question: str
    answer: str
    follow_up: str

class InterviewResponse(BaseModel):
    analysis: InterviewAnalysis
    questions: List[InterviewQuestion]

    @field_validator("questions")
    @classmethod
    def usable_questions(cls, questions):
        usable = [q for q in questions if q.question.strip() and q.answer.strip()]
        if not usable:
            raise ValueError("Missing interview questions or answers.")
        return usable

# ==========================================
# CORE EXECUTION CHAIN
# ==========================================
def execute_interview_chain(job_description: str, resume_text: str = "", interview_round: str = "Technical Deep Dive", model: str = None, *, owner: str) -> dict:
    """
    Executes a single-pass AI chain to analyze a JD + Resume and generate
    10 rigorous interview questions with model answers and follow-ups.
    """
    if not job_description or not job_description.strip():
        raise ValueError("Job description is empty.")

    prompt_template = load_prompt("interview_prep", "prompt_interview.txt")
    prompt = prompt_template \
        .replace('{job_description}', job_description) \
        .replace('{resume_text}', resume_text if resume_text else "None provided") \
        .replace('{interview_round}', interview_round)

    return ai_gateway.generate(
        service="interview", payload=prompt, owner_id=owner,
        response_schema=InterviewResponse, model_hint=model).data.model_dump()
