from pydantic import SecretStr

from shared.storage import FileStoreSettings


class Settings(FileStoreSettings):
    """Read from the environment. Secrets have no default."""

    database_url: SecretStr
    # Verifies which user a call is for. At least 32 characters, the same in every service.
    internal_token_secret: SecretStr
    search_url: str
    sandbox_url: str
    web_search_url: str
