from pydantic import SecretStr
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    """Read from the environment. Secrets have no default."""

    # Verifies which user a call is for. At least 32 characters, the same in every service.
    internal_token_secret: SecretStr
    search_url: str
