from typing import Annotated

from fastapi import APIRouter, Depends, File, Request, Response, UploadFile

from backend.app.core.errors import ErrorResponse
from backend.app.db.session import DatabaseSession
from backend.app.knowledge.documents import MAX_UPLOAD_BYTES
from backend.app.knowledge.schemas import Answer, IngestResult, Question, RetrievalQuery, RetrievalResult
from backend.app.knowledge.service import KnowledgeService

router = APIRouter(prefix="/knowledge", tags=["knowledge"])


def get_knowledge_service(request: Request) -> KnowledgeService:
    return request.app.state.knowledge


Knowledge = Annotated[KnowledgeService, Depends(get_knowledge_service)]


@router.post(
    "/documents",
    status_code=201,
    responses={200: {"model": IngestResult}, 413: {"model": ErrorResponse}, 415: {"model": ErrorResponse}},
)
def ingest_document(
    file: Annotated[UploadFile, File()], db: DatabaseSession, knowledge: Knowledge, response: Response
) -> IngestResult:
    result = knowledge.ingest(db, file.filename or "", file.file.read(MAX_UPLOAD_BYTES + 1))
    if result.duplicate:
        response.status_code = 200
    return result


@router.post("/retrieve")
def retrieve(payload: RetrievalQuery, db: DatabaseSession, knowledge: Knowledge) -> RetrievalResult:
    return RetrievalResult(matches=knowledge.retrieve(db, payload.question, payload.top_k))


@router.post("/answer")
def answer(payload: Question, db: DatabaseSession, knowledge: Knowledge) -> Answer:
    return knowledge.answer(db, payload.question)
