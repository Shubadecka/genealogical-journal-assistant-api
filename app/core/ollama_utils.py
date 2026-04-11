"""Centralized Ollama API client."""

import base64
import logging

import httpx

from app.core.config import settings

logger = logging.getLogger("ollama")

_OCR_PROMPT = (
    "Transcribe all text visible in this image exactly as written. "
    "Output only the transcribed text with no commentary."
)


class OllamaClient:
    """Async client for the local Ollama instance.

    All vision / generation / chat calls use ``settings.vlm_model``.
    Embedding calls use ``settings.embedding_model``.
    """

    @property
    def _base_url(self) -> str:
        return f"http://{settings.ollama_host}:{settings.ollama_port}"

    async def _post(self, endpoint: str, payload: dict) -> dict:
        """POST to an Ollama endpoint and return the parsed JSON response."""
        async with httpx.AsyncClient(timeout=120.0) as client:
            response = await client.post(f"{self._base_url}{endpoint}", json=payload)
            response.raise_for_status()
            return response.json()

    async def ocr(self, file_path: str) -> str | None:
        """Transcribe text from an image file using settings.vlm_model.

        Returns the transcribed text, or None if not configured or on failure.
        """
        if not settings.vlm_model:
            logger.warning("OCR skipped: VLM_MODEL is not set in config")
            return None

        logger.info("OCR starting for %s (model=%s)", file_path, settings.vlm_model)
        try:
            with open(file_path, "rb") as f:
                image_data = base64.b64encode(f.read()).decode("utf-8")

            payload = {
                "model": settings.vlm_model,
                "prompt": _OCR_PROMPT,
                "images": [image_data],
                "stream": False,
            }
            data = await self._post("/api/generate", payload)
            result = data.get("response", "").strip() or None
            if result:
                logger.info("OCR completed for %s (%d chars)", file_path, len(result))
            else:
                logger.warning("OCR returned empty response for %s", file_path)
            return result
        except Exception as exc:
            logger.warning("OCR failed for %s: %s: %s", file_path, type(exc).__name__, exc)
            return None

    async def generate(self, prompt: str) -> str | None:
        """Get a text response from settings.vlm_model.

        Returns the response string, or None if not configured or on failure.
        """
        if not settings.vlm_model:
            logger.warning("Generate skipped: VLM_MODEL is not set in config")
            return None

        logger.info("Generate starting (model=%s, prompt_len=%d)", settings.vlm_model, len(prompt))
        try:
            payload = {
                "model": settings.vlm_model,
                "prompt": prompt,
                "stream": False,
            }
            data = await self._post("/api/generate", payload)
            result = data.get("response", "").strip() or None
            if result:
                logger.info("Generate completed (%d chars)", len(result))
            else:
                logger.warning("Generate returned empty response")
            return result
        except Exception as exc:
            logger.warning("Generate failed: %s: %s", type(exc).__name__, exc)
            return None

    async def chat(
        self,
        messages: list[dict],
        tools: list[dict] | None = None,
    ) -> dict | None:
        """Send a chat request to settings.vlm_model and return the response message.

        Supports tool-calling: pass tool schemas via ``tools`` and inspect the
        returned dict for ``tool_calls`` (tool invocation) vs ``content`` (plain text).

        Messages may include ``"images"`` (list of base64 strings) for vision input.

        Returns the full ``message`` object from the response, or None if not
        configured or on failure.
        """
        if not settings.vlm_model:
            logger.warning("Chat skipped: VLM_MODEL is not set in config")
            return None

        logger.info(
            "Chat starting (model=%s, messages=%d)",
            settings.vlm_model,
            len(messages),
        )
        try:
            payload: dict = {
                "model": settings.vlm_model,
                "messages": messages,
                "stream": False,
                "options": {
                    "num_ctx": settings.agent_context_size,
                    "num_batch": settings.agent_batch_size,
                },
            }
            if tools:
                payload["tools"] = tools

            data = await self._post("/api/chat", payload)
            message = data.get("message")
            if not message:
                logger.warning("Chat returned no message object")
            return message
        except Exception as exc:
            logger.warning("Chat failed: %s: %s", type(exc).__name__, exc)
            return None

    async def embed(self, text: str) -> list[float] | None:
        """Get a vector embedding for a text string using settings.embedding_model.

        Returns the embedding vector, or None if not configured or on failure.
        """
        if not settings.embedding_model:
            logger.warning("Embed skipped: EMBEDDING_MODEL is not set in config")
            return None

        try:
            payload = {
                "model": settings.embedding_model,
                "input": text,
            }
            data = await self._post("/api/embed", payload)
            embeddings = data.get("embeddings", [])
            return embeddings[0] if embeddings else None
        except Exception as exc:
            logger.warning("Embed failed: %s: %s", type(exc).__name__, exc)
            return None


ollama = OllamaClient()
