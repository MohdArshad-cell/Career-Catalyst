from typing import Annotated, Literal
from uuid import UUID
from pydantic import AliasGenerator, BaseModel, ConfigDict, Field, model_validator
from pydantic.alias_generators import to_camel


class TailorRequest(BaseModel):
    model_config = ConfigDict(alias_generator=AliasGenerator(validation_alias=to_camel),
                              populate_by_name=True)
    resume_text: str | None = Field(None, max_length=200_000)
    resume_id: UUID | None = None
    profile_version: int | None = Field(None, ge=1)
    layout_mode: Literal["preserve", "one_page", "two_page", "extended_cv"] = "preserve"
    original_pages: int | None = Field(default=None, ge=1, le=20)
    local_only: bool = False
    processing_consent: bool = Field(False, strict=True)
    review_only: bool = False
    regenerate_from: UUID | None = None
    job_id: UUID | None = None
    export_format: Literal["pdf", "docx"] = "pdf"
    job_description: str = Field(min_length=1, max_length=40_000)
    template_name: Literal["modern_line", "classic", "professional", "elegant",
                           "one_column", "base_template"] = "classic"

    @model_validator(mode="after")
    def validate_source(self):
        if self.regenerate_from and (self.job_id or self.review_only or self.export_format != "pdf" or self.local_only):
            raise ValueError("Regeneration requires a new AI request.")
        if not self.job_description.strip():
            raise ValueError("Enter a job description.")
        if bool((self.resume_text or "").strip()) == bool(self.resume_id):
            raise ValueError("Choose one resume from your vault or provide resume text.")
        if self.profile_version and not self.resume_id:
            raise ValueError("A profile revision requires a saved resume.")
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
