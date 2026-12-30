"""Who a service is acting for. It carries two separate permissions:

- data: the tenant, the user and the files in the chat
- tools: which tools this user may run

The runtime reads both from its members table and signs this for each internal call. It
never passes through the model, so no prompt can change it.
"""

import time
from uuid import UUID

import jwt
from pydantic import BaseModel

LIFETIME_S = 120
ALGORITHM = "HS256"


class Sheet(BaseModel):
    sheet: str | None  # a CSV file has one table without a name
    header_row: int


class AllowedFile(BaseModel):
    id: UUID
    name: str
    capabilities: list[str]
    sheets: list[Sheet] = []  # only in a spreadsheet


class Identity(BaseModel):
    tenant_id: str
    user_id: str
    files: list[AllowedFile] = []
    tools: list[str] = []  # "server:tool"
    run_id: UUID | None = None
    tool_call_id: str = ""


def sign(identity: Identity, audience: str, secret: str) -> str:
    claims = {"aud": audience, "exp": int(time.time()) + LIFETIME_S}
    return jwt.encode(claims | {"who": identity.model_dump(mode="json")}, secret, ALGORITHM)


def verify(token: str, audience: str, secret: str) -> Identity | None:
    """`aud` stops a token made for one service from working on another."""
    try:
        claims = jwt.decode(
            token, secret, [ALGORITHM], audience=audience, options={"require": ["exp", "aud"]}
        )
        return Identity.model_validate(claims["who"])
    except (jwt.InvalidTokenError, KeyError, ValueError):
        return None


def bearer(header: str | None) -> str:
    scheme, _, token = (header or "").partition(" ")
    return token if scheme.lower() == "bearer" else ""
