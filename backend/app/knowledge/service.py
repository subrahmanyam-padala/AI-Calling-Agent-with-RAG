from collections import OrderedDict
from hashlib import sha256
from math import isfinite
from threading import Lock
from uuid import UUID

from sqlalchemy import func, literal_column, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from backend.app.core.config import Settings
from backend.app.core.errors import ApiError
from backend.app.core.llm import GeminiLlm, LlmError, StructuredLlm
from backend.app.db.models import KnowledgeChunk, KnowledgeDocument
from backend.app.knowledge.documents import extract_sections, split_sections, upload_metadata
from backend.app.knowledge.embeddings import EMBEDDING_DIMENSIONS, BgeEmbeddings, Embeddings
from backend.app.knowledge.evidence import canonical_query, rank_evidence, search_terms, select_evidence
from backend.app.knowledge.schemas import Answer, Citation, IngestResult, SearchHit

_FALLBACK = "I do not have enough information in the business documents to answer that."


class KnowledgeService:
    def __init__(
        self, settings: Settings, embeddings: Embeddings, llm: StructuredLlm | None = None
    ) -> None:
        self._settings = settings
        self._embeddings = embeddings
        self._llm = llm
        self._excerpt_vectors: OrderedDict[bytes, list[float]] = OrderedDict()
        self._excerpt_lock = Lock()

    def _embed_excerpts(self, excerpts: list[str]) -> list[list[float]]:
        # Cache only vectors for retrieved document text. Every request still
        # searches the current index and validates its own citations.
        keys = [sha256(text.encode()).digest() for text in excerpts]
        with self._excerpt_lock:
            cached = {key: self._excerpt_vectors[key] for key in keys if key in self._excerpt_vectors}
            for key in cached:
                self._excerpt_vectors.move_to_end(key)
        missing = {key: text for key, text in zip(keys, excerpts, strict=True) if key not in cached}
        if missing:
            vectors = self._embeddings.passages(list(missing.values()))
            for vector in vectors:
                _validate_vector(vector)
            fresh = dict(zip(missing, vectors, strict=True))
            cached.update(fresh)
            with self._excerpt_lock:
                self._excerpt_vectors.update(fresh)
                while len(self._excerpt_vectors) > 128:
                    self._excerpt_vectors.popitem(last=False)
        return [cached[key] for key in keys]

    def ingest(self, session: Session, filename: str, data: bytes) -> IngestResult:
        filename, content_type = upload_metadata(filename, data)
        digest = sha256(data).hexdigest()
        with session.begin():
            document = session.scalar(select(KnowledgeDocument).where(KnowledgeDocument.content_sha256 == digest))
            if document is not None:
                count = _chunk_count(session, document.id)
                if count:
                    return _ingest_result(document, count, duplicate=True)

        sections = extract_sections(data, content_type)
        chunks = split_sections(sections, self._settings.rag_chunk_size, self._settings.rag_chunk_overlap)
        vectors = self._embeddings.passages([chunk.text for chunk in chunks])
        if len(vectors) != len(chunks):
            raise ApiError(503, "invalid_embedding", "The embedding model did not index every chunk.")
        for vector in vectors:
            _validate_vector(vector)

        with session.begin():
            session.execute(
                insert(KnowledgeDocument)
                .values(filename=filename, content_type=content_type, content_sha256=digest)
                .on_conflict_do_nothing(index_elements=[KnowledgeDocument.content_sha256])
            )
            document = session.execute(
                select(KnowledgeDocument).where(KnowledgeDocument.content_sha256 == digest).with_for_update()
            ).scalar_one()
            count = _chunk_count(session, document.id)
            if count:
                return _ingest_result(document, count, duplicate=True)

            session.add_all([
                KnowledgeChunk(document_id=document.id, ordinal=ordinal, page=chunk.page,
                               content=chunk.text, embedding=vector)
                for ordinal, (chunk, vector) in enumerate(zip(chunks, vectors, strict=True))
            ])
            return _ingest_result(document, len(chunks), duplicate=False)

    @staticmethod
    def has_content(session: Session) -> bool:
        with session.begin():
            return session.scalar(select(KnowledgeChunk.id).limit(1)) is not None

    def retrieve(self, session: Session, question: str, top_k: int) -> list[SearchHit]:
        if not self.has_content(session):
            return []
        vector = self._embeddings.query(canonical_query(question))
        _validate_vector(vector)
        return self._search(session, question, vector, top_k)

    def answer(self, session: Session, question: str) -> Answer:
        if not self.has_content(session):
            return Answer(status="insufficient_evidence", answer=_FALLBACK)
        vector = self._embeddings.query(canonical_query(question))
        _validate_vector(vector)
        matches = self._search(session, question, vector, 12)
        candidates = rank_evidence(question, vector, matches, self._embed_excerpts, self._settings.rag_min_similarity)
        try:
            selected = select_evidence(question, candidates, self._llm)
        except LlmError as exc:
            raise ApiError(503, "generation_unavailable", "The answer provider could not complete the request.") from exc

        if not selected:
            return Answer(status="insufficient_evidence", answer=_FALLBACK)
        citations = [
            Citation(
                document_id=item.source.document_id, filename=item.source.filename,
                chunk_id=item.source.chunk_id, page=item.source.page, excerpt=item.excerpt,
            )
            for item in selected
        ]
        return Answer(status="answered", answer=" ".join(item.excerpt for item in citations), citations=citations)

    @staticmethod
    def _search(session: Session, question: str, vector: list[float], top_k: int) -> list[SearchHit]:
        distance = KnowledgeChunk.embedding.cosine_distance(vector)
        fields = (
            select(KnowledgeChunk.id, KnowledgeChunk.content, KnowledgeChunk.page,
                   KnowledgeDocument.id, KnowledgeDocument.filename, distance)
            .join(KnowledgeDocument, KnowledgeChunk.document_id == KnowledgeDocument.id)
        )
        nearest = (
            fields
            .order_by(distance, KnowledgeDocument.id, KnowledgeChunk.ordinal)
            .limit(max(top_k, 12))
        )
        terms = sorted(search_terms(question))[:20]
        with session.begin():
            semantic = session.execute(nearest).all()
            lexical = []
            if terms:
                english = literal_column("'english'::regconfig")
                tsvector = func.to_tsvector(english, KnowledgeChunk.content)
                query = func.websearch_to_tsquery(english, " OR ".join(terms))
                by_term = (
                    fields.where(tsvector.bool_op("@@")(query))
                    .order_by(func.ts_rank_cd(tsvector, query).desc(), distance, KnowledgeChunk.id)
                    .limit(12)
                )
                lexical = session.execute(by_term).all()
        # A bounded lexical bonus breaks close semantic ties and keeps rare terms in the candidate pool.
        bonuses = {row[0]: 0.03 / (1 + index / 4) for index, row in enumerate(lexical)}
        pooled = {row[0]: row for row in [*semantic, *lexical]}
        ranked = sorted(pooled.values(), key=lambda row: (row[5] - bonuses.get(row[0], 0), row[0]))
        return [
            SearchHit(chunk_id=chunk_id, content=content, page=page, document_id=document_id, filename=filename,
                      similarity=max(-1.0, min(1.0, 1.0 - value)))
            for chunk_id, content, page, document_id, filename, value in ranked[:top_k]
        ]


def make_knowledge_service(
    settings: Settings, embeddings: Embeddings | None = None, llm: StructuredLlm | None = None
) -> KnowledgeService:
    if settings.rag_answer_provider != "gemini":
        llm = None
    elif llm is None and settings.gemini_api_key:
        llm = GeminiLlm(settings.gemini_api_key.get_secret_value(), settings.gemini_model)
    return KnowledgeService(settings, embeddings or BgeEmbeddings(settings.rag_model_cache), llm)


def _validate_vector(vector: list[float]) -> None:
    if len(vector) != EMBEDDING_DIMENSIONS or not all(isfinite(value) for value in vector) or not any(vector):
        raise ApiError(503, "invalid_embedding", "The embedding model returned an unusable vector.")


def _chunk_count(session: Session, document_id: UUID) -> int:
    return session.execute(
        select(func.count()).select_from(KnowledgeChunk).where(KnowledgeChunk.document_id == document_id)
    ).scalar_one()


def _ingest_result(document: KnowledgeDocument, count: int, *, duplicate: bool) -> IngestResult:
    return IngestResult(
        document_id=document.id, filename=document.filename, content_type=document.content_type,
        content_sha256=document.content_sha256, created_at=document.created_at, chunk_count=count, duplicate=duplicate,
    )
