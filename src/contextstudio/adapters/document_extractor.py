import asyncio
import io
from pathlib import Path

from pypdf import PdfReader

from contextstudio.domain.exceptions import UnsupportedMediaTypeError

_ALLOWED_EXTENSIONS = {".pdf", ".txt", ".md"}


class PypdfTextExtractorAdapter:
    """CPU-bound PDF/TXT/MD text extractor isolated via asyncio.to_thread."""

    @staticmethod
    def _chunk_text(text: str, chunk_size: int, chunk_overlap: int) -> list[str]:
        cleaned = " ".join(text.split())
        if not cleaned:
            return []
        if len(cleaned) <= chunk_size:
            return [cleaned]

        chunks: list[str] = []
        step = max(1, chunk_size - chunk_overlap)
        for start in range(0, len(cleaned), step):
            segment = cleaned[start : start + chunk_size].strip()
            if segment:
                chunks.append(segment)
            if start + chunk_size >= len(cleaned):
                break
        return chunks

    def _extract_sync(
        self, data: bytes, filename: str, chunk_size: int, chunk_overlap: int
    ) -> list[str]:
        ext = Path(filename).suffix.lower()
        if ext not in _ALLOWED_EXTENSIONS:
            allowed_extensions_str = {", ".join(sorted(_ALLOWED_EXTENSIONS))}
            raise UnsupportedMediaTypeError(
                f"Unsupported file extension '{ext}'. Allowed: {allowed_extensions_str}"
            )

        if ext == ".pdf":
            reader = PdfReader(io.BytesIO(data))
            pages = [page.extract_text() or "" for page in reader.pages]
            raw_text = "\n".join(pages)
        else:
            raw_text = data.decode("utf-8", errors="replace")

        return self._chunk_text(raw_text, chunk_size, chunk_overlap)

    async def extract_and_chunk(
        self, data: bytes, filename: str, chunk_size: int = 1000, chunk_overlap: int = 150
    ) -> list[str]:
        return await asyncio.to_thread(
            self._extract_sync, data, filename, chunk_size, chunk_overlap
        )
