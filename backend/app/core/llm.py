from contextlib import nullcontext
from typing import Protocol, TypeVar

from google import genai
from google.genai import types
from pydantic import BaseModel

Model = TypeVar("Model", bound=BaseModel)


class LlmError(Exception):
    """The provider failed to return a usable structured response."""


class StructuredLlm(Protocol):
    def generate(
        self, system_instruction: str, prompt: str, response_type: type[Model]
    ) -> Model: ...


class GeminiLlm:
    def __init__(self, api_key: str, model: str, client: genai.Client | None = None) -> None:
        self._api_key = api_key
        self._model = model
        self._client = client

    @staticmethod
    def open_client(api_key: str) -> genai.Client:
        return genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(timeout=12_000, retry_options=types.HttpRetryOptions(attempts=1)),
        )

    def generate(self, system_instruction: str, prompt: str, response_type: type[Model]) -> Model:
        try:
            # The application owns its pooled client. Standalone callers still
            # get a short-lived client with the same timeout and retry policy.
            with (nullcontext(self._client) if self._client else self.open_client(self._api_key)) as client:
                response = client.models.generate_content(
                    model=self._model,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        system_instruction=system_instruction,
                        response_mime_type="application/json",
                        response_json_schema=response_type.model_json_schema(),
                        max_output_tokens=1024,
                        temperature=0,
                    ),
                )
                return response_type.model_validate_json(response.text or "")
        except Exception as exc:
            raise LlmError("Gemini did not return a usable structured response") from exc
