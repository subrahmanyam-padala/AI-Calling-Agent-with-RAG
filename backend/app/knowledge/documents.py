import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from io import BytesIO
from pathlib import PurePosixPath

from langchain_text_splitters import RecursiveCharacterTextSplitter
from pypdf import PdfReader, apply_configuration
from pypdf.errors import LimitReachedError, PyPdfError

from backend.app.core.errors import ApiError

MAX_UPLOAD_BYTES = 5 * 1024 * 1024
MAX_PDF_PAGES = 50
MAX_TEXT_CHARS = 200_000
MAX_CHUNKS = 500
CONTENT_TYPES = {".pdf": "application/pdf", ".txt": "text/plain", ".md": "text/markdown"}


@dataclass(frozen=True)
class TextSection:
    page: int | None
    text: str


def upload_metadata(raw_filename: str, data: bytes) -> tuple[str, str]:
    if not data:
        raise ApiError(422, "empty_document", "Upload a document with text content.")
    if len(data) > MAX_UPLOAD_BYTES:
        raise ApiError(413, "document_too_large", "Upload a document no larger than 5 MiB.")
    filename = PurePosixPath(raw_filename.replace("\\", "/")).name.strip()
    if not filename or len(filename) > 255 or any(not char.isprintable() for char in filename):
        raise ApiError(422, "invalid_filename", "Provide a valid document file name.")
    content_type = CONTENT_TYPES.get(PurePosixPath(filename).suffix.lower())
    if content_type is None:
        raise ApiError(415, "unsupported_document", "Upload a PDF, TXT, or Markdown (.md) file.")
    return filename, content_type


def normalize_text(text: str) -> str:
    text = unicodedata.normalize("NFC", text).replace("\r\n", "\n").replace("\r", "\n")
    text = "".join(char for char in text if char in "\n\t" or char.isprintable())
    text = re.sub(r"[^\S\n]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def extract_sections(data: bytes, content_type: str) -> list[TextSection]:
    if content_type == "application/pdf":
        if not data.startswith(b"%PDF-"):
            raise ApiError(422, "invalid_pdf", "Upload a file with a valid PDF header.")
        try:
            with apply_configuration(stream_decoding_work_maximum_length=16 * 1024 * 1024):
                reader = PdfReader(BytesIO(data))
                if reader.is_encrypted:
                    raise ApiError(422, "encrypted_document", "Upload a PDF without encryption.")
                if len(reader.pages) > MAX_PDF_PAGES:
                    raise ApiError(413, "document_too_large", "Upload a PDF of no more than 50 pages.")
                sections = _normalize_sections(
                    TextSection(number, page.extract_text() or "") for number, page in enumerate(reader.pages, start=1)
                )
        except LimitReachedError as exc:
            raise ApiError(413, "document_too_large", "The PDF exceeded the text extraction limits.") from exc
        except (PyPdfError, ValueError, RecursionError, IndexError, KeyError, TypeError) as exc:
            raise ApiError(422, "invalid_pdf", "Text could not be extracted from the PDF.") from exc
    else:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise ApiError(422, "invalid_encoding", "Upload TXT and Markdown files encoded as UTF-8.") from exc
        sections = _normalize_sections([TextSection(None, text)])

    if not sections:
        raise ApiError(422, "no_extractable_text", "The document has no extractable text.")
    return sections


def _normalize_sections(raw_sections: Iterable[TextSection]) -> list[TextSection]:
    sections = []
    total = 0
    for section in raw_sections:
        text = normalize_text(section.text)
        if text:
            total += len(text)
            if total > MAX_TEXT_CHARS:
                raise ApiError(413, "document_too_large", "The document contains too much extractable text.")
            sections.append(TextSection(section.page, text))
    return sections


def split_sections(sections: list[TextSection], chunk_size: int, overlap: int) -> list[TextSection]:
    splitter = RecursiveCharacterTextSplitter(chunk_size=chunk_size, chunk_overlap=overlap)
    chunks = []
    for section in sections:
        chunks.extend(TextSection(section.page, text) for text in splitter.split_text(section.text))
        if len(chunks) > MAX_CHUNKS:
            raise ApiError(413, "too_many_chunks", "Upload a shorter document or use a larger chunk size.")
    return chunks
