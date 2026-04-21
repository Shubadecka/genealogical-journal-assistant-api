"""Schemas for journal chat agent endpoints."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ChatMessage(BaseModel):
    """Single chat message."""

    role: Literal["user", "assistant"] = Field(..., description="Message role")
    content: str = Field(..., min_length=1, description="Message text")


class JournalChatRequest(BaseModel):
    """Request payload for journal chat turns."""

    messages: list[ChatMessage] = Field(
        ..., min_length=1, max_length=40, description="Conversation history"
    )


class JournalChatResponse(BaseModel):
    """Response payload for a journal chat turn."""

    message: ChatMessage = Field(..., description="Assistant reply")
    used_tools: list[str] = Field(
        default_factory=list,
        description="Tool names invoked while producing this reply",
    )
    next_cursor: str | None = Field(
        default=None,
        description="Continuation cursor for load_raw, if more entries are available",
    )

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "message": {
                    "role": "assistant",
                    "content": "I looked across your recent entries and found a pattern...",
                },
                "used_tools": ["load_and_summarize"],
                "next_cursor": None,
            }
        }
    )
