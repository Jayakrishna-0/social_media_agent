"""Shared plumbing for the eight Agno agents (not an agent itself).

Each agent owns an ``agno.agent.Agent`` (verified against agno==3.0.0: ``Agent(model=...,
output_schema=...)`` and ``await agent.arun(...) -> RunOutput``). A ``runner`` can be injected to
replace the LLM call (e.g. with a fake for offline testing) without changing the workflow.
"""
from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional, Sequence

from pydantic import BaseModel, ValidationError

from app.config import Settings
from app.utils.logger import get_logger
from app.utils.retry_handler import PermanentError, RetryPolicy, TransientError, retry_async
from app.utils.token_usage import record_usage

log = get_logger(__name__)

# (agent_name, prompt, output_schema, image_paths) -> instance of output_schema (or dict/str to coerce)
LLMRunner = Callable[[str, str, type[BaseModel], Sequence[Path]], Awaitable[Any]]


class LLMNotConfiguredError(PermanentError):
    pass


class AgentOutputError(TransientError):
    """The model returned output that does not match the schema; a retry may fix it."""


def build_model(settings: Settings) -> Any:
    """Create the Agno model for the configured provider, or None when not configured."""
    if settings.llm_provider == "openai":
        if not settings.openai_api_key:
            return None
        from agno.models.openai import OpenAIChat

        return OpenAIChat(
            id=settings.openai_model,
            api_key=settings.openai_api_key.get_secret_value(),
            base_url=settings.openai_base_url,
            temperature=settings.llm_temperature,
            timeout=settings.llm_timeout_seconds,
            max_retries=0,  # retries are handled by our retry policy
        )
    try:
        from agno.models.ollama import Ollama
    except ImportError:
        log.error("LLM_PROVIDER=ollama but the 'ollama' package is not installed (pip install ollama)")
        return None
    return Ollama(id=settings.ollama_model, host=settings.ollama_host)


def coerce_output(value: Any, schema: type[BaseModel]) -> BaseModel:
    if isinstance(value, schema):
        return value
    try:
        if isinstance(value, BaseModel):
            return schema.model_validate(value.model_dump())
        if isinstance(value, dict):
            return schema.model_validate(value)
        if isinstance(value, str):
            text = value.strip()
            if text.startswith("```"):
                text = text.strip("`")
                text = text[text.find("{") :]
            start, end = text.find("{"), text.rfind("}")
            if start != -1 and end != -1:
                return schema.model_validate(json.loads(text[start : end + 1]))
    except (ValidationError, json.JSONDecodeError) as exc:
        raise AgentOutputError(f"Output did not match {schema.__name__}: {exc}") from exc
    raise AgentOutputError(f"Unexpected output type {type(value).__name__} for {schema.__name__}")


class SocialAgent:
    """Base class: one Agno Agent with a role, instructions and a structured output schema."""

    name: str = "agent"
    role: str = ""
    instructions: list[str] = []
    output_schema: Optional[type[BaseModel]] = None
    # Per-agent sampling temperature (None = the shared LLM_TEMPERATURE). Creative agents raise it.
    temperature: Optional[float] = None

    def __init__(self, settings: Settings, model: Any = None, runner: Optional[LLMRunner] = None, tools: Optional[list] = None):
        self.settings = settings
        self.model = model
        self.runner = runner
        self.tools = tools or []
        self._agno_agent: Any = None
        self.policy = RetryPolicy(
            max_attempts=settings.retry_max_attempts,
            base_delay=settings.retry_base_delay_seconds,
            max_delay=settings.retry_max_delay_seconds,
        )

    @property
    def llm_available(self) -> bool:
        return self.runner is not None or self.model is not None

    @property
    def agno_agent(self) -> Any:
        if self._agno_agent is None:
            if self.model is None:
                raise LLMNotConfiguredError(f"{self.name}: no LLM configured (set OPENAI_API_KEY or LLM_PROVIDER=ollama)")
            from agno.agent import Agent

            model = self.model
            if self.temperature is not None and dataclasses.is_dataclass(model) and hasattr(model, "temperature"):
                model = dataclasses.replace(model, temperature=self.temperature)  # own copy; others keep theirs
            self._agno_agent = Agent(
                name=self.name,
                role=self.role,
                model=model,
                instructions=self.instructions,
                output_schema=self.output_schema,
                tools=self.tools or None,
                markdown=False,
                add_datetime_to_context=True,
                timezone_identifier=self.settings.default_timezone,
                telemetry=False,
            )
        return self._agno_agent

    async def ask(self, prompt: str, schema: Optional[type[BaseModel]] = None, images: Sequence[Path] = ()) -> Any:
        schema = schema or self.output_schema
        if schema is None:
            raise ValueError(f"{self.name}: no output schema")
        return await retry_async(lambda: self._ask_once(prompt, schema, images), self.policy, label=f"{self.name} LLM call")

    async def _ask_once(self, prompt: str, schema: type[BaseModel], images: Sequence[Path]) -> BaseModel:
        if self.runner is not None:
            result = await self.runner(self.name, prompt, schema, images)
            # A runner may return a RunOutput-like object (content + metrics) or the content itself.
            if hasattr(result, "content") and hasattr(result, "metrics"):
                record_usage(self.name, result.metrics)
                result = result.content
            else:
                record_usage(self.name, None)
            return coerce_output(result, schema)
        from agno.media import Image
        from agno.run.base import RunStatus

        agno_images = [Image(filepath=str(p)) for p in images] or None
        run = await self.agno_agent.arun(prompt, output_schema=schema, images=agno_images)
        record_usage(self.name, getattr(run, "metrics", None))  # counted even if the run failed
        if getattr(run, "status", None) == RunStatus.error:
            raise TransientError(f"{self.name}: model run failed: {str(run.content)[:300]}")
        return coerce_output(run.content, schema)
