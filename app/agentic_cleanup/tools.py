"""Tool definitions and implementations for agentic cleanup and journal chat."""

import base64
import json
import logging
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Literal
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.agentic_cleanup.retrieval import search_similar_entries
from app.core.ollama_utils import ollama
from app.repositories.entry_repository import EntryRepository

logger = logging.getLogger("agentic_cleanup.tools")

ToolProfile = Literal["improvement", "chat_readonly"]

_DEFAULT_RANGE_DAYS = 7
_DEFAULT_ENTRY_LIMIT = 10
_RAW_BATCH_SIZE = 10
_SUMMARY_THRESHOLD = 10
_SUMMARY_FETCH_PAGE_SIZE = 50
_MAX_SUMMARY_ENTRIES = 500
_MAX_RAW_LIMIT = 500
_SUMMARY_PROMPT_PATH = Path(__file__).parent / "prompts" / "meta_summary_prompt.md"

_IMPROVEMENT_TOOL_NAMES = {
    "search_similar_entries",
    "get_entry_by_id",
    "get_entries_by_date_range",
    "finish",
    "abort",
}

_CHAT_READONLY_TOOL_NAMES = {
    "search_similar_entries",
    "get_entry_by_id",
    "get_entries_by_date_range",
    "load_and_summarize",
    "load_raw",
}


def _load_meta_summary_prompt() -> str:
    return _SUMMARY_PROMPT_PATH.read_text(encoding="utf-8")


class AgentAbortError(Exception):
    """Raised by CleanupTools.abort() to signal a clean exit without DB writes."""


class AgentFinishError(Exception):
    """Raised by CleanupTools.finish() to signal successful completion."""

    def __init__(self, corrected_text: str) -> None:
        super().__init__()
        self.corrected_text = corrected_text


class CleanupTools:
    """Agent tool implementations, scoped to a single user and DB session."""

    def __init__(
        self,
        db: AsyncSession,
        user_id: UUID,
        entry_id: UUID | None = None,
        profile: ToolProfile = "improvement",
    ) -> None:
        self._db = db
        self._user_id = user_id
        self._entry_id = entry_id
        self._profile = profile
        self._repo = EntryRepository(db)

    async def search_similar_entries(self, query: str) -> list[dict]:
        """Embed query and return the 3 most similar entries (id + preview)."""
        query_embedding = await ollama.embed(query)
        if not query_embedding:
            logger.warning("search_similar_entries: embedding failed, returning empty list")
            return []

        return await search_similar_entries(
            db=self._db,
            user_id=self._user_id,
            query_embedding=query_embedding,
            limit=3,
            exclude_entry_id=self._entry_id,
        )

    async def get_entry_by_id(self, entry_id: str) -> dict | None:
        """Fetch the full text of an entry by its UUID string."""
        try:
            uid = UUID(entry_id)
        except ValueError:
            logger.warning("get_entry_by_id: invalid UUID '%s'", entry_id)
            return None

        row = await self._repo.get_by_id(uid, self._user_id)
        if row is None:
            return None

        return self._row_to_tool_entry(row)

    def _resolve_date_range(
        self, start_date: str | None, end_date: str | None
    ) -> tuple[date, date]:
        """Resolve date range; defaults to last week when not specified."""
        today = date.today()
        default_start = today - timedelta(days=_DEFAULT_RANGE_DAYS - 1)

        try:
            start = date.fromisoformat(start_date) if start_date else None
            end = date.fromisoformat(end_date) if end_date else None
        except ValueError as exc:
            logger.warning("Invalid date input for retrieval: %s", exc)
            raise

        if start is None and end is None:
            return default_start, today

        if start is None and end is not None:
            return end - timedelta(days=_DEFAULT_RANGE_DAYS - 1), end

        if start is not None and end is None:
            return start, today

        assert start is not None and end is not None
        if start > end:
            start, end = end, start
        return start, end

    @staticmethod
    def _resolve_limit(limit: int | None, default: int = _DEFAULT_ENTRY_LIMIT) -> int:
        if limit is None:
            return default
        if limit < 1:
            return default
        return min(limit, _MAX_RAW_LIMIT)

    @staticmethod
    def _row_to_tool_entry(row: dict) -> dict:
        return {
            "id": str(row["id"]),
            "entry_date": str(row["entry_date"]),
            "raw_ocr_transcription": row["raw_ocr_transcription"],
            "improved_transcription": row.get("improved_transcription"),
        }

    @staticmethod
    def _serialize_cursor(payload: dict[str, Any]) -> str:
        raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        return base64.urlsafe_b64encode(raw).decode("ascii")

    @staticmethod
    def _deserialize_cursor(cursor: str) -> dict[str, Any] | None:
        try:
            decoded = base64.urlsafe_b64decode(cursor.encode("ascii"))
            data = json.loads(decoded.decode("utf-8"))
            return data if isinstance(data, dict) else None
        except Exception:
            return None

    async def _fetch_entries(
        self,
        start: date,
        end: date,
        limit: int,
    ) -> tuple[list[dict], int]:
        """Fetch up to limit rows for the user and date range."""
        rows: list[dict] = []
        total = 0
        page = 1

        while len(rows) < limit:
            page_limit = min(_SUMMARY_FETCH_PAGE_SIZE, limit - len(rows))
            page_rows, total = await self._repo.get_all(
                user_id=self._user_id,
                start_date=start,
                end_date=end,
                page=page,
                limit=page_limit,
            )
            rows.extend(page_rows)
            if len(page_rows) < page_limit:
                break
            page += 1

        return rows, total

    async def _build_meta_summary(self, entries: list[dict]) -> str | None:
        """Create a synthetic trend entry in the user's style."""
        if not entries:
            return None

        context_blocks = []
        for idx, row in enumerate(entries, start=1):
            source_text = row.get("improved_transcription") or row.get("raw_ocr_transcription") or ""
            context_blocks.append(
                f"Entry {idx} ({row['entry_date']}):\n{source_text.strip()}"
            )

        prompt = _load_meta_summary_prompt()
        summary_message = await ollama.chat(
            messages=[
                {"role": "system", "content": prompt},
                {
                    "role": "user",
                    "content": (
                        "Generate a single meta-entry from these source entries:\n\n"
                        f"{chr(10).join(context_blocks)}"
                    ),
                },
            ],
        )
        if not summary_message:
            return None

        content = summary_message.get("content", "")
        return content.strip() if isinstance(content, str) and content.strip() else None

    async def get_entries_by_date_range(
        self, start_date: str, end_date: str
    ) -> list[dict]:
        """Retrieve entries within a date range (YYYY-MM-DD format)."""
        try:
            start = date.fromisoformat(start_date)
            end = date.fromisoformat(end_date)
        except ValueError as exc:
            logger.warning("get_entries_by_date_range: invalid date — %s", exc)
            return []

        rows, _ = await self._repo.get_all(
            user_id=self._user_id,
            start_date=start,
            end_date=end,
            page=1,
            limit=_DEFAULT_ENTRY_LIMIT,
        )
        return [self._row_to_tool_entry(row) for row in rows]

    async def load_and_summarize(
        self,
        start_date: str | None = None,
        end_date: str | None = None,
        limit: int | None = None,
    ) -> dict:
        """Load entries and synthesize a trend meta-entry when > 10 rows."""
        try:
            start, end = self._resolve_date_range(start_date, end_date)
        except ValueError:
            return {"error": "Invalid date format. Expected YYYY-MM-DD."}

        requested_limit = self._resolve_limit(limit)
        summary_fetch_limit = min(requested_limit, _MAX_SUMMARY_ENTRIES)

        rows, total = await self._fetch_entries(start=start, end=end, limit=summary_fetch_limit)
        entries = [self._row_to_tool_entry(row) for row in rows]

        response: dict[str, Any] = {
            "mode": "load_and_summarize",
            "start_date": str(start),
            "end_date": str(end),
            "requested_limit": requested_limit,
            "fetched_count": len(entries),
            "total_matching_entries": total,
            "used_summary_agent": len(entries) > _SUMMARY_THRESHOLD,
            "meta_entry": None,
            "entries": entries,
        }

        if len(entries) > _SUMMARY_THRESHOLD:
            response["meta_entry"] = await self._build_meta_summary(entries)

        return response

    async def load_raw(
        self,
        start_date: str | None = None,
        end_date: str | None = None,
        limit: int | None = None,
        cursor: str | None = None,
    ) -> dict:
        """Load raw entries in batches and return a continuation cursor."""
        cursor_data = self._deserialize_cursor(cursor) if cursor else None

        if cursor_data:
            start_date = start_date or cursor_data.get("start_date")
            end_date = end_date or cursor_data.get("end_date")
            limit = limit or cursor_data.get("limit")

        try:
            start, end = self._resolve_date_range(start_date, end_date)
        except ValueError:
            return {"error": "Invalid date format. Expected YYYY-MM-DD."}

        requested_limit = self._resolve_limit(limit)
        max_total = min(requested_limit, _MAX_RAW_LIMIT)
        offset = int(cursor_data.get("offset", 0)) if cursor_data else 0
        if offset < 0:
            offset = 0

        page = (offset // _RAW_BATCH_SIZE) + 1
        remaining = max_total - offset
        if remaining <= 0:
            return {
                "mode": "load_raw",
                "start_date": str(start),
                "end_date": str(end),
                "requested_limit": requested_limit,
                "offset": offset,
                "entries": [],
                "returned_count": 0,
                "next_cursor": None,
            }

        rows, total = await self._repo.get_all(
            user_id=self._user_id,
            start_date=start,
            end_date=end,
            page=page,
            limit=_RAW_BATCH_SIZE,
        )
        entries = [self._row_to_tool_entry(row) for row in rows[:remaining]]

        next_offset = offset + len(entries)
        available_for_request = min(total, max_total)
        next_cursor = None
        if next_offset < available_for_request:
            next_cursor = self._serialize_cursor(
                {
                    "offset": next_offset,
                    "start_date": str(start),
                    "end_date": str(end),
                    "limit": requested_limit,
                }
            )

        return {
            "mode": "load_raw",
            "start_date": str(start),
            "end_date": str(end),
            "requested_limit": requested_limit,
            "offset": offset,
            "returned_count": len(entries),
            "total_matching_entries": total,
            "entries": entries,
            "next_cursor": next_cursor,
        }

    async def finish(self, corrected_text: str) -> None:
        """Signal successful completion with the corrected transcription."""
        raise AgentFinishError(corrected_text)

    async def abort(self) -> None:
        """Signal a clean exit without making any database changes."""
        raise AgentAbortError()

    def _get_allowed_tool_names(self) -> set[str]:
        if self._profile == "chat_readonly":
            return _CHAT_READONLY_TOOL_NAMES
        return _IMPROVEMENT_TOOL_NAMES

    @staticmethod
    def _redact_tool_args(name: str, arguments: dict) -> dict:
        """Preserve observability while avoiding content-heavy logs."""
        if name == "finish":
            text = arguments.get("corrected_text", "")
            return {"corrected_text": f"<redacted:{len(text)} chars>"}
        if name in {"get_entry_by_id"}:
            return {"entry_id": arguments.get("entry_id")}
        if name in {"search_similar_entries"}:
            query = arguments.get("query", "")
            return {"query": f"<redacted:{len(query)} chars>"}
        if name in {"get_entries_by_date_range", "load_and_summarize", "load_raw"}:
            return {
                "start_date": arguments.get("start_date"),
                "end_date": arguments.get("end_date"),
                "limit": arguments.get("limit"),
                "cursor": "<present>" if arguments.get("cursor") else None,
            }
        return {"keys": sorted(arguments.keys())}

    async def dispatch(self, name: str, arguments: dict) -> str:
        """Dispatch a tool call by name and return the result as JSON string."""
        redacted_args = self._redact_tool_args(name, arguments)
        logger.info("Tool call (profile=%s): %s(%s)", self._profile, name, redacted_args)

        if name not in self._get_allowed_tool_names():
            logger.warning("Tool '%s' is not allowed for profile '%s'", name, self._profile)
            return json.dumps({"error": f"Tool not allowed: {name}"})

        if name == "search_similar_entries":
            result = await self.search_similar_entries(arguments.get("query", ""))
        elif name == "get_entry_by_id":
            result = await self.get_entry_by_id(arguments.get("entry_id", ""))
        elif name == "get_entries_by_date_range":
            result = await self.get_entries_by_date_range(
                arguments.get("start_date", ""),
                arguments.get("end_date", ""),
            )
        elif name == "load_and_summarize":
            result = await self.load_and_summarize(
                arguments.get("start_date"),
                arguments.get("end_date"),
                arguments.get("limit"),
            )
        elif name == "load_raw":
            result = await self.load_raw(
                arguments.get("start_date"),
                arguments.get("end_date"),
                arguments.get("limit"),
                arguments.get("cursor"),
            )
        elif name == "finish":
            await self.finish(arguments.get("corrected_text", ""))
        elif name == "abort":
            await self.abort()
        else:
            logger.warning("Unknown tool called: %s", name)
            result = {"error": f"Unknown tool: {name}"}

        return json.dumps(result)


IMPROVEMENT_TOOL_DEFINITIONS: list[dict] = [
    {
        "type": "function",
        "function": {
            "name": "search_similar_entries",
            "description": (
                "Search for journal entries similar to a query phrase using vector similarity. "
                "Returns up to 3 results with entry id, date, and a short preview (first 100 chars). "
                "Use get_entry_by_id to fetch the full text of a promising result."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "A representative phrase from the entry being cleaned",
                    }
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_entry_by_id",
            "description": (
                "Retrieve the full text of a journal entry by its UUID. "
                "Use after search_similar_entries to read complete entries."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "entry_id": {
                        "type": "string",
                        "description": "UUID string of the entry to retrieve",
                    }
                },
                "required": ["entry_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_entries_by_date_range",
            "description": (
                "Retrieve journal entries within a date range. "
                "Useful for finding entries close in time to the one being cleaned."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "start_date": {
                        "type": "string",
                        "description": "Inclusive start date in YYYY-MM-DD format",
                    },
                    "end_date": {
                        "type": "string",
                        "description": "Inclusive end date in YYYY-MM-DD format",
                    },
                },
                "required": ["start_date", "end_date"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "finish",
            "description": (
                "Submit the corrected transcription and end the agent loop. "
                "Call this when you are confident you have a better version than the original. "
                "Pass the complete corrected entry text, not just the changed portions."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "corrected_text": {
                        "type": "string",
                        "description": "The full corrected journal entry text",
                    }
                },
                "required": ["corrected_text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "abort",
            "description": (
                "Exit the agent loop without making any changes. "
                "Call this when no OCR errors are found, or when you cannot determine "
                "corrections with sufficient confidence."
            ),
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
            },
        },
    },
]

CHAT_TOOL_DEFINITIONS: list[dict] = [
    IMPROVEMENT_TOOL_DEFINITIONS[0],  # search_similar_entries
    IMPROVEMENT_TOOL_DEFINITIONS[1],  # get_entry_by_id
    {
        "type": "function",
        "function": {
            "name": "load_and_summarize",
            "description": (
                "Load entries in a date range and produce a trend-focused meta-entry summary. "
                "Defaults to the last week and 10 entries when dates/limits are omitted. "
                "If more than 10 entries are loaded, an additional summarizer step is used."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "start_date": {
                        "type": "string",
                        "description": "Inclusive start date in YYYY-MM-DD format (optional)",
                    },
                    "end_date": {
                        "type": "string",
                        "description": "Inclusive end date in YYYY-MM-DD format (optional)",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Maximum entries to include (optional, default 10)",
                    },
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "load_raw",
            "description": (
                "Load raw entries in batches of 10. "
                "Call again with returned cursor to load the next batch."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "start_date": {
                        "type": "string",
                        "description": "Inclusive start date in YYYY-MM-DD format (optional)",
                    },
                    "end_date": {
                        "type": "string",
                        "description": "Inclusive end date in YYYY-MM-DD format (optional)",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Total entries requested across all batches (optional, default 10)",
                    },
                    "cursor": {
                        "type": "string",
                        "description": "Continuation cursor from a previous load_raw response",
                    },
                },
                "required": [],
            },
        },
    },
]

# Backwards-compatible alias for the existing improvement flow.
TOOL_DEFINITIONS = IMPROVEMENT_TOOL_DEFINITIONS
