"""What a team adds: a prompt, and the MCP tools the agent may use."""

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class ToolRef:
    """One allowed tool and our policy for it.

    `needs_approval` has no default on purpose. The runtime decides which calls a person must
    approve. A server's own description of its tool is never trusted for that.
    """

    server: str  # a key in MCP_SERVERS
    name: str
    needs_approval: bool
    timeout_s: float = 20

    @property
    def permission(self) -> str:
        """The value a user needs in the `tools` claim of their token."""
        return f"{self.server}:{self.name}"


@dataclass(frozen=True)
class UseCase:
    name: str
    prompt: str
    tools: tuple[ToolRef, ...]


def load_prompt(module_file: str) -> str:
    return (Path(module_file).parent / "prompt.md").read_text().strip()
