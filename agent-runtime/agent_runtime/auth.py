"""Who is calling, in two separate steps:

1. Authentication: the OpenID token proves who somebody is, by `sub` and verified email.
2. Authorization: our own `members`, `role_tools` and `tools` tables say what they may do.
"""

import asyncio
from dataclasses import dataclass

import asyncpg
import jwt

ADMIN = "admin"


class NotSignedIn(Exception):
    """The token is missing, expired, forged or meant for another service."""


class NotAMember(Exception):
    """The token is genuine, but its user is not in the members table."""


class ProviderUnavailable(Exception):
    """The identity provider's signing keys could not be read."""


@dataclass(frozen=True)
class Login:
    """Proven by the token. Nothing here gives access to anything."""

    user_id: str
    email: str | None  # only when the identity provider has verified it


@dataclass(frozen=True)
class Principal:
    tenant_id: str
    user_id: str
    role: str
    tools: frozenset[str] = frozenset()

    @property
    def is_admin(self) -> bool:
        """May use every tool, delete any file of the tenant, and manage its use cases."""
        return self.role == ADMIN


class OidcVerifier:
    def __init__(self, issuer: str, audience: str, jwks_url: str):
        self._issuer = issuer
        self._audience = audience
        self._keys = jwt.PyJWKClient(jwks_url, timeout=5)  # caches the keys

    async def verify(self, token: str) -> Login:
        try:
            # In a thread, because reading the keys is a blocking request.
            key = await asyncio.to_thread(self._keys.get_signing_key_from_jwt, token)
            claims = jwt.decode(
                token,
                key,
                algorithms=["RS256"],
                audience=self._audience,
                issuer=self._issuer,
                leeway=10,
                options={"require": ["exp", "iss", "aud", "sub"]},
            )
        except jwt.PyJWKClientConnectionError as exc:
            raise ProviderUnavailable from exc
        except jwt.PyJWTError as exc:
            raise NotSignedIn from exc
        email = claims.get("email")
        verified = claims.get("email_verified") is True and isinstance(email, str)
        return Login(claims["sub"], email.lower() if verified else None)


async def authorize(pool: asyncpg.Pool, login: Login) -> Principal:
    """Read on every request, so a change in the tables works at once."""
    member = await pool.fetchrow(
        """
        SELECT m.tenant_id, m.role,
               CASE WHEN m.role = $2 THEN ARRAY(SELECT t.tool FROM tools t)
                    ELSE ARRAY(SELECT t.tool FROM role_tools t WHERE t.role = m.role)
               END AS tools
        FROM members m WHERE m.email = $1
        """,
        login.email,
        ADMIN,
    )
    if member is None:
        raise NotAMember
    return Principal(member["tenant_id"], login.user_id, member["role"], frozenset(member["tools"]))
