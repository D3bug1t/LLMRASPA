"""Thin wrapper around the Google Gen AI SDK that returns parsed JSON."""

from __future__ import annotations

import json
import logging
import re
import time
from typing import Any

log = logging.getLogger(__name__)


class LLMError(RuntimeError):
    pass


class GeminiClient:
    def __init__(self, api_key: str, model: str, max_attempts: int = 5):
        self._api_key = api_key
        self._client = None  # created on first use: importing google.genai takes ~1 s
        self.model = model
        self.max_attempts = max_attempts

    @property
    def client(self):
        if self._client is None:
            from google import genai

            self._client = genai.Client(api_key=self._api_key)
        return self._client

    def generate_json(self, prompt: str) -> dict[str, Any]:
        from google.genai import types

        # Gemini models support a native JSON response mode; Gemma models do not.
        config = None
        if self.model.startswith("gemini"):
            config = types.GenerateContentConfig(response_mime_type="application/json", temperature=0)
        from google.genai import errors

        for attempt in range(self.max_attempts):
            try:
                response = self.client.models.generate_content(model=self.model, contents=prompt, config=config)
                return parse_json_response(response.text or "")
            except errors.APIError as exc:
                transient = exc.code == 429 or (exc.code or 0) >= 500
                if not transient or attempt == self.max_attempts - 1:
                    raise LLMError(f"LLM call failed: {exc}") from exc
                delay = 2 ** (attempt + 1)
                log.warning("Gemini returned %s; retrying in %ds (%d/%d)", exc.code, delay, attempt + 1, self.max_attempts - 1)
                time.sleep(delay)
            except Exception as exc:  # network errors etc.
                raise LLMError(f"LLM call failed: {exc}") from exc
        raise AssertionError("unreachable")


def parse_json_response(text: str) -> dict[str, Any]:
    """Parse a JSON object from model output, tolerating markdown fences and surrounding prose."""
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", cleaned, re.DOTALL)
        if match:
            try:
                return json.loads(match.group(0))
            except json.JSONDecodeError:
                pass
    raise LLMError(f"LLM did not return valid JSON: {text[:300]!r}")
