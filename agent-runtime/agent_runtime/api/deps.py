from typing import Annotated

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from agent_runtime.auth import (
    NotAMember,
    NotSignedIn,
    Principal,
    ProviderUnavailable,
    authorize,
)
from agent_runtime.services import Resources


def get_resources(request: Request) -> Resources:
    return request.app.state.resources


ResourcesDep = Annotated[Resources, Depends(get_resources)]
_bearer = HTTPBearer(auto_error=False, description="An OpenID access token")


async def get_principal(
    resources: ResourcesDep,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Principal:
    try:
        if credentials is None:
            raise NotSignedIn
        login = await resources.services.oidc.verify(credentials.credentials)
        return await authorize(resources.services.pool, login)
    except NotSignedIn as exc:
        headers = {"WWW-Authenticate": "Bearer"}
        raise HTTPException(401, "Invalid or missing token", headers) from exc
    except NotAMember as exc:
        raise HTTPException(403, "Your account has not been given access yet") from exc
    except ProviderUnavailable as exc:
        raise HTTPException(503, "Sign-in is not available right now") from exc


PrincipalDep = Annotated[Principal, Depends(get_principal)]


async def get_admin(principal: PrincipalDep) -> Principal:
    if not principal.is_admin:
        raise HTTPException(403, "Only an admin can do this")
    return principal


AdminDep = Annotated[Principal, Depends(get_admin)]
