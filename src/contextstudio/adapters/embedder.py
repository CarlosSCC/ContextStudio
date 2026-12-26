import asyncio
import hashlib
import math
import re

import httpx

from contextstudio.config import EmbeddingsConfig

_TOKEN_PATTERN = re.compile(r"[a-zA-Z0-9_]+")


class AsyncBatchEmbedderAdapter:
    """Parallel async embedder suports local deterministic embeddings or OpenAI-compatible APIs."""

    def __init__(
        self, config: EmbeddingsConfig, batch_size: int = 32, max_concurrency: int = 4
    ) -> None:
        self._provider = config.provider
        self._model_name = config.model_name
        self._dimensions = config.dimensions
        self._api_base_url = config.api_base_url.rstrip("/")
        self._api_key = config.api_key
        self._batch_size = batch_size
        self._semaphore = asyncio.Semaphore(max_concurrency)

    @property
    def model_name(self) -> str:
        return self._model_name

    @property
    def dimensions(self) -> int:
        return self._dimensions

    def _embed_local_hash_sync(self, texts: list[str]) -> list[list[float]]:
        """Lightweight L2-normalized feature-hashing embedder for zero-dependency local runs."""
        vectors: list[list[float]] = []
        dims = self._dimensions
        for text in texts:
            vec = [0.0] * dims
            tokens = _TOKEN_PATTERN.findall(text.lower())
            for token in tokens:
                digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
                bucket = int.from_bytes(digest[:4], "little") % dims
                sign = 1.0 if (digest[4] & 1) == 0 else -1.0
                vec[bucket] += sign

            norm = math.sqrt(sum(v * v for v in vec))
            if norm > 0.0:
                vec = [v / norm for v in vec]
            vectors.append(vec)
        return vectors

    async def _embed_http_batch(
        self, client: httpx.AsyncClient, batch: list[str]
    ) -> list[list[float]]:
        async with self._semaphore:
            headers = {"Content-Type": "application/json"}
            if self._api_key:
                headers["Authorization"] = f"Bearer {self._api_key}"
            resp = await client.post(
                f"{self._api_base_url}/embeddings",
                headers=headers,
                json={"model": self._model_name, "input": batch},
            )
            resp.raise_for_status()
            payload = resp.json()
            sorted_items = sorted(payload["data"], key=lambda item: int(item["index"]))
            return [[float(val) for val in item["embedding"]] for item in sorted_items]

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []

        if self._provider == "local":
            return await asyncio.to_thread(self._embed_local_hash_sync, texts)

        batches = [texts[i : i + self._batch_size] for i in range(0, len(texts), self._batch_size)]
        async with httpx.AsyncClient(timeout=30.0) as client:
            tasks = [self._embed_http_batch(client, batch) for batch in batches]
            batch_results = await asyncio.gather(*tasks)

        flattened: list[list[float]] = []
        for group in batch_results:
            flattened.extend(group)
        return flattened
