import openai

from agent_runtime.config import Settings
from agent_runtime.models.base import Model
from agent_runtime.models.litellm import LiteLLMModel


def build_model(settings: Settings) -> Model:
    client = openai.AsyncOpenAI(
        base_url=f"{settings.litellm_url.rstrip('/')}/v1",
        api_key=settings.litellm_key.get_secret_value(),
        max_retries=0,  # the agent loop retries, and tells the client to drop partial text
    )
    return LiteLLMModel(
        settings.model_name, settings.model_effort, settings.model_max_tokens, client
    )
