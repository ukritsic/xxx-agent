from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    """Read from the environment. Secrets have no default."""

    qdrant_url: str
    qdrant_api_key: SecretStr
    # Verifies which user a request is for. At least 32 characters, the same in every service.
    internal_token_secret: SecretStr

    litellm_url: str  # without /v1
    litellm_key: SecretStr
    # A model LiteLLM offers: given-services/llm_gateway/config.yaml. These four belong together.
    # Each model gets its own collection, so vectors never mix.
    embedding_model: str = Field(min_length=1)
    embedding_dimensions: int = Field(gt=0)
    # Some models need a word in front of each text, such as "query: " and "passage: ".
    embedding_query_prefix: str = ""
    embedding_passage_prefix: str = ""
