"""The settings of the given services fit ours."""

from pathlib import Path

import yaml

from agent_runtime.config import Settings


def test_litellm_offers_the_default_chat_model():
    path = Path(__file__).parent.parent / "given-services/llm_gateway/config.yaml"
    offered = {m["model_name"] for m in yaml.safe_load(path.read_text())["model_list"]}
    assert Settings.model_fields["model_name"].default in offered
