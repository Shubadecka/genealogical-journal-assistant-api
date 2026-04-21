"""Orchestrator for user-facing journal chat with read-only retrieval tools."""

import json
import logging
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.agentic_cleanup.tools import CHAT_TOOL_DEFINITIONS, CleanupTools
from app.core.config import settings
from app.core.ollama_utils import OllamaClient
from app.interfaces.repositories.entry_repository import IEntryRepository

logger = logging.getLogger("agentic_cleanup.chat_orchestrator")

_CHAT_SYSTEM_PROMPT_PATH = Path(__file__).parent / "prompts" / "chat_system_prompt.md"


def _load_chat_system_prompt() -> str:
    return _CHAT_SYSTEM_PROMPT_PATH.read_text(encoding="utf-8")


def _normalize_tool_arguments(arguments: Any) -> dict:
    if isinstance(arguments, dict):
        return arguments
    if isinstance(arguments, str):
        try:
            parsed = json.loads(arguments)
            return parsed if isinstance(parsed, dict) else {}
        except json.JSONDecodeError:
            return {}
    return {}


class JournalChatOrchestrator:
    """Runs a chat turn with read-only tools and bounded iterations."""

    def __init__(self, entry_repo: IEntryRepository, ollama_client: OllamaClient) -> None:
        self._entry_repo = entry_repo
        self._ollama = ollama_client

    async def run_turn(
        self,
        *,
        user_id: UUID,
        db: AsyncSession,
        messages: list[dict[str, str]],
    ) -> tuple[dict[str, str], list[str], str | None]:
        """Run one chat turn from supplied conversation history."""
        system_prompt = _load_chat_system_prompt()
        agent_messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]
        agent_messages.extend(messages)

        tools = CleanupTools(db=db, user_id=user_id, profile="chat_readonly")
        used_tools: set[str] = set()
        next_cursor: str | None = None
        max_iter = settings.agent_max_iterations

        for iteration in range(1, max_iter + 1):
            response_message = await self._ollama.chat(
                messages=agent_messages,
                tools=CHAT_TOOL_DEFINITIONS,
            )
            if response_message is None:
                return (
                    {
                        "role": "assistant",
                        "content": (
                            "I ran into a temporary model issue and could not complete that request. "
                            "Please try again."
                        ),
                    },
                    sorted(used_tools),
                    next_cursor,
                )

            agent_messages.append(response_message)
            tool_calls = response_message.get("tool_calls")
            if not tool_calls:
                content = response_message.get("content", "").strip()
                if not content:
                    content = "I could not generate a response for that request."
                return {"role": "assistant", "content": content}, sorted(used_tools), next_cursor

            for call in tool_calls:
                fn = call.get("function", {})
                tool_name = fn.get("name", "")
                tool_args = _normalize_tool_arguments(fn.get("arguments", {}))
                used_tools.add(tool_name)

                tool_result = await tools.dispatch(tool_name, tool_args)
                if tool_name == "load_raw":
                    try:
                        parsed_result = json.loads(tool_result)
                        if isinstance(parsed_result, dict):
                            cursor_value = parsed_result.get("next_cursor")
                            next_cursor = cursor_value if isinstance(cursor_value, str) else None
                    except json.JSONDecodeError:
                        next_cursor = None
                agent_messages.append({"role": "tool", "content": tool_result})

            logger.debug("Chat loop iteration %d/%d complete", iteration, max_iter)

        return (
            {
                "role": "assistant",
                "content": (
                    "I reached the step limit while processing that request. "
                    "Please narrow the scope or ask me to continue."
                ),
            },
            sorted(used_tools),
            next_cursor,
        )
