from fastapi import APIRouter
from pydantic import BaseModel

from agent_runtime.api.deps import PrincipalDep

router = APIRouter(tags=["account"])


class Account(BaseModel):
    tenant_id: str
    role: str
    tools: list[str]


@router.get("/me")
async def me(principal: PrincipalDep) -> Account:
    """The caller's tenant and the tools the agent may use for them."""
    return Account(
        tenant_id=principal.tenant_id, role=principal.role, tools=sorted(principal.tools)
    )
