from typing import Any

import httpx
from fastapi import APIRouter, HTTPException

from agent_runtime.api.deps import PrincipalDep, ResourcesDep
from shared.identity import Identity, sign

router = APIRouter(tags=["reports"])


@router.get("/reports")
async def reports(principal: PrincipalDep, resources: ResourcesDep) -> list[dict[str, Any]]:
    """The tool server owns saved reports, so this asks it on the user's behalf."""
    who = Identity(tenant_id=principal.tenant_id, user_id=principal.user_id)
    secret = resources.settings.internal_token_secret.get_secret_value()
    headers = {"Authorization": f"Bearer {sign(who, 'files', secret)}"}
    try:
        async with httpx.AsyncClient(timeout=10) as http:
            reply = await http.get(resources.settings.reports_url, headers=headers)
            reply.raise_for_status()
    except httpx.HTTPError as exc:
        raise HTTPException(503, "Reports are not available right now") from exc
    return reply.json()
