"""Interface for the agentic cleanup orchestrator."""

from abc import ABC, abstractmethod
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession


class ICleanupOrchestrator(ABC):
    """Abstract base class for the agentic OCR cleanup orchestrator."""

    @abstractmethod
    async def improve_entry(
        self,
        entry_id: UUID,
        user_id: UUID,
        db: AsyncSession,
        page_image_path: str | None = None,
    ) -> None:
        """Run the agent loop to improve the OCR transcription of an entry.

        Fetches the entry, runs a pre-analysis pass to identify likely OCR
        errors, then drives a tool-calling agent loop that uses RAG over
        existing journal entries to produce a corrected transcription.

        When *page_image_path* is provided the original page image is included
        in the initial chat message so the VLM can cross-reference the
        handwriting against the OCR text.

        On success, writes the corrected text to `improved_transcription` and
        sets `agent_has_improved = True`. On failure or explicit abort, no
        database writes are made.

        Args:
            entry_id: UUID of the entry to improve
            user_id: UUID of the owning user (used to scope all DB access)
            db: An open AsyncSession owned by the caller (background task)
            page_image_path: Optional absolute path to the page JPEG on disk

        Raises:
            ValueError: If the entry does not exist or is not owned by user_id
        """
        ...
