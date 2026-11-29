"""Provider abstraction. Agents depend on `LLMProvider` only; configuration picks the class."""

from app.config import Settings
from app.modules.agents.llm.base import LLMProvider
from app.modules.agents.llm.groq import GroqProvider
from app.modules.agents.llm.mock import MockProvider


def build_provider(settings: Settings) -> LLMProvider:
    settings.assert_llm_allowed()
    if settings.llm_provider == "groq":
        return GroqProvider(
            api_key=settings.groq_api_key.get_secret_value(),
            base_url=settings.groq_base_url,
            reasoning_effort=settings.llm_reasoning_effort,
        )
    return MockProvider()
