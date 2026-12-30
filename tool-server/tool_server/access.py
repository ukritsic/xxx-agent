"""The two checks on every call, both from the signed identity: may this user run this tool,
and may they read this file.
"""

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken

from shared.identity import AllowedFile, Identity, verify
from tool_server.results import Refused

SERVER_NAME = "files"  # must match the key in the backend's MCP_SERVERS


class Access:
    def __init__(self, secret: str):
        self._secret = secret

    def identify(self, token: str) -> Identity | None:
        return verify(token, SERVER_NAME, self._secret)

    async def verify_token(self, token: str) -> AccessToken | None:
        """Called by the MCP server before any tool runs."""
        who = self.identify(token)
        return who and AccessToken(token=token, client_id="agent-runtime", scopes=[])

    def caller(self, tool: str) -> Identity:
        """Who is calling. Raises Refused if they may not use this tool."""
        access = get_access_token()
        who = self.identify(access.token) if access else None
        if who is None:
            raise Refused("NOT_ALLOWED", "The caller could not be verified.")
        if f"{SERVER_NAME}:{tool}" not in who.tools:
            raise Refused("NOT_ALLOWED", f"This user may not use {tool}.")
        return who


def allowed_file(who: Identity, file_id: str, tool: str) -> AllowedFile:
    file = next((f for f in who.files if str(f.id) == file_id), None)
    if file is None:
        known = ", ".join(str(f.id) for f in who.files) or "none"
        raise Refused("FILE_NOT_FOUND", f"No such file. Available: {known}")
    if tool not in file.capabilities:
        raise Refused("WRONG_TOOL", f"{file.name} works with: {', '.join(file.capabilities)}.")
    return file
