from decimal import Decimal
from typing import Literal

from pydantic import SecretStr

from shared.storage import FileStoreSettings


class Settings(FileStoreSettings):
    """For the API and the worker, read from the environment. Secrets have no default."""

    database_url: SecretStr
    # Signs the identity sent to the other services. At least 32 characters.
    internal_token_secret: SecretStr

    # The issuer is the address browsers use. The keys are read over the internal network.
    oidc_issuer: str
    oidc_jwks_url: str
    oidc_audience: str = "agent-runtime"

    search_url: str
    reports_url: str
    # Tool servers by name, as JSON. A new team adds an entry here and its tools to the tools table.
    mcp_servers: dict[str, str]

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

    max_upload_mb: int = 50
    max_pages: int = 200

    run_step_limit: int = 30
    run_time_limit_s: float = 900
    run_cost_limit_usd: Decimal = Decimal("0.50")
    approval_ttl_s: float = 24 * 3600

    worker_concurrency: int = 4
    lease_s: float = 15
    job_max_attempts: int = 5
