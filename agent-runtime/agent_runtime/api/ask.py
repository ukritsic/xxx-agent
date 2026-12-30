from dataclasses import replace
from uuid import UUID

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from agent_runtime.api.deps import PrincipalDep, ResourcesDep
from agent_runtime.api.sse import stream_run
from agent_runtime.runs import lifecycle

router = APIRouter(tags=["chat"])


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=10_000)
    file_ids: list[UUID] = Field(default=[], max_length=20, description="Files to add to the chat")
    conversation_id: UUID | None = Field(default=None, description="Omit to start a new chat")
    use_case: str = Field(default="file_assistant", description="Used when starting a new chat")
    tools: list[str] | None = Field(
        default=None,
        description="Use only these tools for this question, such as files:run_python. "
        "Omit for every tool the user has. It can take tools away, never add one.",
    )


@router.post("/ask", response_class=StreamingResponse)
async def ask(body: AskRequest, principal: PrincipalDep, resources: ResourcesDep):
    """Ask a question and stream the run as server-sent events.

    The run belongs to a worker, so closing this connection does not stop it. Reconnect with
    GET /runs/{run_id}/events.
    """
    if not body.question.strip():
        raise HTTPException(422, "The question is empty")
    # Without a file, the prompt has the model say what it is for and ask for one.
    if body.conversation_id is None and body.use_case not in resources.use_cases:
        raise HTTPException(422, "Unknown use case")
    if body.tools is not None:
        principal = replace(principal, tools=principal.tools & set(body.tools))
    pool = resources.services.pool
    async with pool.acquire() as conn, conn.transaction():
        run_id = await lifecycle.create(
            conn, principal, body.question, body.file_ids, body.use_case, body.conversation_id
        )
    return stream_run(pool, run_id, 0)
