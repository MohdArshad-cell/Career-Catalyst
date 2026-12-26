"""V2 contracts. The legacy route validates its own payload when the flag is off."""
from typing import Annotated, Literal
from uuid import UUID
from pydantic import AliasGenerator, BaseModel, ConfigDict, Field, model_validator
from pydantic.alias_generators import to_camel


class LocalRequest(BaseModel):
    model_config = ConfigDict(alias_generator=AliasGenerator(validation_alias=to_camel),
                              populate_by_name=True)
    resume_text: str | None = Field(None, max_length=200_000)
    resume_id: UUID | None = None
    profile_version: int | None = Field(None, ge=1)
    selection_mode: Literal["explicit", "auto"] = "explicit"
    layout_mode: Literal["preserve", "one_page", "two_page", "extended_cv"] = "preserve"
    original_pages: int | None = Field(default=None, ge=1, le=20)
    local_only: bool = False
    processing_consent: bool = Field(False, strict=True)
    review_only: bool = False
    restore_edit_ids: list[str] = Field(default_factory=list, max_length=33)
    export_format: Literal["pdf", "docx"] = "pdf"
    candidate_scope: list[UUID] | None = Field(None, min_length=2, max_length=12)
    job_description: str = Field(min_length=1, max_length=40_000)
    template_name: Literal["modern_line", "classic", "professional", "elegant",
                           "one_column", "base_template"] = "modern_line"

    @model_validator(mode="after")
    def validate_source(self):
        if self.restore_edit_ids and not self.review_only:
            raise ValueError("Restoring edits requires an existing verified rewrite.")
        if not self.job_description.strip():
            raise ValueError("Enter a job description.")
        sources = (bool((self.resume_text or "").strip()), self.resume_id is not None,
                   self.selection_mode == "auto")
        if sum(sources) != 1:
            raise ValueError("Choose exactly one resume source.")
        if self.profile_version is not None and self.resume_id is None:
            raise ValueError("A profile revision requires a saved resume ID.")
        if self.candidate_scope is not None and (self.selection_mode != "auto" or
                len(set(self.candidate_scope)) != len(self.candidate_scope)):
            raise ValueError("Automatic selection requires distinct resume IDs for one candidate.")
        return self


Identifier = Annotated[str, Field(pattern=r"^[a-zA-Z][a-zA-Z0-9_.-]{0,95}$", strict=True)]


class SourceFact(BaseModel):
    id: Identifier
    parent_id: Identifier | None = None
    text: str
    source_path: str
    resume_path: str | None = None
    start: int | None = None
    end: int | None = None
    kind: Literal["unclassified", "contact", "summary", "skill", "role", "project",
                  "bullet", "practice", "custom", "credential"] = "unclassified"
    text_value: str | None = None
    dates: list[str] = Field(default_factory=list)
    metrics: list[str] = Field(default_factory=list)
    ownership_verb: str | None = None


class Requirement(BaseModel):
    id: Identifier
    term: str
    excerpt: str
    alternatives: list[str] = Field(default_factory=list)
    context: str | None = None
    minimum_months: int | None = None
    maximum_months: int | None = None
    duration_scope: list[list[str]] = Field(default_factory=list)
    category: Literal["qualification", "responsibility", "seniority", "education", "certification", "eligibility"] = "qualification"
    priority: Literal["required", "preferred", "unclear", "eligibility"]


class ProposedEdit(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    id: Identifier
    parent_id: Identifier
    evidence_ids: list[Identifier] = Field(min_length=1, max_length=12)
    text: str = Field(min_length=1, max_length=1200)


class VerifiedEdit(ProposedEdit):
    original: str



class Match(BaseModel):
    requirement: Requirement
    status: Literal["explicit", "equivalent", "partial", "absent", "uncertain"]
    source_id: Identifier | None = None
    phrase: str | None = None
    source_text: str | None = None
    verified_months: int | None = None


class EvidenceReport(BaseModel):
    requirements: list[Match]
    job_title: str | None = None
    known_employment_months: int = 0
    domains: list[str] = Field(default_factory=list)
    required_total: int
    supported_by_profile: int
    preferred_total: int = 0
    preferred_supported: int = 0
    visible_before: int | None = None
    visible_after: int | None = None
    formatting_warnings: list[str] = Field(default_factory=list)
    pdf_text_check: Literal["pending", "passed", "review_required"] = "pending"


class TailorResult(BaseModel):
    mode: Literal["local", "review_required"]
    charged_credits: Literal[0] = 0
    report: EvidenceReport | None = None
    warnings: list[str] = Field(default_factory=list)
    review_fields: list[SourceFact] = Field(default_factory=list)
    latex_code: str = ""
    pdf_base64: str = ""
    docx_base64: str = ""
    resume_id: str | None = None
    profile_version: int | None = None
    selection_reason: str | None = None
    fallback_reason: str | None = None
    restored: dict[str, str] = Field(default_factory=dict)
    changes: list[str] = Field(default_factory=list)
