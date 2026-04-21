"""Route handlers for user-facing journal chat."""

from fastapi import APIRouter, HTTPException, status

from app.agentic_cleanup.chat_orchestrator import JournalChatOrchestrator
from app.core.dependencies import CurrentUserId, DbSession
from app.core.ollama_utils import ollama
from app.repositories.entry_repository import EntryRepository
from app.schemas.chat import ChatMessage, JournalChatRequest, JournalChatResponse

router = APIRouter(prefix="/chat", tags=["Chat"])


@router.post(
    "/journal",
    response_model=JournalChatResponse,
    summary="Chat with the journal assistant",
    responses={
        401: {"description": "Not authenticated"},
        500: {"description": "Model chat failed"},
    },
)
async def chat_with_journal_agent(
    request: JournalChatRequest,
    user_id: CurrentUserId,
    db: DbSession,
) -> JournalChatResponse:
    """Run a single assistant chat turn against the user's journal data."""
    orchestrator = JournalChatOrchestrator(EntryRepository(db), ollama)
    message, used_tools, next_cursor = await orchestrator.run_turn(
        user_id=user_id,
        db=db,
        messages=[{"role": item.role, "content": item.content} for item in request.messages],
    )

    if message.get("role") != "assistant":
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={"message": "Assistant returned an invalid response role"},
        )

    return JournalChatResponse(
        message=ChatMessage(role="assistant", content=message.get("content", "")),
        used_tools=used_tools,
        next_cursor=next_cursor,
    )
