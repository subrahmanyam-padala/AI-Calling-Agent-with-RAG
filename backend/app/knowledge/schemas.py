from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class IngestResult(BaseModel):
    document_id: UUID
    filename: str
    content_type: str
    content_sha256: str
    created_at: datetime
    chunk_count: int
    duplicate: bool


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    question: str = Field(min_length=3, max_length=400, pattern=r"^[^\x00-\x1F\x7F]+$")


class RetrievalQuery(Question):
    top_k: int = Field(default=5, ge=1, le=20)


class SourceReference(BaseModel):
    document_id: UUID
    filename: str
    chunk_id: UUID
    page: int | None


class SearchHit(SourceReference):
    content: str
    similarity: float


class RetrievalResult(BaseModel):
    matches: list[SearchHit]


class Citation(SourceReference):
    excerpt: str


class Answer(BaseModel):
    status: Literal["answered", "insufficient_evidence"]
    answer: str
    citations: list[Citation] = Field(default_factory=list)
