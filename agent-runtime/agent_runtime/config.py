from decimal import Decimal
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    """Read from the environment. Secrets have no default."""

    database_url: SecretStr

    # The issuer is the address browsers use. The keys are read over the internal network.
    oidc_issuer: str
    oidc_jwks_url: str
    oidc_audience: str = "agent-runtime"

    litellm_url: str  # without /v1
    litellm_key: SecretStr
    # A model LiteLLM offers: given-services/llm_gateway/config.yaml
    model_name: str = "deepseek-flash"
    model_effort: Literal["low", "medium", "high", "xhigh", "max"] = "medium"
    model_max_tokens: int = 16_000
    # USD per million tokens. Update together with model_name.
    # These are DeepSeek's peak-hour prices. Off-peak is half.
    input_price: Decimal = Decimal("0.30")
    output_price: Decimal = Decimal("1.20")
